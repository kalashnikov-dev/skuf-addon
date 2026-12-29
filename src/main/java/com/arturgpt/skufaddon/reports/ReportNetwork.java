package com.arturgpt.skufaddon.reports;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.client.reports.ReportClient;
import com.arturgpt.skufaddon.observer.ObserverHttpClient;
import com.arturgpt.skufaddon.reports.ReportLedger.PlayerRow;

import net.minecraft.network.FriendlyByteBuf;
import net.minecraft.server.level.ServerPlayer;
import net.minecraftforge.common.MinecraftForge;
import net.minecraftforge.event.entity.player.PlayerEvent;
import net.minecraftforge.network.NetworkDirection;
import net.minecraftforge.network.NetworkRegistry;
import net.minecraftforge.network.PacketDistributor;
import net.minecraftforge.network.simple.SimpleChannel;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;

import java.util.List;
import java.util.UUID;

public final class ReportNetwork {

    private static final String VERSION = "3";
    private static final long SELF_REPORT_COOLDOWN_MS = 3_000L;
    private static final SimpleChannel CHANNEL = NetworkRegistry.newSimpleChannel(SkufAddon.id("reports"),
            () -> VERSION, VERSION::equals, VERSION::equals);

    record Roster(List<PlayerRow> players, ReportSummary shift, ReportSummary lifetime) {

        void write(FriendlyByteBuf buf) {
            buf.writeCollection(players, (out, row) -> {
                out.writeUUID(row.id());
                out.writeUtf(row.name());
                out.writeVarInt(row.sent());
            });
            shift.write(buf);
            lifetime.write(buf);
        }

        static Roster read(FriendlyByteBuf buf) {
            return new Roster(buf.readList(in -> new PlayerRow(in.readUUID(), in.readUtf(64), in.readVarInt())),
                    ReportSummary.read(buf), ReportSummary.read(buf));
        }
    }

    public record Submit(UUID target, int reasons, String customReason) {

        public void write(FriendlyByteBuf buf) {
            buf.writeUUID(target);
            buf.writeVarInt(reasons);
            buf.writeUtf(ReportReason.sanitizeCustomReason(customReason), ReportReason.MAX_CUSTOM_REASON_LEN);
        }

        public static Submit read(FriendlyByteBuf buf) {
            return new Submit(buf.readUUID(), buf.readVarInt(), buf.readUtf(ReportReason.MAX_CUSTOM_REASON_LEN));
        }
    }

    private record Receipt(UUID target, boolean accepted) {}

    public static void init() {
        CHANNEL.messageBuilder(Roster.class, 0, NetworkDirection.PLAY_TO_CLIENT)
                .encoder(Roster::write).decoder(Roster::read)
                .consumerMainThread((msg, ctx) -> ReportClient.update(msg.players(), msg.shift(), msg.lifetime()))
                .add();
        CHANNEL.messageBuilder(Submit.class, 1, NetworkDirection.PLAY_TO_SERVER)
                .encoder(Submit::write)
                .decoder(Submit::read)
                .consumerMainThread((msg, ctx) -> submit(ctx.get().getSender(), msg)).add();
        CHANNEL.messageBuilder(Receipt.class, 2, NetworkDirection.PLAY_TO_CLIENT)
                .encoder((msg, buf) -> {
                    buf.writeUUID(msg.target());
                    buf.writeBoolean(msg.accepted());
                }).decoder(buf -> new Receipt(buf.readUUID(), buf.readBoolean()))
                .consumerMainThread((msg, ctx) -> ReportClient.receipt(msg.target(), msg.accepted())).add();
        MinecraftForge.EVENT_BUS.addListener(ReportNetwork::onLogin);
    }

    private static void onLogin(PlayerEvent.PlayerLoggedInEvent event) {
        if (event.getEntity() instanceof ServerPlayer player) {
            ReportLedger ledger = ReportLedger.get(player.server);
            ledger.register(player.getUUID(), player.getGameProfile().getName());
            broadcast(ledger);
        }
    }

    public static void send(UUID target, int reasons) {
        send(target, reasons, "");
    }

    public static void send(UUID target, int reasons, String customReason) {
        CHANNEL.sendToServer(new Submit(target, reasons, ReportReason.sanitizeCustomReason(customReason)));
    }

    private static void submit(ServerPlayer sender, Submit msg) {
        if (sender == null) return;
        ReportLedger ledger = ReportLedger.get(sender.server);
        boolean accepted = ledger.submit(sender.getUUID(), msg.target(), msg.reasons(),
                msg.customReason(), sender.server.overworld().getGameTime());
        if (accepted) {
            broadcast(ledger);
            notifyObserver(sender, ledger, msg.target(), msg.reasons(), msg.customReason());
        }
        CHANNEL.send(PacketDistributor.PLAYER.with(() -> sender), new Receipt(msg.target(), accepted));
    }

    private static void notifyObserver(
                                       ServerPlayer sender,
                                       ReportLedger ledger,
                                       UUID targetId,
                                       int reasonMask,
                                       String rawCustomReason) {
        String reporterName = sender.getGameProfile().getName();
        String targetName = ledger.nameOf(targetId);
        boolean selfReport = ReportLedger.isBogA(targetId);
        String customReason = ReportReason.sanitizeCustomReason(rawCustomReason);
        JsonArray reasons = new JsonArray();
        for (String label : ReportReason.describeMaskRu(reasonMask)) {
            reasons.add(label);
        }
        JsonObject payload = new JsonObject();
        payload.addProperty("reporter", reporterName);
        payload.addProperty("target", targetName);
        payload.addProperty("self_report", selfReport);
        payload.add("reasons", reasons);
        if (!customReason.isEmpty()) {
            payload.addProperty("custom_reason", customReason);
        }
        payload.addProperty("reporter_sent_total", ledger.sentCount(sender.getUUID()));
        payload.addProperty("target_received_total", ledger.receivedCount(targetId));

        SkufAddon.LOGGER.info(
                "[Observer] F8 report: {} -> {} (self={}, custom='{}', target total={})",
                reporterName,
                targetName,
                selfReport,
                customReason,
                ledger.receivedCount(targetId));

        String dim = sender.level().dimension().location().toString();
        if (selfReport) {
            ObserverHttpClient.sendImmediateWorldEvent(
                    sender.server,
                    sender,
                    "player_report",
                    payload,
                    "player_report_self",
                    SELF_REPORT_COOLDOWN_MS,
                    sender.blockPosition(),
                    dim);
            return;
        }
        ObserverHttpClient.sendWorldEvent(
                sender.server,
                sender,
                "player_report",
                payload,
                ObserverHttpClient.EventPriority.CRITICAL,
                sender.blockPosition(),
                dim);
    }

    private static void broadcast(ReportLedger ledger) {
        CHANNEL.send(PacketDistributor.ALL.noArg(),
                new Roster(ledger.roster(), ledger.shiftSummary(), ledger.lifetimeSummary()));
    }

    private ReportNetwork() {}
}
