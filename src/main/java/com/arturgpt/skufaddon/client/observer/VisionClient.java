package com.arturgpt.skufaddon.client.observer;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.observer.ServerVisionAssembler;
import com.arturgpt.skufaddon.observer.VisionNetwork;

import net.minecraft.client.CameraType;
import net.minecraft.client.KeyMapping;
import net.minecraft.client.Minecraft;
import net.minecraft.client.Screenshot;
import net.minecraft.client.gui.components.EditBox;
import net.minecraft.client.gui.screens.ChatScreen;
import net.minecraft.client.gui.screens.Screen;
import net.minecraft.client.gui.screens.controls.KeyBindsScreen;
import net.minecraft.client.gui.screens.inventory.AbstractContainerScreen;
import net.minecraft.network.chat.Component;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.world.inventory.Slot;
import net.minecraft.world.item.ItemStack;
import net.minecraftforge.api.distmarker.Dist;
import net.minecraftforge.client.event.RegisterKeyMappingsEvent;
import net.minecraftforge.client.event.ScreenEvent;
import net.minecraftforge.event.TickEvent;
import net.minecraftforge.eventbus.api.SubscribeEvent;
import net.minecraftforge.fml.common.Mod;
import net.minecraftforge.registries.ForgeRegistries;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import com.mojang.blaze3d.platform.InputConstants;
import com.mojang.blaze3d.platform.NativeImage;
import org.lwjgl.glfw.GLFW;

import java.awt.Graphics2D;
import java.awt.RenderingHints;
import java.awt.image.BufferedImage;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.util.Iterator;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicReference;

import javax.imageio.IIOImage;
import javax.imageio.ImageIO;
import javax.imageio.ImageWriteParam;
import javax.imageio.ImageWriter;
import javax.imageio.stream.ImageOutputStream;

/**
 * Клиентский захват кадра для Vision («Зрение» Бога А):
 * - Горячая клавиша F9 (переназначаемая) или S2C CaptureRequest;
 * - Снятие NativeImage строго в RenderTickEvent.Phase.END + немедленное освобождение памяти;
 * - Ресайз до 640x360 и сжатие JPEG в фоновом потоке -> отправка чанками по 24 КБ на сервер.
 */
@Mod.EventBusSubscriber(modid = SkufAddon.MOD_ID, value = Dist.CLIENT)
public final class VisionClient {

    private static final int MAX_WIDTH = 640;
    private static final int MAX_HEIGHT = 360;
    private static final int CHUNK_SIZE = 24_000;
    private static final int RECOMPRESS_THRESHOLD = 170_000;

    static final KeyMapping LOOK_KEY = new KeyMapping(
            "key.skufaddon.vision_look",
            InputConstants.Type.KEYSYM,
            GLFW.GLFW_KEY_F9,
            "itemGroup.skufaddon");

    private record PendingCapture(int requestId, String caption, boolean waitForNoScreen, Runnable onCaptured) {}

    private static final AtomicReference<PendingCapture> PENDING = new AtomicReference<>(null);
    private static final ExecutorService ENCODE_POOL = Executors.newSingleThreadExecutor(r -> {
        Thread t = new Thread(r, "skuf-vision-encode");
        t.setDaemon(true);
        return t;
    });

    @Mod.EventBusSubscriber(modid = SkufAddon.MOD_ID, value = Dist.CLIENT, bus = Mod.EventBusSubscriber.Bus.MOD)
    public static final class Keys {

        @SubscribeEvent
        public static void register(RegisterKeyMappingsEvent event) {
            event.register(LOOK_KEY);
        }
    }

    private VisionClient() {}

    public static void enqueueCapture(int requestId, String caption) {
        PENDING.set(new PendingCapture(requestId, caption != null ? caption : "", false, null));
    }

    public static void enqueueCleanDmCapture(String caption, Runnable onCaptured) {
        String raw = ServerVisionAssembler.DM_VISION_PREFIX + (caption != null ? caption.trim() : "");
        PENDING.set(new PendingCapture(0, raw, true, onCaptured));
    }

    public static void handleGuiTelemetryRequest(int requestId) {
        Minecraft mc = Minecraft.getInstance();
        if (mc.player == null || mc.getConnection() == null) {
            return;
        }
        JsonObject snap = collectClientGuiSnapshot(mc);
        VisionNetwork.sendGuiTelemetryResponse(requestId, snap.toString());
    }

    static JsonObject collectClientGuiSnapshot(Minecraft mc) {
        JsonObject out = new JsonObject();
        try {
            CameraType cam = mc.options != null ? mc.options.getCameraType() : CameraType.FIRST_PERSON;
            out.addProperty("camera", switch (cam) {
                case THIRD_PERSON_BACK -> "third_person_back";
                case THIRD_PERSON_FRONT -> "third_person_front";
                default -> "first_person";
            });

            Screen screen = mc.screen;
            out.addProperty("screen_open", screen != null);
            if (screen != null) {
                String clsName = screen.getClass().getName();
                out.addProperty("screen_class", screen.getClass().getSimpleName());
                String title = screen.getTitle() != null ? screen.getTitle().getString().trim() : "";
                if (title.length() > 80) {
                    title = title.substring(0, 80);
                }
                if (!title.isEmpty()) {
                    out.addProperty("screen_title", title);
                }
                boolean knownGui = clsName.startsWith("net.minecraft.client.gui.screens.inventory.") ||
                        clsName.startsWith("com.lowdragmc.lowdraglib.gui.modular.") ||
                        screen instanceof DmChatScreen;
                out.addProperty("known_gui", knownGui);

                if (screen instanceof AbstractContainerScreen<?> acs) {
                    Slot hovered = acs.getSlotUnderMouse();
                    if (hovered != null && hovered.hasItem()) {
                        ItemStack stack = hovered.getItem();
                        JsonObject hovObj = new JsonObject();
                        ResourceLocation key = ForgeRegistries.ITEMS.getKey(stack.getItem());
                        if (key != null) {
                            hovObj.addProperty("id", key.toString());
                        }
                        hovObj.addProperty("name", stack.getHoverName().getString());
                        hovObj.addProperty("count", stack.getCount());
                        try {
                            List<Component> lines = Screen.getTooltipFromItem(mc, stack);
                            JsonArray tipArr = new JsonArray();
                            for (int i = 1; i < lines.size() && tipArr.size() < 2; i++) {
                                String lineTxt = lines.get(i).getString().trim();
                                if (lineTxt.isEmpty()) {
                                    continue;
                                }
                                if (lineTxt.length() > 120) {
                                    lineTxt = lineTxt.substring(0, 120);
                                }
                                tipArr.add(lineTxt);
                            }
                            if (tipArr.size() > 0) {
                                hovObj.add("tooltip", tipArr);
                            }
                        } catch (Throwable ignored) {}
                        out.add("hovered_slot", hovObj);
                    }
                }
            }

            JsonObject jei = JeiGuiBridge.capture();
            if (jei != null && !jei.entrySet().isEmpty()) {
                out.add("jei", jei);
            }
            JsonObject emi = EmiGuiBridge.capture();
            if (emi != null && !emi.entrySet().isEmpty()) {
                out.add("emi", emi);
            }
        } catch (Throwable t) {
            SkufAddon.LOGGER.debug("[Observer/Vision] client GUI snapshot failed: {}", t.toString());
        }
        return out;
    }

    @SubscribeEvent
    public static void onClientTick(TickEvent.ClientTickEvent event) {
        if (event.phase != TickEvent.Phase.END) {
            return;
        }
        Minecraft mc = Minecraft.getInstance();
        while (LOOK_KEY.consumeClick()) {
            if (mc.screen == null && mc.player != null) {
                if (Screen.hasShiftDown()) {
                    enqueueCapture(0, ServerVisionAssembler.HOVER_ASK_CAPTION);
                    mc.player.displayClientMessage(Component.literal("[Бог А] Смотрю рецепт под курсором..."), true);
                } else {
                    enqueueCapture(0, "");
                    mc.player.displayClientMessage(Component.literal("[Бог А] Смотрю..."), true);
                }
            }
        }
    }

    @SubscribeEvent
    public static void onScreenKeyPressed(ScreenEvent.KeyPressed.Pre event) {
        Minecraft mc = Minecraft.getInstance();
        if (mc.player == null || mc.level == null) {
            return;
        }
        Screen screen = event.getScreen();
        if (screen == null || screen instanceof ChatScreen || screen instanceof DmChatScreen ||
                screen instanceof KeyBindsScreen) {
            return;
        }
        InputConstants.Key pressed = InputConstants.getKey(event.getKeyCode(), event.getScanCode());
        boolean shiftAsk = Screen.hasShiftDown() && !Screen.hasControlDown() && !Screen.hasAltDown() &&
                LOOK_KEY.getKey().equals(pressed);
        if (!LOOK_KEY.isActiveAndMatches(pressed) && !shiftAsk) {
            return;
        }
        boolean isFunctionKey = event.getKeyCode() >= GLFW.GLFW_KEY_F1 &&
                event.getKeyCode() <= GLFW.GLFW_KEY_F25;
        if (screen.getFocused() instanceof EditBox && !isFunctionKey) {
            return;
        }
        if (shiftAsk) {
            enqueueCapture(0, ServerVisionAssembler.HOVER_ASK_CAPTION);
            mc.player.displayClientMessage(Component.literal("[Бог А] Смотрю рецепт под курсором..."), true);
        } else {
            enqueueCapture(0, "");
            mc.player.displayClientMessage(Component.literal("[Бог А] Смотрю..."), true);
        }
        event.setCanceled(true);
    }

    @SubscribeEvent
    public static void onRenderTick(TickEvent.RenderTickEvent event) {
        if (event.phase != TickEvent.Phase.END) {
            return;
        }
        PendingCapture job = PENDING.getAndSet(null);
        if (job == null) {
            return;
        }
        Minecraft mc = Minecraft.getInstance();
        if (mc.level == null || mc.player == null || mc.getConnection() == null) {
            return;
        }
        if (job.waitForNoScreen() && mc.screen != null) {
            PENDING.compareAndSet(null, job);
            return;
        }

        VisionNetwork.sendGuiTelemetryResponse(0, collectClientGuiSnapshot(mc).toString());

        BufferedImage captured;
        try (NativeImage nativeImg = Screenshot.takeScreenshot(mc.getMainRenderTarget())) {
            captured = toBufferedImageRgb(nativeImg);
        } catch (Throwable t) {
            SkufAddon.LOGGER.warn("[Observer/Vision] screenshot capture failed: {}", t.toString());
            if (job.onCaptured() != null) {
                mc.execute(job.onCaptured());
            }
            return;
        }

        if (job.onCaptured() != null) {
            mc.execute(job.onCaptured());
        }
        ENCODE_POOL.execute(() -> encodeAndSend(captured, job.requestId(), job.caption()));
    }

    /**
     * NativeImage.getPixelRGBA(x, y) в MC 1.20.1 возвращает 32-bit ABGR.
     * Конвертируем в TYPE_INT_RGB (без записи на диск) прямо перед закрытием NativeImage.
     */
    private static BufferedImage toBufferedImageRgb(NativeImage img) {
        int w = img.getWidth();
        int h = img.getHeight();
        BufferedImage out = new BufferedImage(w, h, BufferedImage.TYPE_INT_RGB);
        for (int y = 0; y < h; y++) {
            for (int x = 0; x < w; x++) {
                int abgr = img.getPixelRGBA(x, y);
                int r = abgr & 0xFF;
                int g = (abgr >> 8) & 0xFF;
                int b = (abgr >> 16) & 0xFF;
                out.setRGB(x, y, (r << 16) | (g << 8) | b);
            }
        }
        return out;
    }

    private static void encodeAndSend(BufferedImage src, int requestId, String caption) {
        try {
            BufferedImage scaled = downscale(src, MAX_WIDTH, MAX_HEIGHT);
            byte[] jpeg = encodeJpeg(scaled, 0.72f);
            if (jpeg.length > RECOMPRESS_THRESHOLD) {
                jpeg = encodeJpeg(scaled, 0.52f);
            }
            if (jpeg.length == 0 || jpeg.length > RECOMPRESS_THRESHOLD + 8_000) {
                SkufAddon.LOGGER.warn("[Observer/Vision] encoded JPEG too large or empty ({} bytes)", jpeg.length);
                return;
            }

            final byte[] payloadBytes = jpeg;
            int total = (payloadBytes.length + CHUNK_SIZE - 1) / CHUNK_SIZE;
            Minecraft mc = Minecraft.getInstance();
            mc.execute(() -> {
                if (mc.getConnection() == null) {
                    return;
                }
                for (int i = 0; i < total; i++) {
                    int start = i * CHUNK_SIZE;
                    int len = Math.min(CHUNK_SIZE, payloadBytes.length - start);
                    byte[] slice = new byte[len];
                    System.arraycopy(payloadBytes, start, slice, 0, len);
                    VisionNetwork.sendChunkToServer(requestId, i, total, slice, i == 0 ? caption : "");
                }
            });
        } catch (Throwable t) {
            SkufAddon.LOGGER.warn("[Observer/Vision] encode/send failed: {}", t.toString());
        }
    }

    private static BufferedImage downscale(BufferedImage src, int maxW, int maxH) {
        int sw = src.getWidth();
        int sh = src.getHeight();
        if (sw <= maxW && sh <= maxH) {
            return src;
        }
        double scale = Math.min((double) maxW / sw, (double) maxH / sh);
        int dw = Math.max(1, (int) Math.round(sw * scale));
        int dh = Math.max(1, (int) Math.round(sh * scale));
        BufferedImage dst = new BufferedImage(dw, dh, BufferedImage.TYPE_INT_RGB);
        Graphics2D g2 = dst.createGraphics();
        g2.setRenderingHint(RenderingHints.KEY_INTERPOLATION, RenderingHints.VALUE_INTERPOLATION_BILINEAR);
        g2.drawImage(src, 0, 0, dw, dh, null);
        g2.dispose();
        return dst;
    }

    private static byte[] encodeJpeg(BufferedImage image, float quality) throws IOException {
        ByteArrayOutputStream baos = new ByteArrayOutputStream(32_768);
        Iterator<ImageWriter> writers = ImageIO.getImageWritersByFormatName("jpg");
        if (!writers.hasNext()) {
            throw new IOException("No JPEG ImageWriter available");
        }
        ImageWriter writer = writers.next();
        try (ImageOutputStream ios = ImageIO.createImageOutputStream(baos)) {
            writer.setOutput(ios);
            ImageWriteParam param = writer.getDefaultWriteParam();
            if (param.canWriteCompressed()) {
                param.setCompressionMode(ImageWriteParam.MODE_EXPLICIT);
                param.setCompressionQuality(quality);
            }
            writer.write(null, new IIOImage(image, null, null), param);
        } finally {
            writer.dispose();
        }
        return baos.toByteArray();
    }
}
