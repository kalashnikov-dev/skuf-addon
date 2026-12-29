package com.arturgpt.skufaddon.client.phone;

import com.arturgpt.skufaddon.client.observer.DmChatClient;
import com.arturgpt.skufaddon.client.observer.VisionClient;
import com.arturgpt.skufaddon.client.reports.ReportClient;
import com.arturgpt.skufaddon.phone.PhoneCallManager;
import com.arturgpt.skufaddon.phone.PhoneNetwork;

import net.minecraft.client.gui.GuiGraphics;
import net.minecraft.client.gui.components.AbstractWidget;
import net.minecraft.client.gui.components.Button;
import net.minecraft.client.gui.components.events.GuiEventListener;
import net.minecraft.client.gui.screens.Screen;
import net.minecraft.network.chat.Component;

import java.util.List;
import java.util.Locale;

/**
 * Compact Midnight iPhone 13 screen (no game pause), scaled dynamically to fit 854x480+ cleanly:
 * HOME (5 tiles: Бог А, Контакты, Рапорт, ЛС F7, Камера F9), CONTACTS, and ACTIVE CALL view.
 */
public final class PhoneScreen extends Screen {

    private enum View {
        HOME,
        CONTACTS,
        REPORT
    }

    private static final int PHONE_W = 152;
    private static final int PHONE_H = 216;

    private View view = View.HOME;
    private int left;
    private int top;
    private int phoneH;
    private int scroll;
    private boolean screenRecording;
    private boolean dragging = false;
    private int dragStartMouseX;
    private int dragStartMouseY;
    private int dragStartLeft;
    private int dragStartTop;

    public PhoneScreen() {
        super(Component.translatable("item.skufaddon.iphone_13"));
    }

    @Override
    protected void init() {
        phoneH = Math.min(PHONE_H, Math.max(180, height - 16));
        PhoneUiConfig cfg = PhoneUiConfig.get();
        cfg.clamp(width, height, PHONE_W, phoneH);
        left = cfg.windowX;
        top = cfg.windowY;
        byte state = PhoneClientState.selfState();
        if (state == PhoneCallManager.STATE_IN_CALL || state == PhoneCallManager.STATE_RINGING) {
            buildCallControls(state);
            return;
        }
        switch (view) {
            case HOME -> buildHome();
            case CONTACTS -> buildContacts();
            case REPORT -> buildReport();
        }
    }

    private void buildHome() {
        int x = left + 12;
        int w = PHONE_W - 24;
        int y = top + 46;

        addBtn(x, y, w, 20, Component.literal("Бог А (1-на-1)"), () -> {
            PhoneNetwork.sendCallAction(PhoneNetwork.ACTION_CALL_BOGA, null);
            onClose();
        });
        y += 24;
        addBtn(x, y, w, 20, Component.literal("Бог А (Громкая)"), () -> {
            PhoneNetwork.sendCallAction(PhoneNetwork.ACTION_CALL_BOGA_ALL, null);
            onClose();
        });
        y += 24;
        addBtn(x, y, w, 20, Component.literal("Контакты"), () -> {
            PhoneNetwork.requestContacts();
            view = View.CONTACTS;
            scroll = 0;
            rebuildWidgets();
        });
        y += 24;
        addBtn(x, y, w, 20, Component.literal("Рапорт"), () -> {
            view = View.REPORT;
            rebuildWidgets();
        });
        y += 24;
        int unread = DmChatClient.getUnreadCount();
        String dmLabel = unread > 0 ? "ЛС (F7) · " + unread : "ЛС (F7)";
        addBtn(x, y, w, 20, Component.literal(dmLabel), DmChatClient::openScreen);
        y += 24;
        addBtn(x, y, w, 20, Component.literal("Камера (F9)"), () -> {
            onClose();
            VisionClient.enqueueCleanDmCapture("глянь", null);
        });
    }

    private void buildContacts() {
        List<PhoneNetwork.ContactEntry> list = PhoneClientState.contacts();
        int x = left + 10;
        int w = PHONE_W - 20;
        int y = top + 42;
        int maxRows = 5;
        int start = Math.max(0, Math.min(scroll, Math.max(0, list.size() - maxRows)));
        for (int i = start; i < Math.min(list.size(), start + maxRows); i++) {
            PhoneNetwork.ContactEntry c = list.get(i);
            String badge = !c.hasPhone() ? " нет тел." : !c.hasSvc() ? " нет SVC" : c.busy() ? " занят" : "";
            Button b = addBtn(x, y, w, 20, Component.literal(c.name() + badge), () -> {
                PhoneNetwork.sendCallAction(PhoneNetwork.ACTION_DIAL, c.id());
                rebuildWidgets();
            });
            b.active = c.hasPhone() && !c.busy();
            y += 23;
        }
        if (list.size() > maxRows) {
            addBtn(left + 12, top + phoneH - 52, 28, 18, Component.literal("▲"), () -> {
                scroll = Math.max(0, scroll - 1);
                rebuildWidgets();
            });
            addBtn(left + PHONE_W - 40, top + phoneH - 52, 28, 18, Component.literal("▼"), () -> {
                scroll = Math.min(Math.max(0, list.size() - maxRows), scroll + 1);
                rebuildWidgets();
            });
        }
        addBtn(left + 12, top + phoneH - 32, PHONE_W - 24, 20, Component.literal("← Назад"), () -> {
            view = View.HOME;
            rebuildWidgets();
        });
    }

    private void buildReport() {
        int x = left + 12;
        int w = PHONE_W - 24;
        addBtn(x, top + 74, w, 24, Component.literal(screenRecording ? "■ Стоп и отправить" : "● Запись голоса"),
                () -> {
                    screenRecording = !screenRecording;
                    PhoneNetwork.sendReportRecordToggle(screenRecording);
                    if (!screenRecording) {
                        onClose();
                    } else {
                        rebuildWidgets();
                    }
                });
        addBtn(x, top + 106, w, 22, Component.literal("Бланк F8"), () -> {
            if (screenRecording) {
                screenRecording = false;
                PhoneNetwork.sendReportRecordToggle(false);
            }
            ReportClient.openPrefilled(null, 0, "");
        });
        addBtn(x, top + phoneH - 32, w, 20, Component.literal("← Назад"), () -> {
            if (screenRecording) {
                screenRecording = false;
                PhoneNetwork.sendReportRecordToggle(false);
            }
            view = View.HOME;
            rebuildWidgets();
        });
    }

    private void buildCallControls(byte state) {
        int x = left + 14;
        int w = PHONE_W - 28;
        if (state == PhoneCallManager.STATE_RINGING && PhoneClientState.isIncoming()) {
            addBtn(x, top + phoneH - 64, w, 22, Component.literal("Ответить"), () -> {
                PhoneNetwork.sendCallAction(PhoneNetwork.ACTION_ANSWER, null);
                rebuildWidgets();
            });
        } else if (state == PhoneCallManager.STATE_IN_CALL && !PhoneClientState.isBogACall()) {
            String spk = PhoneClientState.isSpeakerphone() ? "Громкая: ВКЛ" : "Громкая: ВЫКЛ";
            addBtn(x, top + phoneH - 64, w, 22, Component.literal(spk), () -> {
                PhoneNetwork.sendCallAction(PhoneNetwork.ACTION_TOGGLE_SPEAKER, null);
                rebuildWidgets();
            });
        }
        addBtn(x, top + phoneH - 36, w, 22, Component.literal("Сбросить"), () -> {
            PhoneNetwork.sendCallAction(PhoneNetwork.ACTION_HANGUP, null);
            onClose();
        });
    }

    private Button addBtn(int x, int y, int w, int h, Component label, Runnable action) {
        return addRenderableWidget(Button.builder(label, btn -> action.run()).bounds(x, y, w, h).build());
    }

    private void shiftWidgets(int dx, int dy) {
        if (dx == 0 && dy == 0) {
            return;
        }
        for (GuiEventListener child : children()) {
            if (child instanceof AbstractWidget w) {
                w.setPosition(w.getX() + dx, w.getY() + dy);
            }
        }
    }

    @Override
    public boolean mouseClicked(double mouseX, double mouseY, int button) {
        if (super.mouseClicked(mouseX, mouseY, button)) {
            return true;
        }
        boolean insidePhone = mouseX >= left - 2 && mouseX <= left + PHONE_W + 2 &&
                mouseY >= top - 2 && mouseY <= top + phoneH + 2;
        if (!insidePhone) {
            return false;
        }
        if (button == 0) {
            dragging = true;
            dragStartMouseX = (int) mouseX;
            dragStartMouseY = (int) mouseY;
            dragStartLeft = left;
            dragStartTop = top;
            return true;
        }
        if (button == 1) {
            PhoneUiConfig cfg = PhoneUiConfig.get();
            cfg.reset();
            cfg.clamp(width, height, PHONE_W, phoneH);
            int dx = cfg.windowX - left;
            int dy = cfg.windowY - top;
            left = cfg.windowX;
            top = cfg.windowY;
            shiftWidgets(dx, dy);
            cfg.save();
            return true;
        }
        return false;
    }

    @Override
    public boolean mouseDragged(double mouseX, double mouseY, int button, double dragX, double dragY) {
        if (button == 0 && dragging) {
            PhoneUiConfig cfg = PhoneUiConfig.get();
            cfg.windowX = dragStartLeft + ((int) mouseX - dragStartMouseX);
            cfg.windowY = dragStartTop + ((int) mouseY - dragStartMouseY);
            cfg.clamp(width, height, PHONE_W, phoneH);
            int dx = cfg.windowX - left;
            int dy = cfg.windowY - top;
            left = cfg.windowX;
            top = cfg.windowY;
            shiftWidgets(dx, dy);
            return true;
        }
        return super.mouseDragged(mouseX, mouseY, button, dragX, dragY);
    }

    @Override
    public boolean mouseReleased(double mouseX, double mouseY, int button) {
        if (dragging) {
            dragging = false;
            PhoneUiConfig cfg = PhoneUiConfig.get();
            cfg.windowX = left;
            cfg.windowY = top;
            cfg.clamp(width, height, PHONE_W, phoneH);
            cfg.save();
            return true;
        }
        return super.mouseReleased(mouseX, mouseY, button);
    }

    private static void fillRoundedRect(GuiGraphics gui, int x0, int y0, int x1, int y1, int radius, int color) {
        int h = y1 - y0;
        int w = x1 - x0;
        int r = Math.max(0, Math.min(radius, Math.min(w, h) / 2));
        for (int row = 0; row < h; row++) {
            int inset = 0;
            if (row < r) {
                int dy = r - row;
                inset = r - (int) Math.round(Math.sqrt(r * r - dy * dy));
            } else if (row >= h - r) {
                int dy = row - (h - r - 1);
                inset = r - (int) Math.round(Math.sqrt(r * r - dy * dy));
            }
            gui.fill(x0 + inset, y0 + row, x1 - inset, y0 + row + 1, color);
        }
    }

    private static void fillTopNotch(GuiGraphics gui, int nx, int ny0, int nw, int nh, int r, int color) {
        int cr = Math.max(0, Math.min(r, Math.min(nw / 2, nh)));
        for (int row = 0; row < nh; row++) {
            int inset = 0;
            if (row >= nh - cr) {
                int dy = row - (nh - cr - 1);
                inset = cr - (int) Math.round(Math.sqrt(cr * cr - dy * dy));
            }
            gui.fill(nx + inset, ny0 + row, nx + nw - inset, ny0 + row + 1, color);
        }
        // Subtle 1px concave shoulder fillets where notch merges into top bezel
        gui.fill(nx - 1, ny0, nx, ny0 + 1, color);
        gui.fill(nx + nw, ny0, nx + nw + 1, ny0 + 1, color);
    }

    @Override
    public void render(GuiGraphics gui, int mouseX, int mouseY, float partialTick) {
        int frameColor = dragging ? 0xFF5D769A : 0xFF3A495E;
        fillRoundedRect(gui, left - 2, top - 2, left + PHONE_W + 2, top + phoneH + 2, 14, frameColor);
        fillRoundedRect(gui, left, top, left + PHONE_W, top + phoneH, 12, 0xF5111722);
        // Subtle Midnight neon gradient tint clipped to rounded inner screen
        int sx0 = left + 3;
        int sy0 = top + 3;
        int sx1 = left + PHONE_W - 3;
        int sy1 = top + phoneH - 3;
        int sh = sy1 - sy0;
        int sr = 10;
        int third = sh / 3;
        for (int row = 0; row < sh; row++) {
            int inset = 0;
            if (row < sr) {
                int dy = sr - row;
                inset = sr - (int) Math.round(Math.sqrt(sr * sr - dy * dy));
            } else if (row >= sh - sr) {
                int dy = row - (sh - sr - 1);
                inset = sr - (int) Math.round(Math.sqrt(sr * sr - dy * dy));
            }
            int tint = row < third ? 0x33C84B86 : row < third * 2 ? 0x22682476 : 0x220E5C6B;
            gui.fill(sx0 + inset, sy0 + row, sx1 - inset, sy0 + row + 1, tint);
        }
        // Smoothly rounded top notch ("верхняя шторка") with speaker slit and selfie camera
        int nw = 52;
        int nh = 11;
        int nx = left + (PHONE_W - nw) / 2;
        fillTopNotch(gui, nx, top + 2, nw, nh, 5, 0xFF070A0F);
        gui.fill(nx + 16, top + 6, nx + nw - 16, top + 8, 0xFF2B3444);
        gui.fill(nx + nw - 11, top + 5, nx + nw - 8, top + 8, 0xFF1F3D74);
        gui.fill(nx + nw - 10, top + 5, nx + nw - 9, top + 6, 0xFF72AEFF);

        String clock = "22:40";
        if (minecraft != null && minecraft.level != null) {
            long ticks = (minecraft.level.getDayTime() + 6000L) % 24000L;
            int hours = (int) (ticks / 1000L);
            int mins = (int) ((ticks % 1000L) * 60L / 1000L);
            clock = String.format(Locale.ROOT, "%02d:%02d", hours, mins);
        }
        gui.drawString(font, clock, left + 11, top + 6, 0xFFEAF0FA, false);
        gui.drawString(font, "5G", left + PHONE_W - 23, top + 6, 0xFF8BE2AA, false);

        byte state = PhoneClientState.selfState();
        if (state == PhoneCallManager.STATE_IN_CALL || state == PhoneCallManager.STATE_RINGING) {
            String header = state == PhoneCallManager.STATE_RINGING ?
                    (PhoneClientState.isIncoming() ? "Входящий звонок" : "Гудки...") : "На линии";
            gui.drawCenteredString(font, header, left + PHONE_W / 2, top + 46, 0xFFB8C6DA);
            gui.drawCenteredString(font, PhoneClientState.peerName(), left + PHONE_W / 2, top + 68, 0xFFFFFFFF);
            if (state == PhoneCallManager.STATE_IN_CALL && PhoneClientState.callStartedAtMs() > 0L) {
                long sec = Math.max(0L, (System.currentTimeMillis() - PhoneClientState.callStartedAtMs()) / 1000L);
                gui.drawCenteredString(font, String.format(Locale.ROOT, "%02d:%02d", sec / 60L, sec % 60L),
                        left + PHONE_W / 2, top + 90, 0xFF6AE89A);
            }
        } else {
            String titleStr = switch (view) {
                case HOME -> "Айфон 13";
                case CONTACTS -> "Контакты";
                case REPORT -> "Голосовой рапорт";
            };
            gui.drawCenteredString(font, titleStr, left + PHONE_W / 2, top + 25, 0xFFFFFFFF);
            if (view == View.CONTACTS && PhoneClientState.contacts().isEmpty()) {
                gui.drawCenteredString(font, "Других игроков нет", left + PHONE_W / 2, top + 96, 0xFF9AA8BC);
            }
            if (view == View.REPORT) {
                gui.drawWordWrap(font,
                        Component.literal("Назови игрока и причину. Отправка через 3с превью."),
                        left + 12, top + 42, PHONE_W - 24, 0xFFC8D2E2);
            }
        }

        gui.fill(left + 48, top + phoneH - 7, left + PHONE_W - 48, top + phoneH - 5, 0xCCE8EEFA);
        super.render(gui, mouseX, mouseY, partialTick);
    }

    @Override
    public void onClose() {
        if (screenRecording) {
            screenRecording = false;
            PhoneNetwork.sendReportRecordToggle(false);
        }
        super.onClose();
    }

    @Override
    public boolean isPauseScreen() {
        return false;
    }
}
