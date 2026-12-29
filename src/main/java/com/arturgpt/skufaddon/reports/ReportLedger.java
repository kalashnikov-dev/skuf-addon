package com.arturgpt.skufaddon.reports;

import net.minecraft.nbt.CompoundTag;
import net.minecraft.nbt.ListTag;
import net.minecraft.nbt.Tag;
import net.minecraft.server.MinecraftServer;
import net.minecraft.world.level.saveddata.SavedData;

import org.jetbrains.annotations.Nullable;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

public final class ReportLedger extends SavedData {

    public static final UUID BOG_A_ID = UUID.nameUUIDFromBytes("skufaddon:bog_a".getBytes(StandardCharsets.UTF_8));
    public static final String BOG_A_NAME = "Бог А";

    public record PlayerRow(UUID id, String name, int sent) {}

    public static boolean isBogA(@Nullable UUID id) {
        return BOG_A_ID.equals(id);
    }

    private final Map<UUID, PlayerRow> players = new HashMap<>();
    private final ListTag reports = new ListTag();
    // SavedData lives for the lifetime of the server. Reconnecting does not start a new shift.
    private final ReportSummary.Counts shift = new ReportSummary.Counts();
    private final ReportSummary.Counts lifetime = new ReportSummary.Counts();

    public ReportSummary shiftSummary() {
        return shift.snapshot(this::nameOf);
    }

    public ReportSummary lifetimeSummary() {
        return lifetime.snapshot(this::nameOf);
    }

    public static ReportLedger get(MinecraftServer server) {
        return server.overworld().getDataStorage().computeIfAbsent(ReportLedger::load, ReportLedger::new,
                "skufaddon_reports");
    }

    public void register(UUID id, String name) {
        PlayerRow old = players.get(id);
        if (old == null || !old.name().equals(name)) {
            players.put(id, new PlayerRow(id, name, old == null ? 0 : old.sent()));
            setDirty();
        }
    }

    public List<PlayerRow> roster() {
        List<PlayerRow> rows = new ArrayList<>(players.values());
        rows.sort(Comparator.comparingInt(PlayerRow::sent).reversed()
                .thenComparing(PlayerRow::name, String.CASE_INSENSITIVE_ORDER)
                .thenComparing(PlayerRow::id));
        return rows;
    }

    public String nameOf(UUID id) {
        if (isBogA(id)) {
            return BOG_A_NAME;
        }
        PlayerRow row = players.get(id);
        return row != null ? row.name() : id.toString();
    }

    public int sentCount(UUID sender) {
        PlayerRow row = players.get(sender);
        return row != null ? row.sent() : 0;
    }

    public int receivedCount(UUID target) {
        return lifetime.receivedCount(target);
    }

    public String lastCustomReason(UUID target) {
        for (int i = reports.size() - 1; i >= 0; i--) {
            if (reports.get(i) instanceof CompoundTag entry && entry.hasUUID("Target") &&
                    target.equals(entry.getUUID("Target")) && entry.contains("CustomReason")) {
                return entry.getString("CustomReason");
            }
        }
        return "";
    }

    public boolean submit(UUID sender, UUID target, int reasons, long gameTime) {
        return submit(sender, target, reasons, "", gameTime);
    }

    public boolean submit(
                          UUID sender,
                          UUID target,
                          int reasons,
                          @Nullable String customReason,
                          long gameTime) {
        PlayerRow row = players.get(sender);
        boolean knownTarget = isBogA(target) || players.containsKey(target);
        if (row == null || !knownTarget || !ReportReason.validSubmission(reasons, customReason)) {
            return false;
        }
        String cleanCustom = ReportReason.sanitizeCustomReason(customReason);
        CompoundTag entry = new CompoundTag();
        entry.putUUID("Sender", sender);
        entry.putUUID("Target", target);
        entry.putInt("Reasons", reasons);
        if (!cleanCustom.isEmpty()) {
            entry.putString("CustomReason", cleanCustom);
        }
        entry.putLong("GameTime", gameTime);
        reports.add(entry);
        shift.add(sender, target, reasons, cleanCustom);
        lifetime.add(sender, target, reasons, cleanCustom);
        players.put(sender, new PlayerRow(sender, row.name(), row.sent() + 1));
        setDirty();
        return true;
    }

    public static ReportLedger load(CompoundTag tag) {
        ReportLedger ledger = new ReportLedger();
        for (Tag item : tag.getList("Players", Tag.TAG_COMPOUND)) {
            CompoundTag player = (CompoundTag) item;
            UUID id = player.getUUID("Id");
            ledger.players.put(id, new PlayerRow(id, player.getString("Name"), player.getInt("Sent")));
        }
        ledger.reports.addAll(tag.getList("Reports", Tag.TAG_COMPOUND));
        for (Tag item : ledger.reports) {
            if (item instanceof CompoundTag entry && entry.hasUUID("Sender") && entry.hasUUID("Target")) {
                ledger.lifetime.add(entry.getUUID("Sender"), entry.getUUID("Target"), entry.getInt("Reasons"),
                        ReportReason.sanitizeCustomReason(entry.getString("CustomReason")));
            }
        }
        return ledger;
    }

    @Override
    public CompoundTag save(CompoundTag tag) {
        ListTag roster = new ListTag();
        for (PlayerRow row : players.values()) {
            CompoundTag player = new CompoundTag();
            player.putUUID("Id", row.id());
            player.putString("Name", row.name());
            player.putInt("Sent", row.sent());
            roster.add(player);
        }
        tag.put("Players", roster);
        tag.put("Reports", reports.copy());
        return tag;
    }
}
