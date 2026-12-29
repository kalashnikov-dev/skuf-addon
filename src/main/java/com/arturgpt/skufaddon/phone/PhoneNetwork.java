package com.arturgpt.skufaddon.phone;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.network.FriendlyByteBuf;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerPlayer;
import net.minecraftforge.api.distmarker.Dist;
import net.minecraftforge.fml.DistExecutor;
import net.minecraftforge.network.NetworkDirection;
import net.minecraftforge.network.NetworkRegistry;
import net.minecraftforge.network.PacketDistributor;
import net.minecraftforge.network.simple.SimpleChannel;

import java.util.List;
import java.util.UUID;

import javax.annotation.Nullable;

/**
 * Dedicated Forge SimpleChannel for iPhone 13 contacts, P2P call signaling, visual state sync,
 * and voice-report preview handoff.
 */
public final class PhoneNetwork {

    private static final String VERSION = "1";
    private static final SimpleChannel CHANNEL = NetworkRegistry.newSimpleChannel(
            SkufAddon.id("phone"),
            () -> VERSION,
            VERSION::equals,
            VERSION::equals);

    public static final byte ACTION_DIAL = 0;
    public static final byte ACTION_ANSWER = 1;
    public static final byte ACTION_HANGUP = 2;
    public static final byte ACTION_TOGGLE_SPEAKER = 3;
    public static final byte ACTION_CALL_BOGA = 4;
    public static final byte ACTION_CALL_BOGA_ALL = 5;

    public record ContactEntry(UUID id, String name, boolean hasPhone, boolean hasSvc, boolean busy) {}

    private record ContactsRequest() {}

    private record ContactsSnapshot(List<ContactEntry> contacts) {

        void write(FriendlyByteBuf buf) {
            buf.writeCollection(contacts, (out, c) -> {
                out.writeUUID(c.id());
                out.writeUtf(c.name(), 64);
                out.writeBoolean(c.hasPhone());
                out.writeBoolean(c.hasSvc());
                out.writeBoolean(c.busy());
            });
        }

        static ContactsSnapshot read(FriendlyByteBuf buf) {
            return new ContactsSnapshot(buf.readList(in -> new ContactEntry(
                    in.readUUID(),
                    in.readUtf(64),
                    in.readBoolean(),
                    in.readBoolean(),
                    in.readBoolean())));
        }
    }

    private record CallAction(byte action, boolean hasTarget, UUID targetId) {

        void write(FriendlyByteBuf buf) {
            buf.writeByte(action);
            buf.writeBoolean(hasTarget);
            if (hasTarget) {
                buf.writeUUID(targetId);
            }
        }

        static CallAction read(FriendlyByteBuf buf) {
            byte a = buf.readByte();
            boolean has = buf.readBoolean();
            UUID id = has ? buf.readUUID() : new UUID(0L, 0L);
            return new CallAction(a, has, id);
        }
    }

    private record ReportRecordToggle(boolean recording) {}

    private record VisualStateSync(UUID playerId, byte state) {}

    private record SelfCallState(
                                 byte state,
                                 String peerName,
                                 boolean bogaCall,
                                 boolean incoming,
                                 boolean outgoing,
                                 boolean speakerphone,
                                 long startedAtMs) {

        void write(FriendlyByteBuf buf) {
            buf.writeByte(state);
            buf.writeUtf(peerName == null ? "" : peerName, 64);
            buf.writeBoolean(bogaCall);
            buf.writeBoolean(incoming);
            buf.writeBoolean(outgoing);
            buf.writeBoolean(speakerphone);
            buf.writeLong(startedAtMs);
        }

        static SelfCallState read(FriendlyByteBuf buf) {
            return new SelfCallState(
                    buf.readByte(),
                    buf.readUtf(64),
                    buf.readBoolean(),
                    buf.readBoolean(),
                    buf.readBoolean(),
                    buf.readBoolean(),
                    buf.readLong());
        }
    }

    private record IncomingBanner(String callerName, boolean active) {}

    private record ReportPreview(
                                 boolean hasTarget,
                                 UUID targetId,
                                 String targetName,
                                 int reasonMask,
                                 String customReason,
                                 boolean needsPicker) {

        void write(FriendlyByteBuf buf) {
            buf.writeBoolean(hasTarget);
            if (hasTarget) {
                buf.writeUUID(targetId);
            }
            buf.writeUtf(targetName == null ? "" : targetName, 64);
            buf.writeVarInt(reasonMask);
            buf.writeUtf(customReason == null ? "" : customReason, 160);
            buf.writeBoolean(needsPicker);
        }

        static ReportPreview read(FriendlyByteBuf buf) {
            boolean has = buf.readBoolean();
            UUID id = has ? buf.readUUID() : null;
            return new ReportPreview(
                    has,
                    id,
                    buf.readUtf(64),
                    buf.readVarInt(),
                    buf.readUtf(160),
                    buf.readBoolean());
        }
    }

    private PhoneNetwork() {}

    public static void init() {
        CHANNEL.messageBuilder(ContactsRequest.class, 0, NetworkDirection.PLAY_TO_SERVER)
                .encoder((m, b) -> {})
                .decoder(b -> new ContactsRequest())
                .consumerMainThread((m, ctx) -> {
                    ServerPlayer sender = ctx.get().getSender();
                    if (sender != null) {
                        CHANNEL.send(PacketDistributor.PLAYER.with(() -> sender),
                                new ContactsSnapshot(PhoneCallManager.buildContacts(sender)));
                    }
                }).add();

        CHANNEL.messageBuilder(ContactsSnapshot.class, 1, NetworkDirection.PLAY_TO_CLIENT)
                .encoder(ContactsSnapshot::write)
                .decoder(ContactsSnapshot::read)
                .consumerMainThread((m, ctx) -> DistExecutor.unsafeRunWhenOn(Dist.CLIENT,
                        () -> () -> com.arturgpt.skufaddon.client.phone.PhoneClientState
                                .updateContacts(m.contacts())))
                .add();

        CHANNEL.messageBuilder(CallAction.class, 2, NetworkDirection.PLAY_TO_SERVER)
                .encoder(CallAction::write)
                .decoder(CallAction::read)
                .consumerMainThread((m, ctx) -> {
                    ServerPlayer sender = ctx.get().getSender();
                    if (sender == null) return;
                    switch (m.action()) {
                        case ACTION_DIAL -> {
                            if (m.hasTarget()) PhoneCallManager.startP2pCall(sender, m.targetId());
                        }
                        case ACTION_ANSWER -> PhoneCallManager.answerCall(sender);
                        case ACTION_HANGUP -> PhoneCallManager.hangup(sender, "Сброс");
                        case ACTION_TOGGLE_SPEAKER -> PhoneCallManager.toggleSpeakerphone(sender);
                        case ACTION_CALL_BOGA -> PhoneCallManager.startBogACall(sender, false);
                        case ACTION_CALL_BOGA_ALL -> PhoneCallManager.startBogACall(sender, true);
                        default -> {}
                    }
                }).add();

        CHANNEL.messageBuilder(ReportRecordToggle.class, 3, NetworkDirection.PLAY_TO_SERVER)
                .encoder((m, b) -> b.writeBoolean(m.recording()))
                .decoder(b -> new ReportRecordToggle(b.readBoolean()))
                .consumerMainThread((m, ctx) -> {
                    ServerPlayer sender = ctx.get().getSender();
                    if (sender != null) PhoneCallManager.setReportRecording(sender, m.recording());
                }).add();

        CHANNEL.messageBuilder(VisualStateSync.class, 4, NetworkDirection.PLAY_TO_CLIENT)
                .encoder((m, b) -> {
                    b.writeUUID(m.playerId());
                    b.writeByte(m.state());
                })
                .decoder(b -> new VisualStateSync(b.readUUID(), b.readByte()))
                .consumerMainThread((m, ctx) -> DistExecutor.unsafeRunWhenOn(Dist.CLIENT,
                        () -> () -> com.arturgpt.skufaddon.client.phone.PhoneClientState
                                .setVisualState(m.playerId(), m.state())))
                .add();

        CHANNEL.messageBuilder(SelfCallState.class, 5, NetworkDirection.PLAY_TO_CLIENT)
                .encoder(SelfCallState::write)
                .decoder(SelfCallState::read)
                .consumerMainThread((m, ctx) -> DistExecutor.unsafeRunWhenOn(Dist.CLIENT,
                        () -> () -> com.arturgpt.skufaddon.client.phone.PhoneClientState.updateSelfCall(
                                m.state(), m.peerName(), m.bogaCall(), m.incoming(), m.outgoing(),
                                m.speakerphone(), m.startedAtMs())))
                .add();

        CHANNEL.messageBuilder(IncomingBanner.class, 6, NetworkDirection.PLAY_TO_CLIENT)
                .encoder((m, b) -> {
                    b.writeUtf(m.callerName() == null ? "" : m.callerName(), 64);
                    b.writeBoolean(m.active());
                })
                .decoder(b -> new IncomingBanner(b.readUtf(64), b.readBoolean()))
                .consumerMainThread((m, ctx) -> DistExecutor.unsafeRunWhenOn(Dist.CLIENT,
                        () -> () -> com.arturgpt.skufaddon.client.phone.PhoneClientState
                                .setIncomingBanner(m.callerName(), m.active())))
                .add();

        CHANNEL.messageBuilder(ReportPreview.class, 7, NetworkDirection.PLAY_TO_CLIENT)
                .encoder(ReportPreview::write)
                .decoder(ReportPreview::read)
                .consumerMainThread((m, ctx) -> DistExecutor.unsafeRunWhenOn(Dist.CLIENT,
                        () -> () -> com.arturgpt.skufaddon.client.phone.PhoneClient.onReportPreview(
                                m.targetId(), m.targetName(), m.reasonMask(), m.customReason(), m.needsPicker())))
                .add();
    }

    public static void requestContacts() {
        CHANNEL.sendToServer(new ContactsRequest());
    }

    public static void sendCallAction(byte action, @Nullable UUID targetId) {
        CHANNEL.sendToServer(new CallAction(action, targetId != null,
                targetId != null ? targetId : new UUID(0L, 0L)));
    }

    public static void sendReportRecordToggle(boolean recording) {
        CHANNEL.sendToServer(new ReportRecordToggle(recording));
    }

    static void broadcastVisualState(MinecraftServer server, UUID playerId, byte state) {
        if (server != null) {
            CHANNEL.send(PacketDistributor.ALL.noArg(), new VisualStateSync(playerId, state));
        }
    }

    static void sendSelfCallState(
                                  ServerPlayer target,
                                  byte state,
                                  String peerName,
                                  boolean bogaCall,
                                  boolean incoming,
                                  boolean outgoing,
                                  boolean speakerphone,
                                  long startedAtMs) {
        if (target == null || target.connection == null) return;
        CHANNEL.send(PacketDistributor.PLAYER.with(() -> target),
                new SelfCallState(state, peerName, bogaCall, incoming, outgoing, speakerphone, startedAtMs));
    }

    static void sendIncomingBanner(ServerPlayer target, String callerName, boolean active) {
        if (target == null || target.connection == null) return;
        CHANNEL.send(PacketDistributor.PLAYER.with(() -> target), new IncomingBanner(callerName, active));
    }

    static void sendReportPreview(
                                  ServerPlayer target,
                                  @Nullable UUID targetId,
                                  String targetName,
                                  int reasonMask,
                                  String customReason,
                                  boolean needsPicker) {
        if (target == null || target.connection == null) return;
        CHANNEL.send(PacketDistributor.PLAYER.with(() -> target),
                new ReportPreview(targetId != null, targetId, targetName, reasonMask, customReason, needsPicker));
    }
}
