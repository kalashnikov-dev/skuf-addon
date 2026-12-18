package com.arturgpt.skufaddon.client.observer;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.observer.DmChatNetwork;

import net.minecraft.ChatFormatting;
import net.minecraft.client.KeyMapping;
import net.minecraft.client.Minecraft;
import net.minecraft.client.gui.Font;
import net.minecraft.client.gui.GuiGraphics;
import net.minecraft.client.resources.sounds.SimpleSoundInstance;
import net.minecraft.network.chat.Component;
import net.minecraft.network.chat.FormattedText;
import net.minecraft.sounds.SoundEvents;
import net.minecraft.util.FormattedCharSequence;
import net.minecraftforge.api.distmarker.Dist;
import net.minecraftforge.client.event.ClientPlayerNetworkEvent;
import net.minecraftforge.client.event.RegisterKeyMappingsEvent;
import net.minecraftforge.client.event.RenderGuiEvent;
import net.minecraftforge.event.TickEvent;
import net.minecraftforge.eventbus.api.SubscribeEvent;
import net.minecraftforge.fml.common.Mod;

import com.mojang.blaze3d.platform.InputConstants;
import org.lwjgl.glfw.GLFW;

import java.util.ArrayList;
import java.util.List;
import java.util.function.BooleanSupplier;
import java.util.function.Consumer;

/**
 * Клиентский контроллер окна личного чата с Богом А (F7) и мини-оверлея в HUD:
 * - Хранит историю ЛС, черновик, статус «думает…» и счётчик непрочитанных;
 * - При включённом оверлее показывает компактную ленту ЛС в углу экрана без спама в ванильный чат;
 * - При режиме оверлея off — дублирует в ванильный чат [ЛС ← Бог А] и бейдж у края экрана.
 */
@Mod.EventBusSubscriber(modid = SkufAddon.MOD_ID, value = Dist.CLIENT)
public final class DmChatClient {

    public static final KeyMapping OPEN_KEY = new KeyMapping(
            "key.skufaddon.dm_chat",
            InputConstants.Type.KEYSYM,
            GLFW.GLFW_KEY_F7,
            "itemGroup.skufaddon");

    private static final List<DmChatNetwork.DmEntry> ENTRIES = new ArrayList<>();
    private static boolean hasMore = false;
    private static long oldestId = 0L;
    private static boolean historyLoaded = false;
    private static byte statusStage = DmChatNetwork.STAGE_IDLE;
    private static long readingUntilMs = 0L;
    private static String micMode = "wake";
    private static boolean inCall = false;
    private static int unreadCount = 0;
    private static long lastIncomingMs = 0L;
    private static boolean pendingProactiveReveal = false;
    private static DmChatNetwork.DmEntry pendingProactiveMirrorEntry = null;
    private static String savedDraft = "";

    private static volatile Runnable openScreenHook = () -> {};
    private static volatile Runnable refreshScreenHook = () -> {};
    private static volatile Runnable newMessageHook = () -> {};
    private static volatile Consumer<Boolean> historyLoadedHook = prepend -> {};
    private static volatile BooleanSupplier isScreenOpenHook = () -> false;

    private DmChatClient() {}

    @Mod.EventBusSubscriber(modid = SkufAddon.MOD_ID, value = Dist.CLIENT, bus = Mod.EventBusSubscriber.Bus.MOD)
    public static final class Keys {

        @SubscribeEvent
        public static void register(RegisterKeyMappingsEvent event) {
            event.register(OPEN_KEY);
        }
    }

    static void registerScreenHooks(
                                    Runnable openHook,
                                    Runnable refreshHook,
                                    Runnable onNewMsgHook,
                                    Consumer<Boolean> onHistoryHook,
                                    BooleanSupplier openCheck) {
        openScreenHook = openHook != null ? openHook : () -> {};
        refreshScreenHook = refreshHook != null ? refreshHook : () -> {};
        newMessageHook = onNewMsgHook != null ? onNewMsgHook : () -> {};
        historyLoadedHook = onHistoryHook != null ? onHistoryHook : prepend -> {};
        isScreenOpenHook = openCheck != null ? openCheck : () -> false;
    }

    public static void onHistoryPage(
                                     List<DmChatNetwork.DmEntry> incoming,
                                     boolean prepend,
                                     boolean more,
                                     long oldest,
                                     String mic,
                                     boolean activeCall) {
        synchronized (ENTRIES) {
            if (prepend) {
                List<DmChatNetwork.DmEntry> combined = new ArrayList<>(incoming.size() + ENTRIES.size());
                combined.addAll(incoming);
                combined.addAll(ENTRIES);
                ENTRIES.clear();
                ENTRIES.addAll(combined);
            } else {
                ENTRIES.clear();
                ENTRIES.addAll(incoming);
            }
            hasMore = more;
            oldestId = oldest;
            historyLoaded = true;
            if (mic != null && !mic.isBlank()) {
                micMode = mic;
            }
            inCall = activeCall;
        }
        historyLoadedHook.accept(prepend);
    }

    public static void onPushMessage(DmChatNetwork.DmEntry entry, boolean mirrorToChatIfClosed) {
        onPushMessage(entry, mirrorToChatIfClosed, false);
    }

    public static void onPushMessage(
                                     DmChatNetwork.DmEntry entry,
                                     boolean mirrorToChatIfClosed,
                                     boolean proactive) {
        if (entry == null || entry.text() == null || entry.text().isBlank()) {
            return;
        }
        synchronized (ENTRIES) {
            ENTRIES.add(entry);
            if (entry.fromBogA()) {
                statusStage = DmChatNetwork.STAGE_IDLE;
                readingUntilMs = 0L;
            }
        }
        Minecraft mc = Minecraft.getInstance();
        boolean modalBlocked = proactive && entry.fromBogA() && mc.screen != null && !isScreenOpenHook.getAsBoolean();
        if (entry.fromBogA()) {
            if (modalBlocked) {
                pendingProactiveReveal = true;
                pendingProactiveMirrorEntry = mirrorToChatIfClosed ? entry : null;
            } else {
                lastIncomingMs = System.currentTimeMillis();
                if (!DmUiConfig.get().dmTtsEnabled) {
                    playSoftChime();
                }
            }
        }
        if (isScreenOpenHook.getAsBoolean()) {
            unreadCount = 0;
            pendingProactiveReveal = false;
            pendingProactiveMirrorEntry = null;
            newMessageHook.run();
            return;
        }
        if (entry.fromBogA()) {
            unreadCount++;
        }
        if (!modalBlocked && mirrorToChatIfClosed && DmUiConfig.OVERLAY_OFF.equals(DmUiConfig.get().overlayMode)) {
            mirrorEntryToVanillaChat(entry);
        }
    }

    private static void playSoftChime() {
        Minecraft mc = Minecraft.getInstance();
        if (mc.player == null) {
            return;
        }
        mc.getSoundManager().play(SimpleSoundInstance.forUI(SoundEvents.NOTE_BLOCK_CHIME.value(), 1.45f, 0.30f));
    }

    private static void mirrorEntryToVanillaChat(DmChatNetwork.DmEntry entry) {
        Minecraft mc = Minecraft.getInstance();
        if (mc.player == null) {
            return;
        }
        String raw = entry.text().trim();
        if (raw.isEmpty()) {
            return;
        }
        if (!entry.fromBogA()) {
            String tag = entry.voice() ? "[Голос ЛС → Бог А] " : "[ЛС → Бог А] ";
            ChatFormatting textStyle = entry.voice() ? ChatFormatting.GRAY : ChatFormatting.WHITE;
            mc.player.displayClientMessage(
                    Component.literal(tag).withStyle(ChatFormatting.LIGHT_PURPLE)
                            .append(Component.literal(raw).withStyle(textStyle)),
                    false);
            return;
        }
        for (String line : raw.split("\\R")) {
            String clean = line.trim();
            if (!clean.isEmpty()) {
                mc.player.displayClientMessage(
                        Component.literal("[ЛС ← Бог А] ").withStyle(ChatFormatting.LIGHT_PURPLE)
                                .append(Component.literal(clean).withStyle(ChatFormatting.WHITE)),
                        false);
            }
        }
    }

    public static void onStatusUpdate(byte stage, int readingDurationMs, String mic, boolean activeCall) {
        onStatusUpdate(stage, readingDurationMs, mic, activeCall, System.currentTimeMillis());
    }

    public static void onStatusUpdate(
                                      byte stage,
                                      int readingDurationMs,
                                      String mic,
                                      boolean activeCall,
                                      long nowMs) {
        statusStage = stage;
        readingUntilMs = stage == DmChatNetwork.STAGE_READING ?
                nowMs + Math.max(0, readingDurationMs) : 0L;
        if (mic != null && !mic.isBlank()) {
            micMode = mic;
        }
        inCall = activeCall;
        refreshScreenHook.run();
    }

    public static byte effectiveStage(long nowMs) {
        byte next = DmChatNetwork.resolveStage(statusStage, readingUntilMs, nowMs);
        if (next != statusStage) {
            statusStage = next;
            readingUntilMs = 0L;
        }
        return statusStage;
    }

    public static String statusLabel(byte stage, int dots) {
        return DmChatNetwork.statusLabel(stage, dots);
    }

    @SubscribeEvent
    public static void onClientTick(TickEvent.ClientTickEvent event) {
        if (event.phase != TickEvent.Phase.END) {
            return;
        }
        Minecraft mc = Minecraft.getInstance();
        if (pendingProactiveReveal && mc.screen == null && mc.player != null) {
            pendingProactiveReveal = false;
            DmChatNetwork.DmEntry delayed = pendingProactiveMirrorEntry;
            pendingProactiveMirrorEntry = null;
            lastIncomingMs = System.currentTimeMillis();
            if (!DmUiConfig.get().dmTtsEnabled) {
                playSoftChime();
            }
            if (delayed != null && DmUiConfig.OVERLAY_OFF.equals(DmUiConfig.get().overlayMode)) {
                mirrorEntryToVanillaChat(delayed);
            }
        }
        while (OPEN_KEY.consumeClick()) {
            if (mc.screen == null && mc.player != null) {
                openScreenHook.run();
            }
        }
    }

    @SubscribeEvent
    public static void onRenderGui(RenderGuiEvent.Post event) {
        Minecraft mc = Minecraft.getInstance();
        if (mc.player == null || mc.options.hideGui || isScreenOpenHook.getAsBoolean() ||
                mc.screen instanceof DmOverlayEditorScreen) {
            return;
        }
        DmUiConfig cfg = DmUiConfig.get();
        int winW = event.getWindow().getGuiScaledWidth();
        int winH = event.getWindow().getGuiScaledHeight();
        cfg.clampOverlay(winW, winH);

        float overlayAlpha = computeOverlayFadeAlpha(cfg);
        if (overlayAlpha > 0.02f && !DmUiConfig.OVERLAY_OFF.equals(cfg.overlayMode)) {
            renderMiniOverlay(event.getGuiGraphics(), mc.font, cfg, overlayAlpha, false);
            return;
        }

        if (unreadCount <= 0) {
            return;
        }
        DmTheme theme = cfg.theme();
        String label = "[" + OPEN_KEY.getTranslatedKeyMessage().getString() + "] Бог А (+" + unreadCount + ")";
        int w = mc.font.width(label) + 12;
        int x = 8;
        int y = winH - 56;
        event.getGuiGraphics().fill(x, y, x + w, y + 14, theme.headerBg());
        event.getGuiGraphics().fill(x, y, x + w, y + 1, theme.bogaAccent());
        event.getGuiGraphics().drawString(mc.font, label, x + 6, y + 3, theme.titleColor());
    }

    private static float computeOverlayFadeAlpha(DmUiConfig cfg) {
        if (DmUiConfig.OVERLAY_ALWAYS.equals(cfg.overlayMode)) {
            return 1.0f;
        }
        if (!DmUiConfig.OVERLAY_AUTO.equals(cfg.overlayMode)) {
            return 0.0f;
        }
        if (isThinking()) {
            return 1.0f;
        }
        if (lastIncomingMs <= 0L) {
            return 0.0f;
        }
        long elapsedMs = System.currentTimeMillis() - lastIncomingMs;
        long totalMs = cfg.overlayFadeSeconds * 1000L;
        if (elapsedMs >= totalMs) {
            return 0.0f;
        }
        long fadeStartMs = Math.max(0L, totalMs - 2000L);
        if (elapsedMs <= fadeStartMs) {
            return 1.0f;
        }
        return Math.max(0.0f, 1.0f - (elapsedMs - fadeStartMs) / 2000.0f);
    }

    /** Общий рендер мини-оверлея для живого HUD и интерактивного редактора позиции. */
    static void renderMiniOverlay(
                                  GuiGraphics g,
                                  Font font,
                                  DmUiConfig cfg,
                                  float fadeAlpha,
                                  boolean editorPreview) {
        DmTheme theme = cfg.theme();
        float bgAlpha = Math.max(0.15f, Math.min(1.0f, cfg.overlayOpacity * fadeAlpha));
        float textAlpha = Math.max(0.25f, fadeAlpha);

        int ox = cfg.overlayX;
        int oy = cfg.overlayY;
        int ow = cfg.overlayW;
        int oh = cfg.overlayH;
        int headerH = 14;

        g.fill(ox, oy, ox + ow, oy + oh, DmTheme.scaleAlpha(theme.panelBg(), bgAlpha));
        g.fill(ox, oy, ox + ow, oy + headerH, DmTheme.scaleAlpha(theme.headerBg(), bgAlpha));
        g.renderOutline(
                ox,
                oy,
                ow,
                oh,
                DmTheme.scaleAlpha(editorPreview ? theme.titleColor() : theme.borderColor(),
                        Math.min(1.0f, bgAlpha + 0.2f)));

        String keyLabel = OPEN_KEY.getTranslatedKeyMessage().getString();
        String title = "Бог А [" + keyLabel + "]" + (unreadCount > 0 ? " (+" + unreadCount + ")" : "");
        g.drawString(font, title, ox + 5, oy + 3, DmTheme.scaleAlpha(theme.titleColor(), textAlpha));

        List<DmChatNetwork.DmEntry> snapshot = snapshotEntries();
        List<DmChatNetwork.DmEntry> recent;
        if (snapshot.isEmpty() && editorPreview) {
            recent = List.of(
                    new DmChatNetwork.DmEntry(0L, false, false, 0L, "где мой скуфит?"),
                    new DmChatNetwork.DmEntry(0L, true, false, 0L, "под ногами глянь, додик"));
        } else {
            int maxKeep = Math.max(2, cfg.overlayMaxMessages);
            int start = Math.max(0, snapshot.size() - maxKeep);
            recent = snapshot.subList(start, snapshot.size());
        }

        int viewTop = oy + headerH + 2;
        int viewBottom = oy + oh - 3;
        int textW = Math.max(60, ow - 12);

        List<OverlayBlock> blocks = new ArrayList<>(recent.size());
        int totalH = 0;
        for (DmChatNetwork.DmEntry entry : recent) {
            String prefix = entry.fromBogA() ? "Бог А: " : (entry.voice() ? "Ты [г]: " : "Ты: ");
            List<FormattedCharSequence> lines = new ArrayList<>();
            for (String para : (prefix + entry.text().trim()).split("\\R")) {
                if (!para.isEmpty()) {
                    lines.addAll(font.split(FormattedText.of(para), textW));
                }
            }
            if (lines.isEmpty()) {
                continue;
            }
            int bh = lines.size() * (font.lineHeight + 1) + 4;
            blocks.add(new OverlayBlock(entry.fromBogA(), lines, bh));
            totalH += bh + 2;
        }
        boolean showStatus = isThinking() && !editorPreview;
        if (showStatus) {
            totalH += font.lineHeight + 3;
        }

        int y = DmUiConfig.computeOverlayStartY(viewTop, viewBottom, totalH);
        g.enableScissor(ox + 2, viewTop, ox + ow - 2, viewBottom);
        if (blocks.isEmpty() && !showStatus) {
            g.drawString(font, "ЛС пока пусто", ox + 5, viewTop + 3, DmTheme.scaleAlpha(theme.mutedText(), textAlpha));
        } else {
            for (OverlayBlock b : blocks) {
                if (y + b.h() >= viewTop && y <= viewBottom) {
                    int bubbleBg = DmTheme.scaleAlpha(b.fromBogA() ? theme.bogaBubbleBg() : theme.userBubbleBg(),
                            bgAlpha);
                    int accent = DmTheme.scaleAlpha(b.fromBogA() ? theme.bogaAccent() : theme.userAccent(), textAlpha);
                    g.fill(ox + 4, y, ox + ow - 4, y + b.h(), bubbleBg);
                    g.fill(ox + 4, y, ox + 6, y + b.h(), accent);
                    int ly = y + 2;
                    for (FormattedCharSequence line : b.lines()) {
                        g.drawString(font, line, ox + 8, ly, DmTheme.scaleAlpha(theme.bodyText(), textAlpha));
                        ly += font.lineHeight + 1;
                    }
                }
                y += b.h() + 2;
            }
            if (showStatus && y <= viewBottom) {
                long nowMs = System.currentTimeMillis();
                int dots = (int) ((nowMs / 350L) % 4L);
                String statusTxt = statusLabel(effectiveStage(nowMs), dots);
                g.drawString(font, statusTxt, ox + 6, y, DmTheme.scaleAlpha(theme.thinkingText(), textAlpha));
            }
        }
        g.disableScissor();
    }

    private record OverlayBlock(boolean fromBogA, List<FormattedCharSequence> lines, int h) {}

    @SubscribeEvent
    public static void onLogin(ClientPlayerNetworkEvent.LoggingIn event) {
        DmUiConfig cfg = DmUiConfig.get();
        cfg.normalize();
        DmChatNetwork.syncPrefs(cfg.dmTtsEnabled, cfg.proactiveMode);
    }

    @SubscribeEvent
    public static void onLogout(ClientPlayerNetworkEvent.LoggingOut event) {
        synchronized (ENTRIES) {
            ENTRIES.clear();
            hasMore = false;
            oldestId = 0L;
            historyLoaded = false;
            statusStage = DmChatNetwork.STAGE_IDLE;
            readingUntilMs = 0L;
            micMode = "wake";
            inCall = false;
            unreadCount = 0;
            lastIncomingMs = 0L;
            pendingProactiveReveal = false;
            pendingProactiveMirrorEntry = null;
            savedDraft = "";
        }
    }

    public static void openScreen() {
        openScreenHook.run();
    }

    public static List<DmChatNetwork.DmEntry> snapshotEntries() {
        synchronized (ENTRIES) {
            return List.copyOf(ENTRIES);
        }
    }

    public static boolean hasMore() {
        return hasMore;
    }

    public static long oldestId() {
        return oldestId;
    }

    public static boolean isHistoryLoaded() {
        return historyLoaded;
    }

    public static boolean isThinking() {
        return effectiveStage(System.currentTimeMillis()) != DmChatNetwork.STAGE_IDLE;
    }

    public static String micMode() {
        return micMode;
    }

    public static boolean isInCall() {
        return inCall;
    }

    public static int getUnreadCount() {
        return unreadCount;
    }

    public static void clearUnread() {
        unreadCount = 0;
    }

    public static String getSavedDraft() {
        return savedDraft;
    }

    public static void setSavedDraft(String draft) {
        savedDraft = draft != null ? draft : "";
    }

    public static int getEntryCount() {
        synchronized (ENTRIES) {
            return ENTRIES.size();
        }
    }

    public static String getLastText() {
        synchronized (ENTRIES) {
            return ENTRIES.isEmpty() ? "" : ENTRIES.get(ENTRIES.size() - 1).text();
        }
    }
}
