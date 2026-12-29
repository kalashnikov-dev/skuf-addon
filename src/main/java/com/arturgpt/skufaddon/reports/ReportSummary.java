package com.arturgpt.skufaddon.reports;

import net.minecraft.network.FriendlyByteBuf;

import java.util.Comparator;
import java.util.HashMap;
import java.util.Map;
import java.util.TreeMap;
import java.util.UUID;
import java.util.function.Function;

/** Only the winners and totals go to clients. Individual report entries stay on the server. */
public record ReportSummary(Top sender, Top player, Top reason, int selfReports, int bogReports, int total) {

    public record Top(String label, int count) {

        static final Top NONE = new Top("", 0);

        private void write(FriendlyByteBuf buf) {
            buf.writeUtf(label, ReportReason.MAX_CUSTOM_REASON_LEN);
            buf.writeVarInt(count);
        }

        private static Top read(FriendlyByteBuf buf) {
            return new Top(buf.readUtf(ReportReason.MAX_CUSTOM_REASON_LEN), buf.readVarInt());
        }
    }

    public static final ReportSummary EMPTY = new ReportSummary(Top.NONE, Top.NONE, Top.NONE, 0, 0, 0);

    void write(FriendlyByteBuf buf) {
        sender.write(buf);
        player.write(buf);
        reason.write(buf);
        buf.writeVarInt(selfReports);
        buf.writeVarInt(bogReports);
        buf.writeVarInt(total);
    }

    static ReportSummary read(FriendlyByteBuf buf) {
        return new ReportSummary(Top.read(buf), Top.read(buf), Top.read(buf), buf.readVarInt(), buf.readVarInt(),
                buf.readVarInt());
    }

    static final class Counts {

        private final Map<UUID, Integer> sent = new HashMap<>();
        private final Map<UUID, Integer> received = new HashMap<>();
        private final Map<String, Integer> reasons = new TreeMap<>(String.CASE_INSENSITIVE_ORDER);
        private int selfReports, bogReports, total;

        void add(UUID sender, UUID target, int mask, String custom) {
            total++;
            sent.merge(sender, 1, Integer::sum);
            if (ReportLedger.isBogA(target)) bogReports++;
            else received.merge(target, 1, Integer::sum);
            if (sender.equals(target)) selfReports++;
            var selected = ReportReason.describeMaskRu(mask);
            for (String reason : selected) reasons.merge(reason, 1, Integer::sum);
            if (!custom.isBlank() && selected.stream().noneMatch(custom::equalsIgnoreCase))
                reasons.merge(custom, 1, Integer::sum);
        }

        int receivedCount(UUID id) {
            return ReportLedger.isBogA(id) ? bogReports : received.getOrDefault(id, 0);
        }

        private static <K> Top top(Map<K, Integer> counts, Function<K, String> display) {
            return counts.entrySet().stream().map(e -> new Top(display.apply(e.getKey()), e.getValue()))
                    .min(Comparator.comparingInt(Top::count).reversed()
                            .thenComparing(Top::label, String.CASE_INSENSITIVE_ORDER).thenComparing(Top::label))
                    .orElse(Top.NONE);
        }

        ReportSummary snapshot(Function<UUID, String> name) {
            return new ReportSummary(top(sent, name), top(received, name), top(reasons, Function.identity()),
                    selfReports, bogReports, total);
        }
    }
}
