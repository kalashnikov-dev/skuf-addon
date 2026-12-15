package com.arturgpt.skufaddon.reports;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.nbt.CompoundTag;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;

import java.util.List;
import java.util.UUID;

@PrefixGameTestTemplate(false)
@GameTestHolder(SkufAddon.MOD_ID)
public final class ReportLedgerGameTest {

    private ReportLedgerGameTest() {}

    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void reportLedgerCountsReasonsAndNbtRoundTrip(GameTestHelper helper) {
        ReportLedger ledger = new ReportLedger();
        UUID kostyan = UUID.randomUUID();
        UUID arsen = UUID.randomUUID();

        ledger.register(kostyan, "Kostyan");
        ledger.register(arsen, "Arsen");

        // Invalid mask 0 must be rejected
        if (ledger.submit(kostyan, arsen, 0, 100L)) {
            helper.fail("ReportLedger accepted invalid zero reason mask");
            return;
        }

        int mask = ReportReason.SWEAT.bit | ReportReason.VIBE.bit;
        if (!ledger.submit(kostyan, arsen, mask, 200L)) {
            helper.fail("ReportLedger rejected valid F8 report");
            return;
        }
        if (ledger.sentCount(kostyan) != 1 || ledger.receivedCount(arsen) != 1) {
            helper.fail("Expected sent=1, received=1 but got sent=" +
                    ledger.sentCount(kostyan) + " received=" + ledger.receivedCount(arsen));
            return;
        }
        if (!"Arsen".equals(ledger.nameOf(arsen))) {
            helper.fail("Expected nameOf(arsen)='Arsen', got '" + ledger.nameOf(arsen) + "'");
            return;
        }

        List<String> ru = ReportReason.describeMaskRu(mask);
        if (ru.size() != 2 || !ru.contains("Потел за ММР") || !ru.contains("Испортил вайб в сауне")) {
            helper.fail("Unexpected Russian reason labels: " + ru);
            return;
        }

        // NBT save -> load round-trip must preserve counts and target history
        CompoundTag saved = ledger.save(new CompoundTag());
        ReportLedger reloaded = ReportLedger.load(saved);
        if (reloaded.sentCount(kostyan) != 1 || reloaded.receivedCount(arsen) != 1) {
            helper.fail("NBT round-trip lost report counts: sent=" +
                    reloaded.sentCount(kostyan) + " received=" + reloaded.receivedCount(arsen));
            return;
        }

        helper.succeed();
    }
}
