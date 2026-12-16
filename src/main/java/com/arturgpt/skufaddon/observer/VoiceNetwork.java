package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.client.observer.VoiceClient;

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
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;

import javax.annotation.Nullable;

/**
 * S2C-канал передачи 24 kHz mono PCM голоса Бога А (Фаза 1: чанками <= 24 КБ).
 */
public final class VoiceNetwork {

    private static final String VERSION = "1";
    private static final SimpleChannel CHANNEL = NetworkRegistry.newSimpleChannel(
            SkufAddon.id("voice"),
            () -> VERSION,
            VERSION::equals,
            VERSION::equals);

    private static final AtomicInteger NEXT_CLIP_ID = new AtomicInteger(1);
    private static volatile Boolean runtimeVoiceOverride = null;

    public record VoiceChunk(int clipId, int index, int total, int sampleRate, byte[] data) {

        void write(FriendlyByteBuf buf) {
            buf.writeVarInt(clipId);
            buf.writeVarInt(index);
            buf.writeVarInt(total);
            buf.writeVarInt(sampleRate);
            buf.writeByteArray(data);
        }

        static VoiceChunk read(FriendlyByteBuf buf) {
            int clipId = buf.readVarInt();
            int index = buf.readVarInt();
            int total = buf.readVarInt();
            int sampleRate = buf.readVarInt();
            byte[] data = buf.readByteArray(VoiceChunkAssembler.MAX_CHUNK_BYTES);
            return new VoiceChunk(clipId, index, total, sampleRate, data);
        }
    }

    private VoiceNetwork() {}

    public static void init() {
        CHANNEL.messageBuilder(VoiceChunk.class, 0, NetworkDirection.PLAY_TO_CLIENT)
                .encoder(VoiceChunk::write)
                .decoder(VoiceChunk::read)
                .consumerMainThread((msg, ctx) -> DistExecutor.unsafeRunWhenOn(
                        Dist.CLIENT,
                        () -> () -> VoiceClient.handleChunk(
                                msg.clipId(),
                                msg.index(),
                                msg.total(),
                                msg.sampleRate(),
                                msg.data())))
                .add();
    }

    public static boolean isVoiceEnabled() {
        Boolean override = runtimeVoiceOverride;
        return override != null ? override : ObserverConfig.VOICE_ENABLED.get();
    }

    public static void setRuntimeVoiceEnabled(boolean enabled) {
        runtimeVoiceOverride = enabled;
    }

    /** Нарезает PCM и рассылает всем подключённым игрокам (SVC приоритетно, иначе OpenAL fallback). */
    public static int broadcastPcm(MinecraftServer server, byte[] pcmBytes, int sampleRate) {
        if (!isVoiceEnabled() || server == null || server.getPlayerList().getPlayers().isEmpty()) {
            return 0;
        }
        return broadcastHybrid(server, pcmBytes, sampleRate);
    }

    /** Адресная отправка PCM одному игроку (SVC StaticAudioChannel приоритетно, иначе OpenAL fallback). */
    public static int sendPcmToPlayer(ServerPlayer player, byte[] pcmBytes, int sampleRate) {
        if (!isVoiceEnabled() || player == null || player.hasDisconnected()) {
            return 0;
        }
        if (SvcVoiceBridge.playToPlayer(player, pcmBytes, sampleRate)) {
            return NEXT_CLIP_ID.getAndIncrement();
        }
        long durMs = VoicePcmCodec.estimateDurationMs(pcmBytes != null ? pcmBytes.length : 0, sampleRate);
        VoiceMicManager.muteEchoFor(player.getUUID(), durMs);
        return sendPcmChunks(PacketDistributor.PLAYER.with(() -> player), pcmBytes, sampleRate);
    }

    /** Безусловная отправка (для /boga voice test). */
    public static int broadcastPcmForce(MinecraftServer server, byte[] pcmBytes, int sampleRate) {
        if (server == null || server.getPlayerList().getPlayers().isEmpty()) {
            return 0;
        }
        return broadcastHybrid(server, pcmBytes, sampleRate);
    }

    /** Send OpenAL fallback PCM chunks only to players not already served by SVC streaming. */
    static void sendOpenAlFallback(
                                   MinecraftServer server,
                                   @Nullable UUID privateTargetUuid,
                                   Set<UUID> alreadyDeliveredViaSvc,
                                   byte[] pcmBytes,
                                   int sampleRate) {
        if (!isVoiceEnabled() || server == null || pcmBytes == null || pcmBytes.length < 2) {
            return;
        }
        long durMs = VoicePcmCodec.estimateDurationMs(pcmBytes.length, sampleRate);
        if (privateTargetUuid != null) {
            if (alreadyDeliveredViaSvc.contains(privateTargetUuid)) {
                return;
            }
            ServerPlayer target = server.getPlayerList().getPlayer(privateTargetUuid);
            if (target != null && !target.hasDisconnected()) {
                VoiceMicManager.muteEchoFor(privateTargetUuid, durMs);
                sendPcmChunks(PacketDistributor.PLAYER.with(() -> target), pcmBytes, sampleRate);
            }
            return;
        }
        for (ServerPlayer p : server.getPlayerList().getPlayers()) {
            if (!alreadyDeliveredViaSvc.contains(p.getUUID())) {
                VoiceMicManager.muteEchoFor(p.getUUID(), durMs);
                sendPcmChunks(PacketDistributor.PLAYER.with(() -> p), pcmBytes, sampleRate);
            }
        }
    }

    private static int broadcastHybrid(MinecraftServer server, byte[] pcmBytes, int sampleRate) {
        Set<UUID> viaSvc = SvcVoiceBridge.playToAll(server, pcmBytes, sampleRate);
        List<ServerPlayer> allPlayers = server.getPlayerList().getPlayers();
        if (viaSvc.size() >= allPlayers.size() && !viaSvc.isEmpty()) {
            return NEXT_CLIP_ID.getAndIncrement();
        }
        int clipId = viaSvc.isEmpty() ? 0 : NEXT_CLIP_ID.getAndIncrement();
        long durMs = VoicePcmCodec.estimateDurationMs(pcmBytes != null ? pcmBytes.length : 0, sampleRate);
        for (ServerPlayer p : allPlayers) {
            if (!viaSvc.contains(p.getUUID())) {
                VoiceMicManager.muteEchoFor(p.getUUID(), durMs);
                int sent = sendPcmChunks(PacketDistributor.PLAYER.with(() -> p), pcmBytes, sampleRate);
                if (sent > 0) {
                    clipId = sent;
                }
            }
        }
        return clipId;
    }

    private static int sendPcmChunks(PacketDistributor.PacketTarget target, byte[] pcmBytes, int sampleRate) {
        if (sampleRate < VoiceChunkAssembler.MIN_SAMPLE_RATE || sampleRate > VoiceChunkAssembler.MAX_SAMPLE_RATE) {
            return 0;
        }
        List<byte[]> chunks = VoiceChunkAssembler.splitChunks(pcmBytes);
        if (chunks.isEmpty()) {
            return 0;
        }
        int clipId = NEXT_CLIP_ID.getAndIncrement();
        int total = chunks.size();
        for (int i = 0; i < total; i++) {
            CHANNEL.send(
                    target,
                    new VoiceChunk(clipId, i, total, sampleRate, chunks.get(i)));
        }
        SkufAddon.LOGGER.info(
                "[Voice] Sent clip={} ({} bytes, {} chunks @ {}Hz)",
                clipId,
                pcmBytes.length,
                total,
                sampleRate);
        return clipId;
    }
}
