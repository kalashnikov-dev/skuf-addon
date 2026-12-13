package com.arturgpt.skufaddon.reports;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.client.reports.ReportClient;
import com.arturgpt.skufaddon.reports.ReportLedger.PlayerRow;

import net.minecraft.network.FriendlyByteBuf;
import net.minecraft.server.level.ServerPlayer;
import net.minecraftforge.common.MinecraftForge;
import net.minecraftforge.event.entity.player.PlayerEvent;
import net.minecraftforge.network.NetworkDirection;
import net.minecraftforge.network.NetworkRegistry;
import net.minecraftforge.network.PacketDistributor;
import net.minecraftforge.network.simple.SimpleChannel;

import java.util.List;
import java.util.UUID;

public final class ReportNetwork {

    private static final String VERSION = "1";
    private static final SimpleChannel CHANNEL = NetworkRegistry.newSimpleChannel(SkufAddon.id("reports"),
            () -> VERSION, VERSION::equals, VERSION::equals);

    private record Roster(List<PlayerRow> players) {

        void write(FriendlyByteBuf buf) {
            buf.writeCollection(players, (out, row) -> {
                out.writeUUID(row.id());
                out.writeUtf(row.name());
                out.writeVarInt(row.sent());
            });
        }

        static Roster read(FriendlyByteBuf buf) {
            return new Roster(buf.readList(in -> new PlayerRow(in.readUUID(), in.readUtf(64), in.readVarInt())));
        }
    }

    private record Submit(UUID target, int reasons) {}

    private record Receipt(UUID target, boolean accepted) {}

    public static void init() {
        CHANNEL.messageBuilder(Roster.class, 0, NetworkDirection.PLAY_TO_CLIENT)
                .encoder(Roster::write).decoder(Roster::read)
                .consumerMainThread((msg, ctx) -> ReportClient.update(msg.players())).add();
        CHANNEL.messageBuilder(Submit.class, 1, NetworkDirection.PLAY_TO_SERVER)
                .encoder((msg, buf) -> {
                    buf.writeUUID(msg.target());
                    buf.writeVarInt(msg.reasons());
                }).decoder(buf -> new Submit(buf.readUUID(), buf.readVarInt()))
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
        CHANNEL.sendToServer(new Submit(target, reasons));
    }

    private static void submit(ServerPlayer sender, Submit msg) {
        if (sender == null) return;
        ReportLedger ledger = ReportLedger.get(sender.server);
        boolean accepted = ledger.submit(sender.getUUID(), msg.target(), msg.reasons(),
                sender.server.overworld().getGameTime());
        if (accepted) broadcast(ledger);
        CHANNEL.send(PacketDistributor.PLAYER.with(() -> sender), new Receipt(msg.target(), accepted));
    }

    private static void broadcast(ReportLedger ledger) {
        CHANNEL.send(PacketDistributor.ALL.noArg(), new Roster(ledger.roster()));
    }

    private ReportNetwork() {}
}
