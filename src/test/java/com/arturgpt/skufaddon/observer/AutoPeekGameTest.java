package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;

import java.util.UUID;

@PrefixGameTestTemplate(false)
@GameTestHolder(SkufAddon.MOD_ID)
public final class AutoPeekGameTest {

    private AutoPeekGameTest() {}

    @GameTest(template = "empty_5x5", timeoutTicks = 60)
    public static void autoPeekAlwaysEnabledSentinelParsingAndProactiveGuards(GameTestHelper helper) {
        ServerVisionAssembler.resetForTest();
        try {
            UUID player = UUID.randomUUID();
            // Auto-peek opt-out removed: controlled globally by AUTO_PEEK_ENABLED + runtime context guards
            if (!ServerVisionAssembler.isAutoPeekGloballyEnabled()) {
                helper.fail("Expected auto-peek globally enabled by default");
                return;
            }

            // Verify sentinel directive parsing without leaking prefix
            var dAuto = ServerVisionAssembler.parsePeekCaption(ServerVisionAssembler.AUTO_PEEK_PREFIX + "AFK 12 мин");
            var dForce = ServerVisionAssembler
                    .parsePeekCaption(ServerVisionAssembler.FORCE_PEEK_PREFIX + "ручная проверка");
            var dNormal = ServerVisionAssembler.parsePeekCaption("зацени базу");
            if (dAuto == null || !dAuto.autoPeek() || dAuto.forcePeek() || !"AFK 12 мин".equals(dAuto.reason()) ||
                    dForce == null || !dForce.autoPeek() || !dForce.forcePeek() ||
                    !"ручная проверка".equals(dForce.reason()) ||
                    dNormal != null) {
                helper.fail("Unexpected parsePeekCaption behavior");
                return;
            }

            // Force-peek upload must bypass cooldown even right after normal vision capture
            byte[] jpeg = new byte[] { (byte) 0xFF, (byte) 0xD8, (byte) 0xFF, (byte) 0xE0, 0x01, 0x02, (byte) 0xFF,
                    (byte) 0xD9 };
            var rNormal = ServerVisionAssembler.acceptChunk(player, 0, 0, 1, jpeg, "глянь");
            var rForce = ServerVisionAssembler.acceptChunk(
                    player,
                    0,
                    0,
                    1,
                    jpeg,
                    ServerVisionAssembler.FORCE_PEEK_PREFIX + "тест");
            if (rNormal.status() != ServerVisionAssembler.Status.COMPLETE ||
                    rForce.status() != ServerVisionAssembler.Status.COMPLETE) {
                helper.fail("Expected forced auto-peek to bypass vision cooldown");
                return;
            }

            // Proactive context guard: F7 screen open or proactive=off blocks player eligibility
            if (!ObserverEvents.isUuidEligibleForProactive(player)) {
                helper.fail("Expected fresh UUID eligible for proactive DMs");
                return;
            }
            DmChatNetwork.setDmScreenOpen(player, true);
            if (ObserverEvents.isUuidEligibleForProactive(player)) {
                helper.fail("Expected open F7 screen to suppress proactive DM trigger");
                return;
            }
            DmChatNetwork.setDmScreenOpen(player, false);
            DmChatNetwork.setProactiveMode(player, DmChatNetwork.PROACTIVE_OFF);
            if (ObserverEvents.isUuidEligibleForProactive(player)) {
                helper.fail("Expected proactive=off to suppress proactive DM trigger");
                return;
            }
            DmChatNetwork.setProactiveMode(player, DmChatNetwork.PROACTIVE_ON);

            helper.succeed();
        } finally {
            ServerVisionAssembler.resetForTest();
        }
    }
}
