package com.arturgpt.skufaddon.reports;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.nbt.CompoundTag;
import net.minecraft.network.FriendlyByteBuf;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;

import io.netty.buffer.Unpooled;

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

    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void reportBogASelfTargetCustomReasonAndNetworkCodec(GameTestHelper helper) {
        ReportLedger ledger = new ReportLedger();
        UUID kostyan = UUID.randomUUID();
        ledger.register(kostyan, "Kostyan");

        // Must identify Bog A even though not registered as a real player in roster
        if (!ReportLedger.isBogA(ReportLedger.BOG_A_ID) ||
                !"Бог А".equals(ledger.nameOf(ReportLedger.BOG_A_ID))) {
            helper.fail("Expected BOG_A_ID identity & nameOf");
            return;
        }
        // Empty mask + blank custom reason must be rejected
        if (ledger.submit(kostyan, ReportLedger.BOG_A_ID, 0, "   \n ", 100L)) {
            helper.fail("Accepted report with neither checkboxes nor custom reason");
            return;
        }
        // Custom-only reason on Bog A must be accepted & sanitized
        if (!ledger.submit(kostyan, ReportLedger.BOG_A_ID, 0, "  достал со снегом\nи дотой  ", 200L)) {
            helper.fail("Rejected valid custom-only F8 report against Bog A");
            return;
        }
        if (ledger.receivedCount(ReportLedger.BOG_A_ID) != 1 || ledger.sentCount(kostyan) != 1) {
            helper.fail("Unexpected self-report counts");
            return;
        }
        // Synthetic Bog A must stay out of player HUD roster
        boolean bogAInRoster = ledger.roster().stream().anyMatch(r -> ReportLedger.isBogA(r.id()));
        if (bogAInRoster) {
            helper.fail("Bog A must not pollute real player roster/HUD");
            return;
        }

        // Combined reason formatting & sanitization
        List<String> combined = ReportReason.formatReportReasons(ReportReason.SWEAT.bit, "душит в F7");
        if (combined.size() != 2 || !combined.contains("Потел за ММР") || !combined.contains("душит в F7")) {
            helper.fail("Unexpected formatted combined reasons: " + combined);
            return;
        }

        // NBT save/load preserves CustomReason
        ReportLedger reloaded = ReportLedger.load(ledger.save(new CompoundTag()));
        if (reloaded.receivedCount(ReportLedger.BOG_A_ID) != 1 ||
                !"достал со снегом и дотой".equals(reloaded.lastCustomReason(ReportLedger.BOG_A_ID))) {
            helper.fail("NBT round-trip lost custom reason: " + reloaded.lastCustomReason(ReportLedger.BOG_A_ID));
            return;
        }

        // Submit packet round-trip carries customReason
        ReportNetwork.Submit pkt = new ReportNetwork.Submit(ReportLedger.BOG_A_ID, 0, "душит без повода");
        FriendlyByteBuf buf = new FriendlyByteBuf(Unpooled.buffer());
        pkt.write(buf);
        ReportNetwork.Submit decoded = ReportNetwork.Submit.read(buf);
        if (!ReportLedger.BOG_A_ID.equals(decoded.target()) || decoded.reasons() != 0 ||
                !"душит без повода".equals(decoded.customReason())) {
            helper.fail("ReportNetwork.Submit round-trip mismatch: " + decoded);
            return;
        }
        helper.succeed();
    }
}
