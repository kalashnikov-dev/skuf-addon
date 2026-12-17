package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.client.observer.VisionClient;

import net.minecraft.network.FriendlyByteBuf;
import net.minecraft.server.level.ServerPlayer;
import net.minecraftforge.api.distmarker.Dist;
import net.minecraftforge.fml.DistExecutor;
import net.minecraftforge.network.NetworkDirection;
import net.minecraftforge.network.NetworkRegistry;
import net.minecraftforge.network.PacketDistributor;
import net.minecraftforge.network.simple.SimpleChannel;

/**
 * Клиент-серверный канал для Vision («Зрение» Бога А).
 * Использует chunked JPEG (по 24 КБ), чтобы обойти лимит C2S-пакета MC 1.20.1 (32 КБ).
 */
public final class VisionNetwork {

    private static final String VERSION = "1";
    private static final SimpleChannel CHANNEL = NetworkRegistry.newSimpleChannel(
            SkufAddon.id("vision"),
            () -> VERSION,
            VERSION::equals,
            VERSION::equals);

    public record CaptureRequest(int requestId, String caption) {

        void write(FriendlyByteBuf buf) {
            buf.writeVarInt(requestId);
            buf.writeUtf(caption != null ? caption : "", 256);
        }

        static CaptureRequest read(FriendlyByteBuf buf) {
            return new CaptureRequest(buf.readVarInt(), buf.readUtf(256));
        }
    }

    public record CaptureChunk(int requestId, int index, int total, byte[] data, String caption) {

        void write(FriendlyByteBuf buf) {
            buf.writeVarInt(requestId);
            buf.writeVarInt(index);
            buf.writeVarInt(total);
            buf.writeByteArray(data);
            buf.writeUtf(caption != null ? caption : "", 256);
        }

        static CaptureChunk read(FriendlyByteBuf buf) {
            int reqId = buf.readVarInt();
            int idx = buf.readVarInt();
            int tot = buf.readVarInt();
            byte[] bytes = buf.readByteArray(ServerVisionAssembler.MAX_CHUNK_BYTES);
            String cap = buf.readUtf(256);
            return new CaptureChunk(reqId, idx, tot, bytes, cap);
        }
    }

    public record ClientGuiTelemetryRequest(int requestId) {

        void write(FriendlyByteBuf buf) {
            buf.writeVarInt(requestId);
        }

        static ClientGuiTelemetryRequest read(FriendlyByteBuf buf) {
            return new ClientGuiTelemetryRequest(buf.readVarInt());
        }
    }

    public record ClientGuiTelemetryResponse(int requestId, String json) {

        void write(FriendlyByteBuf buf) {
            buf.writeVarInt(requestId);
            String s = json != null ? json : "{}";
            if (s.length() > 4096) {
                s = "{}";
            }
            buf.writeUtf(s, 4096);
        }

        static ClientGuiTelemetryResponse read(FriendlyByteBuf buf) {
            return new ClientGuiTelemetryResponse(buf.readVarInt(), buf.readUtf(4096));
        }
    }

    private VisionNetwork() {}

    public static void init() {
        CHANNEL.messageBuilder(CaptureRequest.class, 0, NetworkDirection.PLAY_TO_CLIENT)
                .encoder(CaptureRequest::write)
                .decoder(CaptureRequest::read)
                .consumerMainThread((msg, ctx) -> DistExecutor.unsafeRunWhenOn(
                        Dist.CLIENT,
                        () -> () -> VisionClient.enqueueCapture(msg.requestId(), msg.caption())))
                .add();

        CHANNEL.messageBuilder(CaptureChunk.class, 1, NetworkDirection.PLAY_TO_SERVER)
                .encoder(CaptureChunk::write)
                .decoder(CaptureChunk::read)
                .consumerMainThread((msg, ctx) -> ServerVisionAssembler.handleChunkFromPlayer(
                        ctx.get().getSender(),
                        msg.requestId(),
                        msg.index(),
                        msg.total(),
                        msg.data(),
                        msg.caption()))
                .add();

        CHANNEL.messageBuilder(ClientGuiTelemetryRequest.class, 2, NetworkDirection.PLAY_TO_CLIENT)
                .encoder(ClientGuiTelemetryRequest::write)
                .decoder(ClientGuiTelemetryRequest::read)
                .consumerMainThread((msg, ctx) -> DistExecutor.unsafeRunWhenOn(
                        Dist.CLIENT,
                        () -> () -> VisionClient.handleGuiTelemetryRequest(msg.requestId())))
                .add();

        CHANNEL.messageBuilder(ClientGuiTelemetryResponse.class, 3, NetworkDirection.PLAY_TO_SERVER)
                .encoder(ClientGuiTelemetryResponse::write)
                .decoder(ClientGuiTelemetryResponse::read)
                .consumerMainThread((msg, ctx) -> ServerVisionAssembler.handleClientGuiTelemetryResponse(
                        ctx.get().getSender(),
                        msg.requestId(),
                        msg.json()))
                .add();
    }

    public static void sendCaptureRequest(ServerPlayer player, int requestId, String caption) {
        if (player == null) {
            return;
        }
        CHANNEL.send(PacketDistributor.PLAYER.with(() -> player), new CaptureRequest(requestId, caption));
    }

    public static void sendChunkToServer(int requestId, int index, int total, byte[] data, String caption) {
        CHANNEL.sendToServer(new CaptureChunk(requestId, index, total, data, caption));
    }

    public static void sendGuiTelemetryRequest(ServerPlayer player, int requestId) {
        if (player == null) {
            return;
        }
        CHANNEL.send(PacketDistributor.PLAYER.with(() -> player), new ClientGuiTelemetryRequest(requestId));
    }

    public static void sendGuiTelemetryResponse(int requestId, String json) {
        CHANNEL.sendToServer(new ClientGuiTelemetryResponse(requestId, json));
    }
}
