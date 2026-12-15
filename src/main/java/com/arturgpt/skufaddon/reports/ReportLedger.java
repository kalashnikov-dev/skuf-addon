package com.arturgpt.skufaddon.reports;

import net.minecraft.nbt.CompoundTag;
import net.minecraft.nbt.ListTag;
import net.minecraft.nbt.Tag;
import net.minecraft.server.MinecraftServer;
import net.minecraft.world.level.saveddata.SavedData;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

public final class ReportLedger extends SavedData {

    public record PlayerRow(UUID id, String name, int sent) {}

    private final Map<UUID, PlayerRow> players = new HashMap<>();
    private final ListTag reports = new ListTag();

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
        PlayerRow row = players.get(id);
        return row != null ? row.name() : id.toString();
    }

    public int sentCount(UUID sender) {
        PlayerRow row = players.get(sender);
        return row != null ? row.sent() : 0;
    }

    public int receivedCount(UUID target) {
        int count = 0;
        for (Tag item : reports) {
            if (item instanceof CompoundTag entry && entry.hasUUID("Target") &&
                    target.equals(entry.getUUID("Target"))) {
                count++;
            }
        }
        return count;
    }

    public boolean submit(UUID sender, UUID target, int reasons, long gameTime) {
        PlayerRow row = players.get(sender);
        if (row == null || !players.containsKey(target) || !ReportReason.valid(reasons)) {
            return false;
        }
        CompoundTag entry = new CompoundTag();
        entry.putUUID("Sender", sender);
        entry.putUUID("Target", target);
        entry.putInt("Reasons", reasons);
        entry.putLong("GameTime", gameTime);
        reports.add(entry);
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
