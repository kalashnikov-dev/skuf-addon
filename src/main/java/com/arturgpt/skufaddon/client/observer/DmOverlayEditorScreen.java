package com.arturgpt.skufaddon.client.observer;

import net.minecraft.client.Minecraft;
import net.minecraft.client.gui.GuiGraphics;
import net.minecraft.client.gui.components.Button;
import net.minecraft.client.gui.screens.Screen;
import net.minecraft.network.chat.Component;

/**
 * Интерактивный редактор позиции и размера HUD-оверлея лички Бога А поверх игры.
 */
public final class DmOverlayEditorScreen extends Screen {

    private static final int GRIP = 10;

    private Button doneBtn;
    private Button resetBtn;

    private boolean dragging = false;
    private boolean resizingW = false;
    private boolean resizingH = false;
    private int dragStartMouseX;
    private int dragStartMouseY;
    private int dragStartX;
    private int dragStartY;
    private int dragStartW;
    private int dragStartH;

    public DmOverlayEditorScreen() {
        super(Component.translatable("skufaddon.dm.overlay_editor_title"));
    }

    @Override
    public boolean isPauseScreen() {
        return false;
    }

    private int toolbarY = 10;
    private int hintY = 34;

    @Override
    protected void init() {
        DmUiConfig.get().clampOverlay(width, height);
        int centerX = width / 2;
        doneBtn = addRenderableWidget(Button.builder(
                Component.translatable("skufaddon.dm.overlay_done"),
                b -> finishAndReturn())
                .bounds(centerX - 88, 10, 84, 20)
                .build());
        resetBtn = addRenderableWidget(Button.builder(
                Component.translatable("skufaddon.dm.reset_layout"),
                b -> {
                    DmUiConfig cfg = DmUiConfig.get();
                    cfg.resetOverlay();
                    cfg.clampOverlay(width, height);
                    cfg.save();
                    repositionToolbar();
                })
                .bounds(centerX + 4, 10, 84, 20)
                .build());
        repositionToolbar();
    }

    private void repositionToolbar() {
        DmUiConfig cfg = DmUiConfig.get();
        boolean overlayInTopHalf = (cfg.overlayY + cfg.overlayH / 2) < (height / 2);
        toolbarY = overlayInTopHalf ? Math.max(10, height - 30) : 10;
        hintY = overlayInTopHalf ? (toolbarY - 14) : (toolbarY + 24);
        int centerX = width / 2;
        if (doneBtn != null) {
            doneBtn.setPosition(centerX - 88, toolbarY);
        }
        if (resetBtn != null) {
            resetBtn.setPosition(centerX + 4, toolbarY);
        }
    }

    private void finishAndReturn() {
        DmUiConfig cfg = DmUiConfig.get();
        cfg.clampOverlay(width, height);
        cfg.save();
        Minecraft.getInstance().setScreen(new DmChatScreen());
    }

    @Override
    public void onClose() {
        finishAndReturn();
    }

    @Override
    public boolean mouseClicked(double mouseX, double mouseY, int button) {
        if (super.mouseClicked(mouseX, mouseY, button)) {
            return true;
        }
        if (button != 0) {
            return false;
        }
        DmUiConfig cfg = DmUiConfig.get();
        cfg.clampOverlay(width, height);
        int ox = cfg.overlayX;
        int oy = cfg.overlayY;
        int ow = cfg.overlayW;
        int oh = cfg.overlayH;

        boolean inCorner = mouseX >= ox + ow - GRIP && mouseX <= ox + ow + 3 &&
                mouseY >= oy + oh - GRIP && mouseY <= oy + oh + 3;
        boolean onRight = mouseX >= ox + ow - 5 && mouseX <= ox + ow + 3 &&
                mouseY >= oy && mouseY <= oy + oh;
        boolean onBottom = mouseY >= oy + oh - 5 && mouseY <= oy + oh + 3 &&
                mouseX >= ox && mouseX <= ox + ow;

        if (inCorner || onRight || onBottom) {
            resizingW = inCorner || onRight;
            resizingH = inCorner || onBottom;
            dragStartMouseX = (int) mouseX;
            dragStartMouseY = (int) mouseY;
            dragStartW = ow;
            dragStartH = oh;
            return true;
        }

        if (mouseX >= ox && mouseX <= ox + ow && mouseY >= oy && mouseY <= oy + oh) {
            dragging = true;
            dragStartMouseX = (int) mouseX;
            dragStartMouseY = (int) mouseY;
            dragStartX = ox;
            dragStartY = oy;
            return true;
        }
        return false;
    }

    @Override
    public boolean mouseDragged(double mouseX, double mouseY, int button, double dragX, double dragY) {
        if (button == 0 && (dragging || resizingW || resizingH)) {
            DmUiConfig cfg = DmUiConfig.get();
            int dx = (int) mouseX - dragStartMouseX;
            int dy = (int) mouseY - dragStartMouseY;
            if (dragging) {
                cfg.overlayX = dragStartX + dx;
                cfg.overlayY = dragStartY + dy;
            }
            if (resizingW) {
                cfg.overlayW = dragStartW + dx;
            }
            if (resizingH) {
                cfg.overlayH = dragStartH + dy;
            }
            cfg.clampOverlay(width, height);
            return true;
        }
        return super.mouseDragged(mouseX, mouseY, button, dragX, dragY);
    }

    @Override
    public boolean mouseReleased(double mouseX, double mouseY, int button) {
        if (dragging || resizingW || resizingH) {
            dragging = false;
            resizingW = false;
            resizingH = false;
            DmUiConfig cfg = DmUiConfig.get();
            cfg.clampOverlay(width, height);
            cfg.save();
            repositionToolbar();
            return true;
        }
        return super.mouseReleased(mouseX, mouseY, button);
    }

    @Override
    public void render(GuiGraphics g, int mouseX, int mouseY, float partialTick) {
        DmUiConfig cfg = DmUiConfig.get();
        cfg.clampOverlay(width, height);

        DmChatClient.renderMiniOverlay(g, font, cfg, 1.0f, true);

        int ox = cfg.overlayX;
        int oy = cfg.overlayY;
        int ow = cfg.overlayW;
        int oh = cfg.overlayH;
        // Corner resize grip marker
        g.fill(ox + ow - 7, oy + oh - 2, ox + ow - 1, oy + oh - 1, cfg.theme().titleColor());
        g.fill(ox + ow - 2, oy + oh - 7, ox + ow - 1, oy + oh - 1, cfg.theme().titleColor());

        Component hint = Component.translatable("skufaddon.dm.overlay_editor_hint");
        int hw = font.width(hint) + 12;
        g.fill(width / 2 - hw / 2, hintY - 2, width / 2 + hw / 2, hintY + 10, 0xAA101016);
        g.drawCenteredString(font, hint, width / 2, hintY, 0xFFF3F3F7);
        super.render(g, mouseX, mouseY, partialTick);
    }
}
