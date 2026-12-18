package com.arturgpt.skufaddon.client.observer;

import com.arturgpt.skufaddon.observer.DmChatNetwork;

import net.minecraft.client.Minecraft;
import net.minecraft.client.gui.GuiGraphics;
import net.minecraft.client.gui.components.Button;
import net.minecraft.client.gui.components.EditBox;
import net.minecraft.client.gui.screens.Screen;
import net.minecraft.network.chat.Component;
import net.minecraft.network.chat.FormattedText;
import net.minecraft.util.FormattedCharSequence;

import org.lwjgl.glfw.GLFW;

import java.time.Instant;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.List;

/**
 * Отдельное окно личной переписки с Богом А (F7):
 * - старт всегда в свежих сообщениях внизу, удержание якоря при подгрузке истории;
 * - скролл колёсиком и перетаскиванием ползунка/кликом по треку;
 * - перетаскивание за шапку, ручной ресайз за правый-нижний угол/края;
 * - встроенная панель настроек (⚙): 4 темы, режим/прозрачность/строки оверлея, TTS в ЛС, редактор оверлея.
 */
public final class DmChatScreen extends Screen {

    private static final DateTimeFormatter TIME_FMT = DateTimeFormatter.ofPattern("HH:mm")
            .withZone(ZoneId.systemDefault());

    private static final int HEADER_H = 26;
    private static final int FOOTER_H = 28;
    private static final int PAD = 8;
    private static final int POP_W = 204;
    private static final int POP_H = 162;
    private static final int RESIZE_GRIP = 10;

    private int left;
    private int top;
    private int panelW;
    private int panelH;
    private int viewTop;
    private int viewBottom;

    private EditBox inputBox;
    private Button sendBtn;
    private Button lookBtn;
    private Button callBtn;
    private Button micBtn;
    private Button gearBtn;
    private Button loadOlderBtn;

    private boolean settingsOpen = false;
    private Button themeBtn;
    private Button overlayModeBtn;
    private Button overlayLinesBtn;
    private Button overlayOpacityBtn;
    private Button ttsBtn;
    private Button proactiveBtn;
    private Button moveOverlayBtn;
    private Button resetViewBtn;

    private int scrollY = 0;
    private int contentHeight = 0;
    private boolean stickToBottom = true;

    private boolean draggingScrollbar = false;
    private int scrollDragOffset = 0;

    private boolean draggingWindow = false;
    private boolean resizingW = false;
    private boolean resizingH = false;
    private int dragStartMouseX;
    private int dragStartMouseY;
    private int dragStartLeft;
    private int dragStartTop;
    private int dragStartW;
    private int dragStartH;

    public DmChatScreen() {
        super(Component.translatable("skufaddon.dm.title"));
    }

    public static void registerHooks() {
        DmChatClient.registerScreenHooks(
                () -> Minecraft.getInstance().setScreen(new DmChatScreen()),
                () -> {
                    if (Minecraft.getInstance().screen instanceof DmChatScreen s) {
                        s.syncHeaderControls();
                    }
                },
                () -> {
                    if (Minecraft.getInstance().screen instanceof DmChatScreen s) {
                        s.onIncomingMessage();
                    }
                },
                prepend -> {
                    if (Minecraft.getInstance().screen instanceof DmChatScreen s) {
                        s.onHistoryReceived(prepend);
                    }
                },
                () -> Minecraft.getInstance().screen instanceof DmChatScreen);
    }

    @Override
    public boolean isPauseScreen() {
        return false;
    }

    @Override
    protected void init() {
        DmChatClient.clearUnread();
        DmChatNetwork.sendQuickAction(DmChatNetwork.ACTION_DM_OPEN);
        DmUiConfig cfg = DmUiConfig.get();
        cfg.clamp(width, height);
        left = cfg.windowX;
        top = cfg.windowY;
        panelW = cfg.windowW;
        panelH = cfg.windowH;

        lookBtn = addRenderableWidget(Button.builder(Component.translatable("skufaddon.dm.look"), b -> onLookClicked())
                .bounds(0, 0, 42, 18).build());
        callBtn = addRenderableWidget(Button.builder(Component.literal(""), b -> onCallClicked())
                .bounds(0, 0, 48, 18).build());
        micBtn = addRenderableWidget(Button.builder(Component.literal(""), b -> onMicClicked())
                .bounds(0, 0, 68, 18).build());
        gearBtn = addRenderableWidget(Button.builder(Component.literal("⚙"), b -> toggleSettings())
                .bounds(0, 0, 18, 18).build());

        loadOlderBtn = addRenderableWidget(Button.builder(
                Component.translatable("skufaddon.dm.load_older"),
                b -> DmChatNetwork.requestHistory(DmChatClient.oldestId(), 100))
                .bounds(0, 0, 140, 16)
                .build());

        String prevText = inputBox != null ? inputBox.getValue() : DmChatClient.getSavedDraft();
        inputBox = addRenderableWidget(new EditBox(font, 0, 0, 200, 20,
                Component.translatable("skufaddon.dm.input_hint")));
        inputBox.setMaxLength(300);
        inputBox.setValue(prevText);
        setInitialFocus(inputBox);

        sendBtn = addRenderableWidget(Button.builder(Component.translatable("skufaddon.dm.send"), b -> submitCurrent())
                .bounds(0, 0, 50, 20).build());

        // Settings popover widgets (added via addWidget so rendered above z-flushed base screen)
        themeBtn = addWidget(Button.builder(Component.literal(""), b -> cycleTheme())
                .bounds(0, 0, POP_W - 12, 16).build());
        overlayModeBtn = addWidget(Button.builder(Component.literal(""), b -> cycleOverlayMode())
                .bounds(0, 0, POP_W - 12, 16).build());
        overlayLinesBtn = addWidget(Button.builder(Component.literal(""), b -> cycleOverlayLines())
                .bounds(0, 0, POP_W - 12, 16).build());
        overlayOpacityBtn = addWidget(Button.builder(Component.literal(""), b -> cycleOverlayOpacity())
                .bounds(0, 0, POP_W - 12, 16).build());
        ttsBtn = addWidget(Button.builder(Component.literal(""), b -> toggleDmTts())
                .bounds(0, 0, POP_W - 12, 16).build());
        proactiveBtn = addWidget(Button.builder(Component.literal(""), b -> cycleProactiveMode())
                .bounds(0, 0, POP_W - 12, 16).build());
        moveOverlayBtn = addWidget(Button.builder(
                Component.translatable("skufaddon.dm.settings.move_overlay"),
                b -> openOverlayEditor())
                .bounds(0, 0, POP_W - 12, 16).build());
        resetViewBtn = addWidget(Button.builder(
                Component.translatable("skufaddon.dm.reset_layout"),
                b -> resetLayout())
                .bounds(0, 0, POP_W - 12, 16).build());

        layoutWidgets();
        syncHeaderControls();
        if (!DmChatClient.isHistoryLoaded()) {
            DmChatNetwork.requestHistory(0L, 100);
        }
        recomputeScrollBounds();
        if (stickToBottom) {
            scrollToBottom();
        }
    }

    private void layoutWidgets() {
        int btnY = top + 4;
        int gearX = left + panelW - PAD - 18;
        int micX = gearX - 3 - 68;
        int callX = micX - 3 - 48;
        int lookX = callX - 3 - 42;

        gearBtn.setPosition(gearX, btnY);
        micBtn.setPosition(micX, btnY);
        callBtn.setPosition(callX, btnY);
        lookBtn.setPosition(lookX, btnY);

        loadOlderBtn.setPosition(left + panelW / 2 - 70, top + HEADER_H + 3);

        int sendW = 50;
        int inputW = Math.max(80, panelW - PAD * 2 - sendW - 4);
        int inputY = top + panelH - FOOTER_H + 4;
        inputBox.setPosition(left + PAD, inputY);
        inputBox.setWidth(inputW);
        sendBtn.setPosition(left + PAD + inputW + 4, inputY);

        int popX = Math.max(left + 4, left + panelW - POP_W - 6);
        int popY = top + HEADER_H + 4;
        Button[] popBtns = {
                themeBtn, overlayModeBtn, overlayLinesBtn, overlayOpacityBtn, ttsBtn, proactiveBtn, moveOverlayBtn,
                resetViewBtn
        };
        for (int i = 0; i < popBtns.length; i++) {
            popBtns[i].setPosition(popX + 6, popY + 14 + i * 18);
        }

        viewTop = top + HEADER_H + (DmChatClient.hasMore() ? 22 : 4);
        viewBottom = top + panelH - FOOTER_H - 4;
    }

    private void syncHeaderControls() {
        syncHeaderControls(true);
    }

    private void syncHeaderControls(boolean allowAutoScrollBottom) {
        DmUiConfig cfg = DmUiConfig.get();
        if (callBtn != null) {
            callBtn.setMessage(Component.translatable(
                    DmChatClient.isInCall() ? "skufaddon.dm.hangup" : "skufaddon.dm.call"));
        }
        if (micBtn != null) {
            micBtn.setMessage(Component.translatable("skufaddon.dm.mic", DmChatClient.micMode()));
        }
        if (loadOlderBtn != null) {
            boolean showOlder = DmChatClient.hasMore() && !settingsOpen;
            loadOlderBtn.visible = showOlder;
            loadOlderBtn.active = showOlder;
        }
        viewTop = top + HEADER_H + (DmChatClient.hasMore() ? 22 : 4);
        viewBottom = top + panelH - FOOTER_H - 4;

        if (themeBtn != null) {
            themeBtn.setMessage(Component.translatable(
                    "skufaddon.dm.settings.theme", Component.translatable(cfg.theme().langKey())));
            overlayModeBtn.setMessage(Component.translatable(
                    "skufaddon.dm.settings.overlay_mode",
                    Component.translatable("skufaddon.dm.overlay_mode." + cfg.overlayMode)));
            overlayLinesBtn.setMessage(Component.translatable(
                    "skufaddon.dm.settings.overlay_lines", cfg.overlayMaxMessages));
            overlayOpacityBtn.setMessage(Component.translatable(
                    "skufaddon.dm.settings.overlay_opacity", Math.round(cfg.overlayOpacity * 100.0f)));
            ttsBtn.setMessage(Component.translatable(
                    "skufaddon.dm.settings.tts",
                    Component.translatable(cfg.dmTtsEnabled ? "skufaddon.dm.on" : "skufaddon.dm.off")));
            proactiveBtn.setMessage(Component.translatable(
                    "skufaddon.dm.settings.proactive",
                    Component.translatable("skufaddon.dm.proactive." + cfg.proactiveMode)));

            Button[] popBtns = {
                    themeBtn, overlayModeBtn, overlayLinesBtn, overlayOpacityBtn, ttsBtn, proactiveBtn, moveOverlayBtn,
                    resetViewBtn
            };
            for (Button b : popBtns) {
                b.visible = settingsOpen;
                b.active = settingsOpen;
            }
        }
        boolean keepBottom = allowAutoScrollBottom && (stickToBottom || scrollY >= maxScroll() - 12);
        recomputeScrollBounds();
        if (keepBottom) {
            stickToBottom = true;
            scrollToBottom();
        }
    }

    private void onHistoryReceived(boolean prepend) {
        int oldContentH = contentHeight;
        syncHeaderControls(!prepend);
        if (!prepend) {
            stickToBottom = true;
            scrollToBottom();
        } else {
            int added = Math.max(0, contentHeight - oldContentH);
            scrollY = Math.max(0, Math.min(maxScroll(), scrollY + added));
            stickToBottom = scrollY >= maxScroll() - 6;
        }
    }

    private void onIncomingMessage() {
        boolean wasAtBottom = stickToBottom || scrollY >= maxScroll() - 12;
        syncHeaderControls();
        if (wasAtBottom) {
            stickToBottom = true;
            scrollToBottom();
        }
    }

    private void toggleSettings() {
        settingsOpen = !settingsOpen;
        syncHeaderControls();
    }

    private void cycleTheme() {
        DmUiConfig cfg = DmUiConfig.get();
        cfg.themeId = cfg.theme().next().id();
        cfg.save();
        syncHeaderControls();
    }

    private void cycleOverlayMode() {
        DmUiConfig cfg = DmUiConfig.get();
        cfg.cycleOverlayMode();
        cfg.save();
        syncHeaderControls();
    }

    private void cycleOverlayLines() {
        DmUiConfig cfg = DmUiConfig.get();
        cfg.overlayMaxMessages = cfg.overlayMaxMessages >= 8 ? 2 : cfg.overlayMaxMessages + 1;
        cfg.save();
        syncHeaderControls();
    }

    private void cycleOverlayOpacity() {
        DmUiConfig cfg = DmUiConfig.get();
        float[] steps = { 0.35f, 0.55f, 0.78f, 0.90f, 1.0f };
        int nextIdx = 0;
        for (int i = 0; i < steps.length; i++) {
            if (cfg.overlayOpacity < steps[i] - 0.03f) {
                nextIdx = i;
                break;
            }
            if (i == steps.length - 1) {
                nextIdx = 0;
            }
        }
        cfg.overlayOpacity = steps[nextIdx];
        cfg.save();
        syncHeaderControls();
    }

    private void toggleDmTts() {
        DmUiConfig cfg = DmUiConfig.get();
        cfg.dmTtsEnabled = !cfg.dmTtsEnabled;
        cfg.save();
        DmChatNetwork.syncPrefs(cfg.dmTtsEnabled, cfg.proactiveMode);
        syncHeaderControls();
    }

    private void cycleProactiveMode() {
        DmUiConfig cfg = DmUiConfig.get();
        cfg.cycleProactiveMode();
        cfg.save();
        DmChatNetwork.syncPrefs(cfg.dmTtsEnabled, cfg.proactiveMode);
        syncHeaderControls();
    }

    private void openOverlayEditor() {
        DmUiConfig.get().save();
        Minecraft.getInstance().setScreen(new DmOverlayEditorScreen());
    }

    private void resetLayout() {
        DmUiConfig cfg = DmUiConfig.get();
        cfg.resetAll();
        cfg.clamp(width, height);
        cfg.save();
        left = cfg.windowX;
        top = cfg.windowY;
        panelW = cfg.windowW;
        panelH = cfg.windowH;
        layoutWidgets();
        recomputeScrollBounds();
        if (stickToBottom) {
            scrollToBottom();
        }
        syncHeaderControls();
    }

    private void onLookClicked() {
        String caption = inputBox != null ? inputBox.getValue().trim() : "";
        DmChatClient.setSavedDraft("");
        Minecraft mc = Minecraft.getInstance();
        mc.setScreen(null);
        VisionClient.enqueueCleanDmCapture(caption, () -> mc.setScreen(new DmChatScreen()));
    }

    private void onCallClicked() {
        DmChatNetwork.sendQuickAction(DmChatNetwork.ACTION_TOGGLE_CALL);
    }

    private void onMicClicked() {
        DmChatNetwork.sendQuickAction(DmChatNetwork.ACTION_CYCLE_MIC);
    }

    private void submitCurrent() {
        if (inputBox == null) {
            return;
        }
        String text = inputBox.getValue().trim();
        if (text.isEmpty()) {
            return;
        }
        inputBox.setValue("");
        DmChatClient.setSavedDraft("");
        stickToBottom = true;
        DmChatNetwork.sendDm(text);
        syncHeaderControls();
        scrollToBottom();
    }

    @Override
    public boolean keyPressed(int keyCode, int scanCode, int modifiers) {
        if (keyCode == GLFW.GLFW_KEY_ESCAPE && settingsOpen) {
            settingsOpen = false;
            syncHeaderControls();
            return true;
        }
        if (keyCode == GLFW.GLFW_KEY_ENTER || keyCode == GLFW.GLFW_KEY_KP_ENTER) {
            if (inputBox != null && inputBox.isFocused()) {
                submitCurrent();
                return true;
            }
        }
        return super.keyPressed(keyCode, scanCode, modifiers);
    }

    @Override
    public boolean mouseScrolled(double mouseX, double mouseY, double delta) {
        if (mouseX >= left && mouseX <= left + panelW && mouseY >= viewTop && mouseY <= viewBottom) {
            int step = (int) Math.round(-delta * 18.0);
            scrollY = Math.max(0, Math.min(maxScroll(), scrollY + step));
            stickToBottom = scrollY >= maxScroll() - 6;
            return true;
        }
        return super.mouseScrolled(mouseX, mouseY, delta);
    }

    @Override
    public boolean mouseClicked(double mouseX, double mouseY, int button) {
        if (settingsOpen) {
            int popX = Math.max(left + 4, left + panelW - POP_W - 6);
            int popY = top + HEADER_H + 4;
            if (super.mouseClicked(mouseX, mouseY, button)) {
                return true;
            }
            if (button == 0 && (mouseX < popX || mouseX > popX + POP_W || mouseY < popY || mouseY > popY + POP_H)) {
                settingsOpen = false;
                syncHeaderControls();
                return true;
            }
            return true;
        }

        if (super.mouseClicked(mouseX, mouseY, button)) {
            return true;
        }
        if (button != 0) {
            return false;
        }

        // 1. Scrollbar thumb / track hitbox (10px wide on right edge of viewport)
        int maxSc = maxScroll();
        int viewH = Math.max(1, viewBottom - viewTop);
        if (maxSc > 0 && mouseX >= left + panelW - 11 && mouseX <= left + panelW - 1 &&
                mouseY >= viewTop && mouseY <= viewBottom) {
            int thumbH = Math.max(16, (int) ((viewH * (long) viewH) / Math.max(1, contentHeight)));
            int thumbY = viewTop + (int) (((long) scrollY * (viewH - thumbH)) / maxSc);
            draggingScrollbar = true;
            if (mouseY >= thumbY && mouseY <= thumbY + thumbH) {
                scrollDragOffset = (int) mouseY - thumbY;
            } else {
                scrollDragOffset = thumbH / 2;
                updateScrollFromThumbTop((int) mouseY - scrollDragOffset, viewH, thumbH, maxSc);
            }
            return true;
        }

        // 2. Window resize grip (bottom-right corner or right/bottom edge)
        boolean inCorner = mouseX >= left + panelW - RESIZE_GRIP && mouseX <= left + panelW + 3 &&
                mouseY >= top + panelH - RESIZE_GRIP && mouseY <= top + panelH + 3;
        boolean onRight = mouseX >= left + panelW - 4 && mouseX <= left + panelW + 3 &&
                mouseY >= top && mouseY <= top + panelH;
        boolean onBottom = mouseY >= top + panelH - 4 && mouseY <= top + panelH + 3 &&
                mouseX >= left && mouseX <= left + panelW;
        if (inCorner || onRight || onBottom) {
            resizingW = inCorner || onRight;
            resizingH = inCorner || onBottom;
            dragStartMouseX = (int) mouseX;
            dragStartMouseY = (int) mouseY;
            dragStartW = panelW;
            dragStartH = panelH;
            return true;
        }

        // 3. Header drag area (left of action buttons)
        if (mouseX >= left && mouseX <= left + panelW && mouseY >= top && mouseY <= top + HEADER_H) {
            draggingWindow = true;
            dragStartMouseX = (int) mouseX;
            dragStartMouseY = (int) mouseY;
            dragStartLeft = left;
            dragStartTop = top;
            return true;
        }

        return false;
    }

    @Override
    public boolean mouseDragged(double mouseX, double mouseY, int button, double dragX, double dragY) {
        if (button == 0 && draggingScrollbar) {
            int maxSc = maxScroll();
            int viewH = Math.max(1, viewBottom - viewTop);
            int thumbH = Math.max(16, (int) ((viewH * (long) viewH) / Math.max(1, contentHeight)));
            updateScrollFromThumbTop((int) mouseY - scrollDragOffset, viewH, thumbH, maxSc);
            return true;
        }
        if (button == 0 && (draggingWindow || resizingW || resizingH)) {
            DmUiConfig cfg = DmUiConfig.get();
            int dx = (int) mouseX - dragStartMouseX;
            int dy = (int) mouseY - dragStartMouseY;
            if (draggingWindow) {
                cfg.windowX = dragStartLeft + dx;
                cfg.windowY = dragStartTop + dy;
            }
            if (resizingW) {
                cfg.windowW = dragStartW + dx;
            }
            if (resizingH) {
                cfg.windowH = dragStartH + dy;
            }
            cfg.clampWindow(width, height);
            left = cfg.windowX;
            top = cfg.windowY;
            panelW = cfg.windowW;
            panelH = cfg.windowH;
            layoutWidgets();
            recomputeScrollBounds();
            if (stickToBottom) {
                scrollToBottom();
            }
            return true;
        }
        return super.mouseDragged(mouseX, mouseY, button, dragX, dragY);
    }

    @Override
    public boolean mouseReleased(double mouseX, double mouseY, int button) {
        boolean saveGeometry = draggingWindow || resizingW || resizingH;
        draggingScrollbar = false;
        draggingWindow = false;
        resizingW = false;
        resizingH = false;
        if (saveGeometry) {
            DmUiConfig cfg = DmUiConfig.get();
            cfg.windowX = left;
            cfg.windowY = top;
            cfg.windowW = panelW;
            cfg.windowH = panelH;
            cfg.save();
            return true;
        }
        return super.mouseReleased(mouseX, mouseY, button);
    }

    private void updateScrollFromThumbTop(int thumbTop, int viewH, int thumbH, int maxSc) {
        int travel = Math.max(1, viewH - thumbH);
        int rel = Math.max(0, Math.min(travel, thumbTop - viewTop));
        scrollY = (int) Math.round((rel * (double) maxSc) / travel);
        scrollY = Math.max(0, Math.min(maxSc, scrollY));
        stickToBottom = scrollY >= maxSc - 6;
    }

    @Override
    public void onClose() {
        if (inputBox != null) {
            DmChatClient.setSavedDraft(inputBox.getValue());
        }
        DmUiConfig.get().save();
        super.onClose();
    }

    @Override
    public void removed() {
        DmChatNetwork.sendQuickAction(DmChatNetwork.ACTION_DM_CLOSE);
        super.removed();
    }

    public int getScrollY() {
        return scrollY;
    }

    public int getMaxScroll() {
        return maxScroll();
    }

    public int getPanelW() {
        return panelW;
    }

    public int getPanelH() {
        return panelH;
    }

    private record RenderedBubble(
                                  boolean fromBogA,
                                  String metaLine,
                                  List<FormattedCharSequence> lines,
                                  int bubbleW,
                                  int bubbleH) {}

    private List<RenderedBubble> buildBubbles() {
        List<DmChatNetwork.DmEntry> entries = DmChatClient.snapshotEntries();
        int maxTextW = Math.max(110, (int) (panelW * 0.72f) - 14);
        List<RenderedBubble> out = new ArrayList<>(entries.size());
        for (DmChatNetwork.DmEntry entry : entries) {
            String who = entry.fromBogA() ? "Бог А" : (entry.voice() ? "Ты [голос]" : "Ты");
            String timeStr = entry.epochSec() > 0L ?
                    TIME_FMT.format(Instant.ofEpochSecond(entry.epochSec())) : "";
            String meta = timeStr.isEmpty() ? who : (who + " · " + timeStr);
            List<FormattedCharSequence> wrapped = new ArrayList<>();
            for (String para : entry.text().split("\\R")) {
                if (para.isEmpty()) {
                    continue;
                }
                wrapped.addAll(font.split(FormattedText.of(para), maxTextW));
            }
            if (wrapped.isEmpty()) {
                wrapped.addAll(font.split(FormattedText.of(entry.text()), maxTextW));
            }
            int w = font.width(meta);
            for (FormattedCharSequence seq : wrapped) {
                w = Math.max(w, font.width(seq));
            }
            int bubbleW = Math.min(maxTextW + 14, w + 14);
            int bubbleH = 14 + wrapped.size() * (font.lineHeight + 2) + 4;
            out.add(new RenderedBubble(entry.fromBogA(), meta, wrapped, bubbleW, bubbleH));
        }
        return out;
    }

    private void recomputeScrollBounds() {
        int total = 4;
        for (RenderedBubble b : buildBubbles()) {
            total += b.bubbleH() + 5;
        }
        if (DmChatClient.isThinking()) {
            total += 16;
        }
        contentHeight = total;
        scrollY = Math.max(0, Math.min(maxScroll(), scrollY));
    }

    private int maxScroll() {
        int viewH = Math.max(1, viewBottom - viewTop);
        return Math.max(0, contentHeight - viewH);
    }

    private void scrollToBottom() {
        scrollY = maxScroll();
    }

    @Override
    public void render(GuiGraphics g, int mouseX, int mouseY, float partialTick) {
        renderBackground(g);

        DmTheme theme = DmUiConfig.get().theme();

        // Panel card + header + footer
        g.fill(left, top, left + panelW, top + panelH, theme.panelBg());
        g.fill(left, top, left + panelW, top + HEADER_H, theme.headerBg());
        g.fill(left, top + panelH - FOOTER_H, left + panelW, top + panelH, theme.footerBg());
        g.renderOutline(left, top, panelW, panelH, theme.borderColor());

        int maxTitleW = Math.max(40, lookBtn.getX() - (left + PAD + 4));
        String titleStr = font.plainSubstrByWidth(title.getString(), maxTitleW);
        g.drawString(font, titleStr, left + PAD, top + 9, theme.titleColor());

        // Scrollable conversation viewport
        List<RenderedBubble> bubbles = buildBubbles();
        int viewH = Math.max(1, viewBottom - viewTop);
        int cursorY = viewTop + 4 - scrollY;

        g.enableScissor(left + 2, viewTop, left + panelW - 9, viewBottom);
        if (bubbles.isEmpty() && !DmChatClient.isThinking()) {
            g.drawCenteredString(
                    font,
                    Component.translatable("skufaddon.dm.empty"),
                    left + panelW / 2,
                    viewTop + viewH / 2 - 4,
                    theme.mutedText());
        }
        for (RenderedBubble b : bubbles) {
            int bx = b.fromBogA() ? (left + PAD) : (left + panelW - PAD - 4 - b.bubbleW());
            int by = cursorY;
            if (by + b.bubbleH() >= viewTop && by <= viewBottom) {
                int bg = b.fromBogA() ? theme.bogaBubbleBg() : theme.userBubbleBg();
                int border = b.fromBogA() ? theme.bogaAccent() : theme.userAccent();
                g.fill(bx, by, bx + b.bubbleW(), by + b.bubbleH(), bg);
                g.fill(bx, by, bx + 2, by + b.bubbleH(), border);
                int metaColor = b.fromBogA() ? theme.bogaMeta() : theme.userMeta();
                g.drawString(font, b.metaLine(), bx + 6, by + 4, metaColor);
                int lineY = by + 14;
                for (FormattedCharSequence line : b.lines()) {
                    g.drawString(font, line, bx + 6, lineY, theme.bodyText());
                    lineY += font.lineHeight + 2;
                }
            }
            cursorY += b.bubbleH() + 5;
        }
        if (DmChatClient.isThinking() && cursorY + 14 >= viewTop && cursorY <= viewBottom) {
            long nowMs = System.currentTimeMillis();
            int dots = (int) ((nowMs / 350L) % 4L);
            String label = DmChatClient.statusLabel(DmChatClient.effectiveStage(nowMs), dots);
            g.drawString(font, label, left + PAD + 4, cursorY + 2, theme.thinkingText());
        }
        g.disableScissor();

        // Draggable scrollbar track + thumb
        int maxSc = maxScroll();
        if (maxSc > 0) {
            int trackX = left + panelW - 6;
            int thumbH = Math.max(16, (int) ((viewH * (long) viewH) / Math.max(1, contentHeight)));
            int thumbY = viewTop + (int) (((long) scrollY * (viewH - thumbH)) / maxSc);
            boolean hoverTrack = mouseX >= left + panelW - 11 && mouseX <= left + panelW - 1 &&
                    mouseY >= viewTop && mouseY <= viewBottom;
            g.fill(trackX, viewTop, trackX + 3, viewBottom, 0x33FFFFFF);
            int thumbColor = (draggingScrollbar || hoverTrack) ? theme.titleColor() : theme.scrollbarThumb();
            g.fill(trackX - 1, thumbY, trackX + 4, thumbY + thumbH, thumbColor);
        }

        // Bottom-right resize grip marks
        g.fill(left + panelW - 7, top + panelH - 2, left + panelW - 2, top + panelH - 1, theme.borderColor());
        g.fill(left + panelW - 2, top + panelH - 7, left + panelW - 1, top + panelH - 1, theme.borderColor());

        super.render(g, mouseX, mouseY, partialTick);

        if (settingsOpen) {
            int popX = Math.max(left + 4, left + panelW - POP_W - 6);
            int popY = top + HEADER_H + 4;
            g.flush();
            g.pose().pushPose();
            g.pose().translate(0.0F, 0.0F, 250.0F);
            g.fill(popX, popY, popX + POP_W, popY + POP_H, theme.popoverBg());
            g.renderOutline(popX, popY, POP_W, POP_H, theme.borderColor());
            g.drawString(font, Component.translatable("skufaddon.dm.settings.title"), popX + 7, popY + 4,
                    theme.titleColor());
            Button[] popBtns = {
                    themeBtn, overlayModeBtn, overlayLinesBtn, overlayOpacityBtn, ttsBtn, proactiveBtn, moveOverlayBtn,
                    resetViewBtn
            };
            for (Button btn : popBtns) {
                btn.render(g, mouseX, mouseY, partialTick);
            }
            g.flush();
            g.pose().popPose();
        }
    }
}
