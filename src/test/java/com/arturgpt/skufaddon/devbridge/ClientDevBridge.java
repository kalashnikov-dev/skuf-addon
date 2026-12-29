package com.arturgpt.skufaddon.devbridge;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.client.observer.DmChatClient;
import com.arturgpt.skufaddon.client.observer.DmChatScreen;
import com.arturgpt.skufaddon.client.observer.DmUiConfig;
import com.arturgpt.skufaddon.client.observer.VoiceClient;
import com.arturgpt.skufaddon.observer.DmChatNetwork;
import com.arturgpt.skufaddon.observer.ObserverHttpClient;
import com.arturgpt.skufaddon.observer.VoiceCallManager;
import com.arturgpt.skufaddon.observer.VoiceDevTap;
import com.arturgpt.skufaddon.observer.VoiceMicManager;

import net.minecraft.client.KeyMapping;
import net.minecraft.client.Minecraft;
import net.minecraft.client.Screenshot;
import net.minecraft.client.gui.components.AbstractButton;
import net.minecraft.client.gui.components.AbstractWidget;
import net.minecraft.client.gui.components.Checkbox;
import net.minecraft.client.gui.components.EditBox;
import net.minecraft.client.gui.components.events.GuiEventListener;
import net.minecraft.client.gui.screens.ConnectScreen;
import net.minecraft.client.gui.screens.Screen;
import net.minecraft.client.multiplayer.ServerData;
import net.minecraft.client.multiplayer.resolver.ServerAddress;
import net.minecraft.client.player.LocalPlayer;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.level.storage.LevelSummary;
import net.minecraftforge.api.distmarker.Dist;
import net.minecraftforge.client.ForgeHooksClient;
import net.minecraftforge.client.event.ClientChatReceivedEvent;
import net.minecraftforge.client.event.RenderGuiEvent;
import net.minecraftforge.client.event.RenderLevelStageEvent;
import net.minecraftforge.client.event.ScreenEvent;
import net.minecraftforge.event.GameShuttingDownEvent;
import net.minecraftforge.event.TickEvent;
import net.minecraftforge.eventbus.api.EventPriority;
import net.minecraftforge.eventbus.api.SubscribeEvent;
import net.minecraftforge.fml.common.Mod;
import net.minecraftforge.fml.event.lifecycle.FMLClientSetupEvent;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import com.mojang.blaze3d.platform.InputConstants;
import com.mojang.blaze3d.platform.NativeImage;
import org.lwjgl.glfw.GLFW;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.TimeUnit;
import java.util.function.Supplier;

/**
 * Dev-only client bridge (lives exclusively in src/test, never packaged in release JAR).
 * Enabled ONLY when JVM flag -Dskufaddon.devBridge=true is passed (via ./gradlew runDevClient).
 */
@Mod.EventBusSubscriber(modid = SkufAddon.MOD_ID, value = Dist.CLIENT)
public final class ClientDevBridge {

    private static final int MAX_CHAT_HISTORY = 30;
    private static final long ACTION_TIMEOUT_MS = 10_000L;
    private static final DateTimeFormatter TS_FMT = DateTimeFormatter.ofPattern("yyyyMMdd_HHmmss_SSS");

    private static final Deque<String> RECENT_CHAT = new ArrayDeque<>();
    private static final ConcurrentLinkedQueue<ScreenshotJob> SCREENSHOT_QUEUE = new ConcurrentLinkedQueue<>();

    private record ScreenshotJob(String label, CompletableFuture<JsonObject> future) {}

    private ClientDevBridge() {}

    @Mod.EventBusSubscriber(modid = SkufAddon.MOD_ID, value = Dist.CLIENT, bus = Mod.EventBusSubscriber.Bus.MOD)
    public static final class ModLifecycle {

        @SubscribeEvent
        public static void onClientSetup(FMLClientSetupEvent event) {
            if (!Boolean.getBoolean("skufaddon.devBridge")) {
                return;
            }
            int port = Integer.getInteger("skufaddon.devBridgePort", 8089);
            VoiceDevTap.setBaseDir(Minecraft.getInstance().gameDirectory.toPath().resolve("devbridge_audio"));
            DevBridgeHttpServer.start(port);
        }
    }

    @SubscribeEvent
    public static void onShutdown(GameShuttingDownEvent event) {
        DevBridgeVideoRecorder.stopIfRecording();
        DevBridgeHttpServer.stop();
    }

    @SubscribeEvent(priority = EventPriority.LOWEST)
    public static void onRenderHudForRecord(RenderGuiEvent.Post event) {
        if (!DevBridgeVideoRecorder.isRecording()) {
            return;
        }
        Minecraft mc = Minecraft.getInstance();
        if (mc.screen == null) {
            event.getGuiGraphics().flush();
            DevBridgeVideoRecorder.onRenderFrame(mc);
        }
    }

    @SubscribeEvent(priority = EventPriority.LOWEST)
    public static void onRenderScreenForRecord(ScreenEvent.Render.Post event) {
        if (!DevBridgeVideoRecorder.isRecording()) {
            return;
        }
        Minecraft mc = Minecraft.getInstance();
        if (mc.screen != null && event.getScreen() == mc.screen) {
            event.getGuiGraphics().flush();
            DevBridgeVideoRecorder.onRenderFrame(mc);
        }
    }

    @SubscribeEvent
    public static void onRenderLevelForRecord(RenderLevelStageEvent event) {
        if (event.getStage() != RenderLevelStageEvent.Stage.AFTER_LEVEL || !DevBridgeVideoRecorder.isRecording()) {
            return;
        }
        Minecraft mc = Minecraft.getInstance();
        if (mc.screen == null && mc.options.hideGui) {
            DevBridgeVideoRecorder.onRenderFrame(mc);
        }
    }

    @SubscribeEvent
    public static void onClientChat(ClientChatReceivedEvent event) {
        if (!DevBridgeHttpServer.isRunning()) {
            return;
        }
        String text = event.getMessage() != null ? event.getMessage().getString() : "";
        if (text.isBlank()) {
            return;
        }
        synchronized (RECENT_CHAT) {
            RECENT_CHAT.addLast(text);
            while (RECENT_CHAT.size() > MAX_CHAT_HISTORY) {
                RECENT_CHAT.removeFirst();
            }
        }
    }

    @SubscribeEvent
    public static void onRenderTick(TickEvent.RenderTickEvent event) {
        if (event.phase != TickEvent.Phase.END || SCREENSHOT_QUEUE.isEmpty()) {
            return;
        }
        Minecraft mc = Minecraft.getInstance();
        ScreenshotJob job;
        while ((job = SCREENSHOT_QUEUE.poll()) != null) {
            try (NativeImage img = Screenshot.takeScreenshot(mc.getMainRenderTarget())) {
                Path dir = mc.gameDirectory.toPath().resolve("screenshots");
                Files.createDirectories(dir);
                String safeLabel = sanitizeLabel(job.label());
                String fileName = "devbridge_" + TS_FMT.format(LocalDateTime.now()) +
                        (safeLabel.isEmpty() ? "" : "_" + safeLabel) + ".png";
                Path out = dir.resolve(fileName).toAbsolutePath();
                img.writeToFile(out);

                JsonObject res = new JsonObject();
                res.addProperty("path", out.toString());
                res.addProperty("width", img.getWidth());
                res.addProperty("height", img.getHeight());
                job.future().complete(res);
            } catch (Throwable t) {
                job.future().completeExceptionally(t);
            }
        }
    }

    static <T> T onClientThread(Supplier<T> task) throws Exception {
        Minecraft mc = Minecraft.getInstance();
        CompletableFuture<T> future = new CompletableFuture<>();
        mc.execute(() -> {
            try {
                future.complete(task.get());
            } catch (Throwable t) {
                future.completeExceptionally(t);
            }
        });
        return future.get(ACTION_TIMEOUT_MS, TimeUnit.MILLISECONDS);
    }

    /** Guardrail: block write ops on non-localhost remote multiplayer servers. */
    static boolean isWriteAllowed() throws Exception {
        return onClientThread(() -> {
            Minecraft mc = Minecraft.getInstance();
            if (mc.level == null || mc.hasSingleplayerServer()) {
                return true;
            }
            ServerData server = mc.getCurrentServer();
            if (server == null || server.ip == null) {
                return true;
            }
            String host = server.ip.trim().toLowerCase(Locale.ROOT);
            return host.equals("localhost") ||
                    host.startsWith("localhost:") ||
                    host.equals("127.0.0.1") ||
                    host.startsWith("127.0.0.1:") ||
                    host.startsWith("[::1]");
        });
    }

    static JsonObject getState() throws Exception {
        return onClientThread(() -> {
            Minecraft mc = Minecraft.getInstance();
            JsonObject out = new JsonObject();
            out.addProperty("in_world", mc.level != null && mc.player != null);
            out.addProperty("singleplayer", mc.hasSingleplayerServer());
            Screen screen = mc.screen;
            if (screen != null) {
                out.addProperty("screen", screen.getClass().getSimpleName());
                out.addProperty("screen_class", screen.getClass().getName());
            } else {
                out.add("screen", com.google.gson.JsonNull.INSTANCE);
            }

            LocalPlayer player = mc.player;
            if (player != null && mc.level != null) {
                JsonObject p = new JsonObject();
                p.addProperty("name", player.getGameProfile().getName());
                p.addProperty("x", Math.round(player.getX() * 100.0) / 100.0);
                p.addProperty("y", Math.round(player.getY() * 100.0) / 100.0);
                p.addProperty("z", Math.round(player.getZ() * 100.0) / 100.0);
                p.addProperty("yaw", Math.round(player.getYRot() * 10.0) / 10.0);
                p.addProperty("pitch", Math.round(player.getXRot() * 10.0) / 10.0);
                p.addProperty("dimension", mc.level.dimension().location().toString());
                p.addProperty("health", player.getHealth());
                out.add("player", p);
            }

            JsonArray saves = new JsonArray();
            if (mc.level == null) {
                try {
                    List<LevelSummary> levels = mc.getLevelSource().loadLevelSummaries(
                            mc.getLevelSource().findLevelCandidates()).getNow(List.of());
                    for (LevelSummary lvl : levels) {
                        saves.add(lvl.getLevelId());
                    }
                } catch (Throwable ignored) {}
            }
            out.add("saves", saves);

            JsonArray chat = new JsonArray();
            synchronized (RECENT_CHAT) {
                for (String line : RECENT_CHAT) {
                    chat.add(line);
                }
            }
            out.add("recent_chat", chat);
            return out;
        });
    }

    static JsonObject getScreen() throws Exception {
        return onClientThread(() -> describeScreen(Minecraft.getInstance().screen));
    }

    private static JsonObject describeScreen(Screen screen) {
        JsonObject out = new JsonObject();
        if (screen == null) {
            out.add("screen", com.google.gson.JsonNull.INSTANCE);
            out.add("elements", new JsonArray());
            return out;
        }
        out.addProperty("screen", screen.getClass().getSimpleName());
        out.addProperty("class", screen.getClass().getName());
        out.addProperty("title", screen.getTitle() != null ? screen.getTitle().getString() : "");
        out.addProperty("width", screen.width);
        out.addProperty("height", screen.height);

        JsonArray elements = new JsonArray();
        List<AbstractWidget> widgets = collectWidgets(screen);
        for (int i = 0; i < widgets.size(); i++) {
            AbstractWidget w = widgets.get(i);
            JsonObject el = new JsonObject();
            el.addProperty("id", i);
            String kind = w instanceof Checkbox ? "checkbox" :
                    w instanceof EditBox ? "textField" :
                            w instanceof AbstractButton ? "button" : "other";
            el.addProperty("kind", kind);
            el.addProperty("type", w.getClass().getSimpleName());
            el.addProperty("text", w.getMessage() != null ? w.getMessage().getString() : "");
            el.addProperty("enabled", w.active);
            el.addProperty("visible", w.visible);
            if (w instanceof Checkbox cb) {
                el.addProperty("selected", cb.selected());
            }
            if (w instanceof EditBox eb) {
                el.addProperty("value", eb.getValue());
            }
            el.addProperty("x", w.getX());
            el.addProperty("y", w.getY());
            el.addProperty("w", w.getWidth());
            el.addProperty("h", w.getHeight());
            elements.add(el);
        }
        out.add("elements", elements);
        return out;
    }

    private static List<AbstractWidget> collectWidgets(Screen screen) {
        List<AbstractWidget> out = new ArrayList<>();
        for (GuiEventListener child : screen.children()) {
            if (child instanceof AbstractWidget widget) {
                out.add(widget);
            }
        }
        return out;
    }

    static JsonObject click(Integer elementId, Double x, Double y, int button) throws Exception {
        return onClientThread(() -> {
            Minecraft mc = Minecraft.getInstance();
            Screen screen = mc.screen;
            if (screen == null) {
                JsonObject err = new JsonObject();
                err.addProperty("ok", false);
                err.addProperty("error", "No screen is currently open");
                return err;
            }
            double clickX;
            double clickY;
            if (elementId != null) {
                List<AbstractWidget> widgets = collectWidgets(screen);
                if (elementId < 0 || elementId >= widgets.size()) {
                    JsonObject err = new JsonObject();
                    err.addProperty("ok", false);
                    err.addProperty("error", "Widget id out of range: " + elementId);
                    return err;
                }
                AbstractWidget w = widgets.get(elementId);
                clickX = w.getX() + w.getWidth() / 2.0;
                clickY = w.getY() + w.getHeight() / 2.0;
            } else if (x != null && y != null) {
                clickX = x;
                clickY = y;
            } else {
                JsonObject err = new JsonObject();
                err.addProperty("ok", false);
                err.addProperty("error", "Provide either 'id' or ('x', 'y')");
                return err;
            }

            boolean handled = screen.mouseClicked(clickX, clickY, button);
            JsonObject res = new JsonObject();
            res.addProperty("ok", true);
            res.addProperty("handled", handled);
            res.addProperty("x", clickX);
            res.addProperty("y", clickY);
            res.add("after", describeScreen(mc.screen));
            return res;
        });
    }

    static JsonObject pressKey(String keyName) throws Exception {
        int glfw = resolveGlfwKey(keyName);
        if (glfw == GLFW.GLFW_KEY_UNKNOWN) {
            JsonObject err = new JsonObject();
            err.addProperty("ok", false);
            err.addProperty("error", "Unknown key: " + keyName);
            return err;
        }
        return onClientThread(() -> {
            Minecraft mc = Minecraft.getInstance();
            boolean handled = false;
            if (mc.screen != null) {
                if (glfw == GLFW.GLFW_KEY_ESCAPE && mc.screen.shouldCloseOnEsc()) {
                    mc.screen.onClose();
                    handled = true;
                } else {
                    handled = ForgeHooksClient.onScreenKeyPressedPre(mc.screen, glfw, 0, 0);
                    if (!handled) {
                        handled = mc.screen.keyPressed(glfw, 0, 0);
                    }
                    if (!handled) {
                        handled = ForgeHooksClient.onScreenKeyPressedPost(mc.screen, glfw, 0, 0);
                    }
                }
            } else {
                if (glfw == GLFW.GLFW_KEY_ESCAPE) {
                    mc.pauseGame(false);
                    handled = true;
                } else {
                    InputConstants.Key inputKey = InputConstants.Type.KEYSYM.getOrCreate(glfw);
                    KeyMapping.click(inputKey);
                    handled = true;
                }
            }
            JsonObject res = new JsonObject();
            res.addProperty("ok", true);
            res.addProperty("key", keyName);
            res.addProperty("glfw", glfw);
            res.addProperty("handled", handled);
            return res;
        });
    }

    static JsonObject setText(int elementId, String text) throws Exception {
        return onClientThread(() -> {
            Minecraft mc = Minecraft.getInstance();
            Screen screen = mc.screen;
            if (screen == null) {
                JsonObject err = new JsonObject();
                err.addProperty("ok", false);
                err.addProperty("error", "No screen is currently open");
                return err;
            }
            List<AbstractWidget> widgets = collectWidgets(screen);
            if (elementId < 0 || elementId >= widgets.size()) {
                JsonObject err = new JsonObject();
                err.addProperty("ok", false);
                err.addProperty("error", "Widget id out of range: " + elementId);
                return err;
            }
            AbstractWidget w = widgets.get(elementId);
            if (!(w instanceof EditBox eb)) {
                JsonObject err = new JsonObject();
                err.addProperty("ok", false);
                err.addProperty("error", "Widget " + elementId + " is not an EditBox");
                return err;
            }
            eb.setValue(text != null ? text : "");
            JsonObject res = new JsonObject();
            res.addProperty("ok", true);
            res.addProperty("value", eb.getValue());
            return res;
        });
    }

    static JsonObject sendChat(String message) throws Exception {
        return onClientThread(() -> {
            Minecraft mc = Minecraft.getInstance();
            LocalPlayer player = mc.player;
            if (player == null || player.connection == null) {
                JsonObject err = new JsonObject();
                err.addProperty("ok", false);
                err.addProperty("error", "Player is not in a world");
                return err;
            }
            String trimmed = message == null ? "" : message.trim();
            if (trimmed.isEmpty()) {
                JsonObject err = new JsonObject();
                err.addProperty("ok", false);
                err.addProperty("error", "Empty message");
                return err;
            }
            if (trimmed.startsWith("/")) {
                player.connection.sendCommand(trimmed.substring(1));
            } else {
                player.connection.sendChat(trimmed);
            }
            JsonObject res = new JsonObject();
            res.addProperty("ok", true);
            res.addProperty("sent", trimmed);
            return res;
        });
    }

    static JsonObject joinWorld(String requestedWorld) throws Exception {
        return onClientThread(() -> {
            Minecraft mc = Minecraft.getInstance();
            if (mc.level != null) {
                JsonObject err = new JsonObject();
                err.addProperty("ok", false);
                err.addProperty("error", "Already in a world");
                return err;
            }
            String worldId = requestedWorld != null ? requestedWorld.trim() : "";
            if (worldId.isEmpty()) {
                try {
                    List<LevelSummary> levels = mc.getLevelSource()
                            .loadLevelSummaries(mc.getLevelSource().findLevelCandidates())
                            .get(3, TimeUnit.SECONDS);
                    if (levels.isEmpty()) {
                        JsonObject err = new JsonObject();
                        err.addProperty("ok", false);
                        err.addProperty("error", "No singleplayer saves found in run/saves");
                        return err;
                    }
                    worldId = levels.get(0).getLevelId();
                } catch (Exception e) {
                    JsonObject err = new JsonObject();
                    err.addProperty("ok", false);
                    err.addProperty("error", "Failed to list saves: " + e);
                    return err;
                }
            }
            mc.createWorldOpenFlows().loadLevel(mc.screen, worldId);
            JsonObject res = new JsonObject();
            res.addProperty("ok", true);
            res.addProperty("loading_world", worldId);
            return res;
        });
    }

    static JsonObject joinServer(String host, int port) throws Exception {
        String cleanHost = (host == null || host.isBlank()) ? "127.0.0.1" : host.trim();
        int effPort = port > 0 ? port : 25565;
        return onClientThread(() -> {
            Minecraft mc = Minecraft.getInstance();
            if (mc.level != null) {
                JsonObject err = new JsonObject();
                err.addProperty("ok", false);
                err.addProperty("error", "Already in a world");
                return err;
            }
            String addr = cleanHost + ":" + effPort;
            ServerData data = new ServerData("LocalTest", addr, false);
            ConnectScreen.startConnecting(mc.screen, mc, new ServerAddress(cleanHost, effPort), data, false);
            JsonObject res = new JsonObject();
            res.addProperty("ok", true);
            res.addProperty("connecting_to", addr);
            return res;
        });
    }

    static JsonObject getDmState() throws Exception {
        return onClientThread(() -> {
            Minecraft mc = Minecraft.getInstance();
            JsonObject out = new JsonObject();
            out.addProperty("ok", true);
            out.addProperty("screen_open", mc.screen instanceof DmChatScreen);
            if (mc.screen instanceof DmChatScreen dmScreen) {
                out.addProperty("scroll_y", dmScreen.getScrollY());
                out.addProperty("max_scroll", dmScreen.getMaxScroll());
                out.addProperty("panel_w", dmScreen.getPanelW());
                out.addProperty("panel_h", dmScreen.getPanelH());
            }
            DmUiConfig cfg = DmUiConfig.get();
            out.addProperty("theme", cfg.themeId);
            out.addProperty("overlay_mode", cfg.overlayMode);
            out.addProperty("dm_tts", cfg.dmTtsEnabled);
            out.addProperty("proactive_mode", cfg.proactiveMode);
            out.addProperty("entry_count", DmChatClient.getEntryCount());
            out.addProperty("unread_count", DmChatClient.getUnreadCount());
            out.addProperty("last_text", DmChatClient.getLastText());
            out.addProperty("thinking", DmChatClient.isThinking());
            out.addProperty("mic_mode", DmChatClient.micMode());
            out.addProperty("in_call", DmChatClient.isInCall());
            out.addProperty("has_more", DmChatClient.hasMore());
            out.addProperty("history_loaded", DmChatClient.isHistoryLoaded());
            JsonArray arr = new JsonArray();
            List<DmChatNetwork.DmEntry> entries = DmChatClient.snapshotEntries();
            int start = Math.max(0, entries.size() - 20);
            for (int i = start; i < entries.size(); i++) {
                DmChatNetwork.DmEntry e = entries.get(i);
                JsonObject item = new JsonObject();
                item.addProperty("from_boga", e.fromBogA());
                item.addProperty("voice", e.voice());
                item.addProperty("text", e.text());
                arr.add(item);
            }
            out.add("entries", arr);
            return out;
        });
    }

    static JsonObject takeScreenshot(String label) throws Exception {
        CompletableFuture<JsonObject> future = new CompletableFuture<>();
        SCREENSHOT_QUEUE.add(new ScreenshotJob(label != null ? label : "", future));
        return future.get(ACTION_TIMEOUT_MS, TimeUnit.MILLISECONDS);
    }

    static JsonObject getVoiceStatus() throws Exception {
        return onClientThread(VoiceClient::getTelemetry);
    }

    static JsonObject getVoiceClips(int sinceId) {
        List<VoiceDevTap.ClipRecord> list = VoiceDevTap.getClipsSince(sinceId);
        JsonArray arr = new JsonArray();
        for (VoiceDevTap.ClipRecord c : list) {
            JsonObject item = new JsonObject();
            item.addProperty("id", c.id());
            item.addProperty("started_at_ms", c.startedAtMs());
            item.addProperty("recorded_at_ms", c.recordedAtMs());
            item.addProperty("duration_ms", c.durationMs());
            item.addProperty("sample_rate", c.sampleRate());
            item.addProperty("rms_db", c.rmsDb());
            item.addProperty("role", c.role());
            item.addProperty("transport", c.transport());
            item.addProperty("label", c.label());
            item.addProperty("wav_path", c.wavPath());
            arr.add(item);
        }
        JsonObject out = new JsonObject();
        out.addProperty("ok", true);
        out.addProperty("latest_id", VoiceDevTap.latestClipId());
        out.add("clips", arr);
        return out;
    }

    static JsonObject clearVoiceClips() {
        int cleared = VoiceDevTap.clear();
        JsonObject out = new JsonObject();
        out.addProperty("ok", true);
        out.addProperty("cleared", cleared);
        return out;
    }

    static JsonObject recordStart(JsonObject body) throws Exception {
        String label = body.has("label") && !body.get("label").isJsonNull() ? body.get("label").getAsString() : "";
        int fps = body.has("fps") && !body.get("fps").isJsonNull() ? body.get("fps").getAsInt() : 30;
        double scale = body.has("scale") && !body.get("scale").isJsonNull() ? body.get("scale").getAsDouble() : 1.0;
        int maxSeconds = body.has("max_seconds") && !body.get("max_seconds").isJsonNull() ?
                body.get("max_seconds").getAsInt() : 180;
        boolean muxAudio = !body.has("mux_audio") || body.get("mux_audio").isJsonNull() ||
                body.get("mux_audio").getAsBoolean();
        return onClientThread(
                () -> DevBridgeVideoRecorder.start(Minecraft.getInstance(), label, fps, scale, maxSeconds, muxAudio));
    }

    static JsonObject recordStop() {
        return DevBridgeVideoRecorder.stop();
    }

    static JsonObject recordStatus() {
        return DevBridgeVideoRecorder.status();
    }

    static JsonObject playVoiceTone() throws Exception {
        return onClientThread(() -> {
            VoiceClient.playTestTone();
            return VoiceClient.getTelemetry();
        });
    }

    static JsonObject injectVoiceWav(String wavPath, boolean whispering, String micModeRaw) throws Exception {
        if (wavPath == null || wavPath.isBlank()) {
            JsonObject err = new JsonObject();
            err.addProperty("ok", false);
            err.addProperty("error", "Missing wav_path");
            return err;
        }
        Path p = Path.of(wavPath);
        if (!Files.isRegularFile(p)) {
            JsonObject err = new JsonObject();
            err.addProperty("ok", false);
            err.addProperty("error", "WAV file not found: " + p);
            return err;
        }
        byte[] wavBytes = Files.readAllBytes(p);
        if (wavBytes.length <= 44) {
            JsonObject err = new JsonObject();
            err.addProperty("ok", false);
            err.addProperty("error", "Invalid/empty WAV file");
            return err;
        }
        VoiceMicManager.MicMode parsedMode = VoiceMicManager.MicMode.fromCode(micModeRaw);
        VoiceMicManager.MicMode mode = parsedMode != null ? parsedMode : VoiceMicManager.MicMode.WAKE;

        return onClientThread(() -> {
            Minecraft mc = Minecraft.getInstance();
            MinecraftServer server = mc.getSingleplayerServer();
            if (server == null || mc.player == null) {
                JsonObject err = new JsonObject();
                err.addProperty("ok", false);
                err.addProperty("error", "Not inside an active singleplayer world");
                return err;
            }
            var uuid = mc.player.getUUID();
            VoiceDevTap.recordWavFile(p, System.currentTimeMillis(), "player", "voice_wav",
                    whispering ? "whisper" : mode.code());
            server.execute(() -> {
                ServerPlayer sp = server.getPlayerList().getPlayer(uuid);
                if (sp != null && !sp.hasDisconnected()) {
                    ObserverHttpClient.sendVoiceInputAsync(server, sp, wavBytes, whispering, mode);
                }
            });
            JsonObject res = new JsonObject();
            res.addProperty("ok", true);
            res.addProperty("bytes", wavBytes.length);
            res.addProperty("whispering", whispering);
            res.addProperty("mic_mode", mode.code());
            return res;
        });
    }

    /** Injects a 16 kHz mono WAV file directly into the active /boga call WebSocket stream (dev-only). */
    static JsonObject injectCallWav(String wavPath) throws Exception {
        if (!isWriteAllowed()) {
            JsonObject err = new JsonObject();
            err.addProperty("ok", false);
            err.addProperty("error", "Refusing write op on non-localhost multiplayer server");
            return err;
        }
        if (wavPath == null || wavPath.isBlank()) {
            JsonObject err = new JsonObject();
            err.addProperty("ok", false);
            err.addProperty("error", "Missing wav_path");
            return err;
        }
        Path p = Path.of(wavPath);
        if (!Files.isRegularFile(p)) {
            JsonObject err = new JsonObject();
            err.addProperty("ok", false);
            err.addProperty("error", "WAV file not found: " + p);
            return err;
        }
        byte[] pcmBytes;
        try (var ais = javax.sound.sampled.AudioSystem.getAudioInputStream(p.toFile())) {
            pcmBytes = ais.readAllBytes();
        } catch (Exception ignored) {
            byte[] wavBytes = Files.readAllBytes(p);
            int dataOffset = findWavDataOffset(wavBytes);
            if (dataOffset < 0 || dataOffset >= wavBytes.length) {
                JsonObject err = new JsonObject();
                err.addProperty("ok", false);
                err.addProperty("error", "Invalid/empty WAV file");
                return err;
            }
            pcmBytes = java.util.Arrays.copyOfRange(wavBytes, dataOffset, wavBytes.length);
        }
        if (pcmBytes.length < 2) {
            JsonObject err = new JsonObject();
            err.addProperty("ok", false);
            err.addProperty("error", "Invalid/empty WAV PCM payload");
            return err;
        }
        short[] samples = new short[pcmBytes.length / 2];
        java.nio.ByteBuffer.wrap(pcmBytes, 0, samples.length * 2)
                .order(java.nio.ByteOrder.LITTLE_ENDIAN)
                .asShortBuffer()
                .get(samples);

        return onClientThread(() -> {
            Minecraft mc = Minecraft.getInstance();
            MinecraftServer server = mc.getSingleplayerServer();
            if (server == null || mc.player == null) {
                JsonObject err = new JsonObject();
                err.addProperty("ok", false);
                err.addProperty("error", "Not inside an active singleplayer world");
                return err;
            }
            var uuid = mc.player.getUUID();
            boolean inCall = VoiceCallManager.isPlayerInActiveCall(uuid);
            VoiceDevTap.recordWavFile(p, System.currentTimeMillis(), "player", "call_wav",
                    inCall ? "call" : "call_inactive");
            Thread tx = new Thread(() -> {
                int chunk = 960;
                for (int off = 0; off < samples.length; off += chunk) {
                    int end = Math.min(samples.length, off + chunk);
                    short[] slice = java.util.Arrays.copyOfRange(samples, off, end);
                    ServerPlayer sp = server.getPlayerList().getPlayer(uuid);
                    if (sp == null || sp.hasDisconnected()) {
                        return;
                    }
                    VoiceCallManager.onAudioFrame(sp, slice);
                    try {
                        Thread.sleep(40L);
                    } catch (InterruptedException e) {
                        Thread.currentThread().interrupt();
                        return;
                    }
                }
                ServerPlayer sp = server.getPlayerList().getPlayer(uuid);
                if (sp != null && !sp.hasDisconnected()) {
                    VoiceCallManager.onAudioEnd(sp);
                }
            }, "skuf-devbridge-callwav");
            tx.setDaemon(true);
            tx.start();

            JsonObject res = new JsonObject();
            res.addProperty("ok", true);
            res.addProperty("samples", samples.length);
            res.addProperty("in_call", inCall);
            return res;
        });
    }

    static JsonObject useHeldItem(boolean shift, boolean release) throws Exception {
        return onClientThread(() -> {
            Minecraft mc = Minecraft.getInstance();
            if (mc.player == null || mc.gameMode == null) {
                JsonObject err = new JsonObject();
                err.addProperty("ok", false);
                err.addProperty("error", "Not in world");
                return err;
            }
            if (release) {
                mc.gameMode.releaseUsingItem(mc.player);
                mc.player.setShiftKeyDown(false);
            } else {
                mc.player.setShiftKeyDown(shift);
                mc.gameMode.useItem(mc.player, net.minecraft.world.InteractionHand.MAIN_HAND);
            }
            JsonObject res = new JsonObject();
            res.addProperty("ok", true);
            res.addProperty("shift", shift);
            res.addProperty("release", release);
            res.addProperty("screen", mc.screen != null ? mc.screen.getClass().getSimpleName() : null);
            return res;
        });
    }

    static JsonObject getPhoneState() throws Exception {
        return onClientThread(() -> {
            Minecraft mc = Minecraft.getInstance();
            JsonObject res = new JsonObject();
            res.addProperty("selfState", com.arturgpt.skufaddon.client.phone.PhoneClientState.selfState());
            res.addProperty("peerName", com.arturgpt.skufaddon.client.phone.PhoneClientState.peerName());
            res.addProperty("bogaCall", com.arturgpt.skufaddon.client.phone.PhoneClientState.isBogACall());
            res.addProperty("incoming", com.arturgpt.skufaddon.client.phone.PhoneClientState.isIncoming());
            res.addProperty("outgoing", com.arturgpt.skufaddon.client.phone.PhoneClientState.isOutgoing());
            res.addProperty("speakerphone", com.arturgpt.skufaddon.client.phone.PhoneClientState.isSpeakerphone());
            res.addProperty("incomingBanner",
                    com.arturgpt.skufaddon.client.phone.PhoneClientState.hasIncomingBanner());
            res.addProperty("incomingCaller",
                    com.arturgpt.skufaddon.client.phone.PhoneClientState.incomingCallerBanner());
            var pending = com.arturgpt.skufaddon.client.phone.PhoneClientState.pendingReport();
            res.addProperty("hasPendingReport", pending != null);
            if (pending != null) {
                res.addProperty("pendingTarget", pending.targetName());
                res.addProperty("pendingReasonMask", pending.reasonMask());
                res.addProperty("pendingCustomReason", pending.customReason());
            }
            res.addProperty("contactsCount", com.arturgpt.skufaddon.client.phone.PhoneClientState.contacts().size());
            res.addProperty("screen", mc.screen != null ? mc.screen.getClass().getSimpleName() : null);
            MinecraftServer server = mc.getSingleplayerServer();
            if (server != null) {
                JsonObject srv = new JsonObject();
                for (ServerPlayer sp : server.getPlayerList().getPlayers()) {
                    srv.addProperty(sp.getGameProfile().getName(),
                            com.arturgpt.skufaddon.phone.PhoneCallManager.getDebugStateSummary(sp.getUUID()));
                }
                res.add("server", srv);
            }
            return res;
        });
    }

    static JsonObject injectPhonePcm(String wavPath, String playerName) throws Exception {
        if (wavPath == null || wavPath.isBlank()) {
            JsonObject err = new JsonObject();
            err.addProperty("ok", false);
            err.addProperty("error", "Missing wav_path");
            return err;
        }
        Path p = Path.of(wavPath);
        if (!Files.isRegularFile(p)) {
            JsonObject err = new JsonObject();
            err.addProperty("ok", false);
            err.addProperty("error", "WAV not found: " + p);
            return err;
        }
        byte[] raw = Files.readAllBytes(p);
        int dataOffset = findWavDataOffset(raw);
        if (dataOffset < 0 || dataOffset >= raw.length) {
            JsonObject err = new JsonObject();
            err.addProperty("ok", false);
            err.addProperty("error", "Invalid WAV");
            return err;
        }
        int sr = (raw[24] & 0xFF) | ((raw[25] & 0xFF) << 8) | ((raw[26] & 0xFF) << 16) | ((raw[27] & 0xFF) << 24);
        byte[] pcm = java.util.Arrays.copyOfRange(raw, dataOffset, raw.length);
        short[] samples48k = com.arturgpt.skufaddon.observer.VoicePcmCodec.toSvc48kPadded(pcm, sr > 0 ? sr : 16_000);

        return onClientThread(() -> {
            Minecraft mc = Minecraft.getInstance();
            MinecraftServer server = mc.getSingleplayerServer();
            if (server == null) {
                JsonObject err = new JsonObject();
                err.addProperty("ok", false);
                err.addProperty("error", "Not LAN/singleplayer host");
                return err;
            }
            ServerPlayer target = (playerName != null && !playerName.isBlank()) ?
                    server.getPlayerList().getPlayerByName(playerName) :
                    (mc.player != null ? server.getPlayerList().getPlayer(mc.player.getUUID()) : null);
            if (target == null) {
                JsonObject err = new JsonObject();
                err.addProperty("ok", false);
                err.addProperty("error", "Target player not found on server");
                return err;
            }
            int frames = 0;
            int consumed = 0;
            int step = com.arturgpt.skufaddon.observer.VoicePcmCodec.SVC_FRAME_SAMPLES;
            for (int off = 0; off + step <= samples48k.length; off += step) {
                short[] frame = java.util.Arrays.copyOfRange(samples48k, off, off + step);
                frames++;
                if (com.arturgpt.skufaddon.phone.PhoneCallManager.onMicFrame(target, frame, false)) {
                    consumed++;
                }
            }
            boolean endConsumed = com.arturgpt.skufaddon.phone.PhoneCallManager.onMicFrame(target, null, true);
            JsonObject res = new JsonObject();
            res.addProperty("ok", true);
            res.addProperty("sampleRateIn", sr);
            res.addProperty("frames", frames);
            res.addProperty("consumed", consumed);
            res.addProperty("endConsumed", endConsumed);
            return res;
        });
    }

    private static int findWavDataOffset(byte[] wav) {
        if (wav.length < 44 || wav[0] != 'R' || wav[1] != 'I' || wav[2] != 'F' || wav[3] != 'F') {
            return -1;
        }
        int pos = 12;
        while (pos + 8 <= wav.length) {
            int size = (wav[pos + 4] & 0xFF) |
                    ((wav[pos + 5] & 0xFF) << 8) |
                    ((wav[pos + 6] & 0xFF) << 16) |
                    ((wav[pos + 7] & 0xFF) << 24);
            if (wav[pos] == 'd' && wav[pos + 1] == 'a' && wav[pos + 2] == 't' && wav[pos + 3] == 'a') {
                return pos + 8;
            }
            if (size < 0) {
                break;
            }
            pos += 8 + size + (size & 1);
        }
        return -1;
    }

    private static String sanitizeLabel(String raw) {
        if (raw == null || raw.isBlank()) {
            return "";
        }
        return raw.replaceAll("[^a-zA-Z0-9_-]", "").substring(0,
                Math.min(raw.replaceAll("[^a-zA-Z0-9_-]", "").length(), 32));
    }

    private static int resolveGlfwKey(String raw) {
        if (raw == null || raw.isBlank()) {
            return GLFW.GLFW_KEY_UNKNOWN;
        }
        String k = raw.trim().toLowerCase(Locale.ROOT);
        try {
            return Integer.parseInt(k);
        } catch (NumberFormatException ignored) {}
        return switch (k) {
            case "esc", "escape" -> GLFW.GLFW_KEY_ESCAPE;
            case "enter", "return" -> GLFW.GLFW_KEY_ENTER;
            case "tab" -> GLFW.GLFW_KEY_TAB;
            case "space" -> GLFW.GLFW_KEY_SPACE;
            case "grave", "tilde", "`", "~" -> GLFW.GLFW_KEY_GRAVE_ACCENT;
            case "f1" -> GLFW.GLFW_KEY_F1;
            case "f2" -> GLFW.GLFW_KEY_F2;
            case "f3" -> GLFW.GLFW_KEY_F3;
            case "f4" -> GLFW.GLFW_KEY_F4;
            case "f5" -> GLFW.GLFW_KEY_F5;
            case "f6" -> GLFW.GLFW_KEY_F6;
            case "f7" -> GLFW.GLFW_KEY_F7;
            case "f8" -> GLFW.GLFW_KEY_F8;
            case "f9" -> GLFW.GLFW_KEY_F9;
            case "f10" -> GLFW.GLFW_KEY_F10;
            case "f11" -> GLFW.GLFW_KEY_F11;
            case "f12" -> GLFW.GLFW_KEY_F12;
            default -> {
                if (k.length() == 1 && k.charAt(0) >= 'a' && k.charAt(0) <= 'z') {
                    yield GLFW.GLFW_KEY_A + (k.charAt(0) - 'a');
                }
                if (k.length() == 1 && k.charAt(0) >= '0' && k.charAt(0) <= '9') {
                    yield GLFW.GLFW_KEY_0 + (k.charAt(0) - '0');
                }
                yield GLFW.GLFW_KEY_UNKNOWN;
            }
        };
    }
}
