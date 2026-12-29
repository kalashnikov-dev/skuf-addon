package com.arturgpt.skufaddon.client.phone;

import net.minecraft.client.Minecraft;
import net.minecraft.client.gui.GuiGraphics;

import java.util.Locale;

/**
 * Compact top-right Midnight iPhone notification banner for incoming calls
 * and the 3-second voice-report preview countdown.
 */
final class PhoneHudOverlay {

    private PhoneHudOverlay() {}

    static void render(GuiGraphics gui, int screenWidth) {
        Minecraft mc = Minecraft.getInstance();
        if (mc.options.hideGui || mc.player == null) {
            return;
        }
        int y = 44;
        if (PhoneClientState.hasIncomingBanner()) {
            String title = "Звонит: " + PhoneClientState.incomingCallerBanner();
            String hint = "Возьми Айфон 13 и нажми ПКМ";
            drawCard(gui, mc, screenWidth, y, title, hint, 0xFF39D978);
            y += 38;
        }
        PhoneClientState.PendingReport pending = PhoneClientState.pendingReport();
        if (pending != null) {
            double leftSec = Math.max(0.0, (pending.expiresAtMs() - System.currentTimeMillis()) / 1000.0);
            String title = "Рапорт -> " + pending.targetName() +
                    String.format(Locale.ROOT, " (%.1fс)", leftSec);
            String snippet = pending.customReason();
            if (snippet.length() > 28) {
                snippet = snippet.substring(0, 28) + "...";
            }
            String cancelKey = PhoneClient.CANCEL_REPORT_KEY.getTranslatedKeyMessage().getString();
            String hint = snippet + " [" + cancelKey + " - отмена]";
            drawCard(gui, mc, screenWidth, y, title, hint, 0xFFE5535A);
        }
    }

    private static void drawCard(
                                 GuiGraphics gui,
                                 Minecraft mc,
                                 int screenWidth,
                                 int y,
                                 String title,
                                 String subtitle,
                                 int accent) {
        int w = Math.max(
                160,
                Math.min(Math.min(340, screenWidth - 16),
                        Math.max(mc.font.width(title), mc.font.width(subtitle)) + 18));
        int x = screenWidth - w - 8;
        int h = 32;
        gui.fill(x, y, x + w, y + h, 0xEC111722);
        gui.fill(x, y, x + 3, y + h, accent);
        gui.drawString(mc.font, title, x + 8, y + 6, 0xFFFFFFFF, false);
        gui.drawString(mc.font, subtitle, x + 8, y + 18, 0xFFB8C6DA, false);
    }
}
