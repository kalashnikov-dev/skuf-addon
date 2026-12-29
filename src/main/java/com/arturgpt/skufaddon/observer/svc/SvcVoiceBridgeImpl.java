package com.arturgpt.skufaddon.observer.svc;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.observer.ObserverConfig;
import com.arturgpt.skufaddon.observer.ObserverHttpClient;
import com.arturgpt.skufaddon.observer.SvcVoiceBridge;
import com.arturgpt.skufaddon.observer.VoiceCallManager;
import com.arturgpt.skufaddon.observer.VoiceDevTap;
import com.arturgpt.skufaddon.observer.VoiceMicManager;
import com.arturgpt.skufaddon.observer.VoicePcmCodec;
import com.arturgpt.skufaddon.observer.VoicePcmStreamBuffer;
import com.arturgpt.skufaddon.observer.VoiceUtteranceBuffer;

import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerPlayer;

import de.maxhenkel.voicechat.api.VoicechatConnection;
import de.maxhenkel.voicechat.api.VoicechatServerApi;
import de.maxhenkel.voicechat.api.audiochannel.AudioPlayer;
import de.maxhenkel.voicechat.api.audiochannel.LocationalAudioChannel;
import de.maxhenkel.voicechat.api.audiochannel.StaticAudioChannel;
import de.maxhenkel.voicechat.api.events.MicrophonePacketEvent;
import de.maxhenkel.voicechat.api.opus.OpusDecoder;
import de.maxhenkel.voicechat.api.opus.OpusEncoder;

import java.io.ByteArrayOutputStream;
import java.util.Collections;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;

import javax.annotation.Nullable;

/**
 * Simple Voice Chat implementation isolated from base mod classes:
 * - Decodes MicrophonePacketEvent Opus packets per player into VoiceUtteranceBuffer -> /voice/input
 * - Plays Bog A PCM replies via StaticAudioChannel + "skuf_boga" volume category + echo suppression
 */
public final class SvcVoiceBridgeImpl {

    private static final class PlayerMicState {

        final OpusDecoder decoder;
        final VoiceUtteranceBuffer buffer;
        volatile ServerPlayer lastPlayer;

        PlayerMicState(OpusDecoder decoder, ServerPlayer player) {
            this.decoder = decoder;
            this.buffer = new VoiceUtteranceBuffer();
            this.lastPlayer = player;
        }
    }

    private static final Map<UUID, PlayerMicState> MIC_STATES = new ConcurrentHashMap<>();
    private static final ScheduledExecutorService SWEEP_EXEC = Executors.newSingleThreadScheduledExecutor(r -> {
        Thread t = new Thread(r, "skuf-svc-mic-sweep");
        t.setDaemon(true);
        return t;
    });
    @Nullable
    private static volatile ScheduledFuture<?> sweepTask;
    @Nullable
    private static volatile SvcVoiceBridge.MicInterceptor micInterceptor;

    private SvcVoiceBridgeImpl() {}

    public static void setMicInterceptor(@Nullable SvcVoiceBridge.MicInterceptor interceptor) {
        micInterceptor = interceptor;
    }

    public static boolean isPlayerConnected(UUID playerUuid) {
        VoicechatServerApi api = SkufVoicechatPlugin.getServerApi();
        if (api == null || playerUuid == null) {
            return false;
        }
        VoicechatConnection conn = api.getConnectionOf(playerUuid);
        return conn != null && conn.isInstalled() && conn.isConnected();
    }

    @Nullable
    public static SvcVoiceBridge.PhoneAudioChannel openPhoneChannel(ServerPlayer listener) {
        VoicechatServerApi api = SkufVoicechatPlugin.getServerApi();
        if (api == null || listener == null || listener.hasDisconnected()) {
            return null;
        }
        VoicechatConnection conn = api.getConnectionOf(listener.getUUID());
        if (conn == null || !conn.isInstalled() || !conn.isConnected()) {
            return null;
        }
        StaticAudioChannel staticChannel = api.createStaticAudioChannel(UUID.randomUUID());
        if (staticChannel == null) {
            return null;
        }
        staticChannel.setCategory(SkufVoicechatPlugin.PHONE_CATEGORY_ID);
        staticChannel.addTarget(conn);
        return new SvcPhoneAudioChannel(api, staticChannel, api.createEncoder());
    }

    private static final class SvcPhoneAudioChannel implements SvcVoiceBridge.PhoneAudioChannel {

        private static final float SPEAKER_DISTANCE = 14.0F;

        private final VoicechatServerApi api;
        private final StaticAudioChannel staticChannel;
        private final OpusEncoder encoder;
        @Nullable
        private LocationalAudioChannel locationalChannel;
        @Nullable
        private net.minecraft.server.level.ServerLevel locationalLevel;
        private boolean closed;

        SvcPhoneAudioChannel(VoicechatServerApi api, StaticAudioChannel staticChannel, OpusEncoder encoder) {
            this.api = api;
            this.staticChannel = staticChannel;
            this.encoder = encoder;
        }

        @Override
        public synchronized void sendPcm48k(short[] pcm48k, boolean speakerphone, ServerPlayer listener) {
            if (closed || pcm48k == null || pcm48k.length == 0 || listener == null || listener.hasDisconnected()) {
                return;
            }
            byte[] encoded;
            try {
                encoded = encoder.encode(pcm48k);
            } catch (Exception e) {
                return;
            }
            if (encoded == null || encoded.length == 0) {
                return;
            }
            if (speakerphone) {
                net.minecraft.server.level.ServerLevel level = listener.serverLevel();
                var pos = api.createPosition(listener.getX(), listener.getEyeY(), listener.getZ());
                if (locationalChannel == null || locationalLevel != level) {
                    locationalChannel = api.createLocationalAudioChannel(UUID.randomUUID(),
                            api.fromServerLevel(level), pos);
                    locationalLevel = level;
                    if (locationalChannel != null) {
                        locationalChannel.setCategory(SkufVoicechatPlugin.PHONE_CATEGORY_ID);
                        locationalChannel.setDistance(SPEAKER_DISTANCE);
                    }
                } else {
                    locationalChannel.updateLocation(pos);
                }
                if (locationalChannel != null) {
                    locationalChannel.send(encoded);
                    return;
                }
            }
            staticChannel.send(encoded);
        }

        @Override
        public synchronized void close() {
            if (closed) {
                return;
            }
            closed = true;
            try {
                encoder.close();
            } catch (Exception ignored) {}
            locationalChannel = null;
            locationalLevel = null;
        }
    }

    public static boolean isActive() {
        return SkufVoicechatPlugin.getServerApi() != null;
    }

    static synchronized void startSweepLoop() {
        stopSweepLoop();
        sweepTask = SWEEP_EXEC.scheduleAtFixedRate(SvcVoiceBridgeImpl::sweepSilentBuffers, 100L, 100L,
                TimeUnit.MILLISECONDS);
    }

    private static synchronized void stopSweepLoop() {
        ScheduledFuture<?> task = sweepTask;
        sweepTask = null;
        if (task != null) {
            task.cancel(false);
        }
    }

    public static void onMicrophonePacket(MicrophonePacketEvent event) {
        if (!ObserverConfig.ENABLED.get() && micInterceptor == null) {
            return;
        }
        VoicechatConnection conn = event.getSenderConnection();
        if (conn == null || conn.getPlayer() == null) {
            return;
        }
        Object rawPlayer = conn.getPlayer().getPlayer();
        if (!(rawPlayer instanceof ServerPlayer player) || player.hasDisconnected()) {
            return;
        }
        UUID uuid = player.getUUID();
        VoicechatServerApi api = event.getVoicechat();
        byte[] opus = event.getPacket().getOpusEncodedData();
        SvcVoiceBridge.MicInterceptor interceptor = micInterceptor;
        short[] preDecoded48k = null;

        if (interceptor != null) {
            if (opus == null || opus.length == 0) {
                PlayerMicState existing = MIC_STATES.get(uuid);
                if (existing != null) {
                    try {
                        existing.decoder.resetState();
                    } catch (Exception ignored) {}
                }
                if (interceptor.onMicFrame(player, null, true)) {
                    return;
                }
            } else {
                PlayerMicState state = MIC_STATES.computeIfAbsent(uuid,
                        id -> new PlayerMicState(api.createDecoder(), player));
                state.lastPlayer = player;
                preDecoded48k = state.decoder.decode(opus);
                if (preDecoded48k != null && preDecoded48k.length > 0 &&
                        interceptor.onMicFrame(player, preDecoded48k, false)) {
                    return;
                }
            }
        }

        if (!ObserverConfig.ENABLED.get() || !ObserverConfig.SVC_VOICE_INPUT_ENABLED.get()) {
            return;
        }
        VoiceMicManager.MicMode mode = VoiceMicManager.getMode(uuid);
        if (mode == VoiceMicManager.MicMode.OFF) {
            return;
        }
        boolean inCall = VoiceCallManager.isPlayerInActiveCall(uuid);
        long nowMs = System.currentTimeMillis();
        if (!inCall && VoiceMicManager.isEchoMuted(uuid, nowMs)) {
            return;
        }

        PlayerMicState state = MIC_STATES.computeIfAbsent(uuid, id -> {
            OpusDecoder dec = api.createDecoder();
            return new PlayerMicState(dec, player);
        });
        state.lastPlayer = player;

        if (opus == null || opus.length == 0) {
            try {
                state.decoder.resetState();
            } catch (Exception ignored) {}
            if (inCall) {
                VoiceCallManager.onAudioEnd(player);
                return;
            }
            VoiceUtteranceBuffer.Utterance utt = state.buffer.flushIfReady();
            if (utt != null) {
                dispatchUtterance(player, utt, mode);
            }
            return;
        }

        short[] pcm48k = preDecoded48k != null ? preDecoded48k : state.decoder.decode(opus);
        if (pcm48k == null || pcm48k.length == 0) {
            return;
        }
        if (inCall) {
            short[] pcm16k = VoicePcmCodec.downsample48kTo16k(pcm48k);
            VoiceCallManager.onAudioFrame(player, pcm16k);
            return;
        }
        boolean whispering = event.getPacket().isWhispering();
        VoiceUtteranceBuffer.Utterance utt = state.buffer.append48k(pcm48k, whispering, nowMs);
        if (utt != null) {
            dispatchUtterance(player, utt, mode);
        }
    }

    private static void sweepSilentBuffers() {
        long nowMs = System.currentTimeMillis();
        for (Map.Entry<UUID, PlayerMicState> entry : MIC_STATES.entrySet()) {
            PlayerMicState state = entry.getValue();
            VoiceUtteranceBuffer.Utterance utt = state.buffer.flushIfSilent(nowMs);
            if (utt != null) {
                ServerPlayer player = state.lastPlayer;
                if (player != null && !player.hasDisconnected()) {
                    VoiceMicManager.MicMode mode = VoiceMicManager.getMode(entry.getKey());
                    if (mode != VoiceMicManager.MicMode.OFF) {
                        dispatchUtterance(player, utt, mode);
                    }
                }
            }
        }
    }

    private static void dispatchUtterance(
                                          ServerPlayer player,
                                          VoiceUtteranceBuffer.Utterance utt,
                                          VoiceMicManager.MicMode mode) {
        MinecraftServer server = player.getServer();
        if (server == null || !server.isRunning()) {
            return;
        }
        ObserverHttpClient.sendVoiceInputAsync(server, player, utt.wavBytes(), utt.whispering(), mode);
    }

    public static Set<UUID> playToAll(MinecraftServer server, byte[] pcmBytes, int sampleRate) {
        VoicechatServerApi api = SkufVoicechatPlugin.getServerApi();
        if (api == null || server == null || pcmBytes == null || pcmBytes.length < 2) {
            return Collections.emptySet();
        }
        short[] pcm48k = VoicePcmCodec.toSvc48kPadded(pcmBytes, sampleRate);
        if (pcm48k.length == 0) {
            return Collections.emptySet();
        }

        StaticAudioChannel channel = api.createStaticAudioChannel(UUID.randomUUID());
        if (channel == null) {
            return Collections.emptySet();
        }
        channel.setCategory(SkufVoicechatPlugin.CATEGORY_ID);

        Set<UUID> delivered = new HashSet<>();
        long durationMs = VoicePcmCodec.estimateDurationMs(pcmBytes.length, sampleRate);
        for (ServerPlayer player : server.getPlayerList().getPlayers()) {
            VoicechatConnection conn = api.getConnectionOf(player.getUUID());
            if (conn != null && conn.isInstalled() && conn.isConnected()) {
                channel.addTarget(conn);
                UUID id = player.getUUID();
                delivered.add(id);
                VoiceMicManager.muteEchoFor(id, durationMs);
            }
        }
        if (delivered.isEmpty()) {
            return Collections.emptySet();
        }

        AudioPlayer player = api.createAudioPlayer(channel, api.createEncoder(), pcm48k);
        player.startPlaying();
        if (VoiceDevTap.isEnabled()) {
            VoiceDevTap.recordPcm(pcmBytes, sampleRate, System.currentTimeMillis(), "boga", "svc_broadcast",
                    "broadcast");
        }
        SkufAddon.LOGGER.info(
                "[SVC] StaticAudioChannel broadcast: {} targets, {}ms ({} samples @ 48kHz)",
                delivered.size(),
                durationMs,
                pcm48k.length);
        return delivered;
    }

    public static boolean playToPlayer(ServerPlayer target, byte[] pcmBytes, int sampleRate) {
        VoicechatServerApi api = SkufVoicechatPlugin.getServerApi();
        if (api == null || target == null || target.hasDisconnected() || pcmBytes == null || pcmBytes.length < 2) {
            return false;
        }
        VoicechatConnection conn = api.getConnectionOf(target.getUUID());
        if (conn == null || !conn.isInstalled() || !conn.isConnected()) {
            return false;
        }
        short[] pcm48k = VoicePcmCodec.toSvc48kPadded(pcmBytes, sampleRate);
        if (pcm48k.length == 0) {
            return false;
        }
        StaticAudioChannel channel = api.createStaticAudioChannel(UUID.randomUUID());
        if (channel == null) {
            return false;
        }
        channel.setCategory(SkufVoicechatPlugin.CATEGORY_ID);
        channel.addTarget(conn);

        long durationMs = VoicePcmCodec.estimateDurationMs(pcmBytes.length, sampleRate);
        VoiceMicManager.muteEchoFor(target.getUUID(), durationMs);

        AudioPlayer player = api.createAudioPlayer(channel, api.createEncoder(), pcm48k);
        player.startPlaying();
        if (VoiceDevTap.isEnabled()) {
            VoiceDevTap.recordPcm(pcmBytes, sampleRate, System.currentTimeMillis(), "boga", "svc_dm", "dm");
        }
        SkufAddon.LOGGER.info(
                "[SVC] StaticAudioChannel DM -> {}: {}ms ({} samples @ 48kHz)",
                target.getGameProfile().getName(),
                durationMs,
                pcm48k.length);
        return true;
    }

    @Nullable
    public static SvcVoiceBridge.StreamHandle openBroadcastStream(MinecraftServer server) {
        VoicechatServerApi api = SkufVoicechatPlugin.getServerApi();
        if (api == null || server == null) {
            return null;
        }
        StaticAudioChannel channel = api.createStaticAudioChannel(UUID.randomUUID());
        if (channel == null) {
            return null;
        }
        channel.setCategory(SkufVoicechatPlugin.CATEGORY_ID);
        Set<UUID> delivered = new HashSet<>();
        for (ServerPlayer player : server.getPlayerList().getPlayers()) {
            VoicechatConnection conn = api.getConnectionOf(player.getUUID());
            if (conn != null && conn.isInstalled() && conn.isConnected()) {
                channel.addTarget(conn);
                delivered.add(player.getUUID());
            }
        }
        if (delivered.isEmpty()) {
            return null;
        }
        return new SvcStreamHandle(api, channel, delivered, true, VoicePcmStreamBuffer.DEFAULT_IDLE_ABORT_MS,
                "svc_stream_broadcast");
    }

    @Nullable
    public static SvcVoiceBridge.StreamHandle openPrivateStream(ServerPlayer target) {
        VoicechatServerApi api = SkufVoicechatPlugin.getServerApi();
        if (api == null || target == null || target.hasDisconnected()) {
            return null;
        }
        VoicechatConnection conn = api.getConnectionOf(target.getUUID());
        if (conn == null || !conn.isInstalled() || !conn.isConnected()) {
            return null;
        }
        StaticAudioChannel channel = api.createStaticAudioChannel(UUID.randomUUID());
        if (channel == null) {
            return null;
        }
        channel.setCategory(SkufVoicechatPlugin.CATEGORY_ID);
        channel.addTarget(conn);
        return new SvcStreamHandle(api, channel, Collections.singleton(target.getUUID()), true,
                VoicePcmStreamBuffer.DEFAULT_IDLE_ABORT_MS, "svc_stream_dm");
    }

    @Nullable
    public static SvcVoiceBridge.StreamHandle openCallStream(
                                                             MinecraftServer server,
                                                             @Nullable ServerPlayer privateTarget) {
        VoicechatServerApi api = SkufVoicechatPlugin.getServerApi();
        if (api == null || server == null) {
            return null;
        }
        StaticAudioChannel channel = api.createStaticAudioChannel(UUID.randomUUID());
        if (channel == null) {
            return null;
        }
        channel.setCategory(SkufVoicechatPlugin.CATEGORY_ID);
        Set<UUID> delivered = new HashSet<>();
        if (privateTarget != null) {
            VoicechatConnection conn = api.getConnectionOf(privateTarget.getUUID());
            if (conn != null && conn.isInstalled() && conn.isConnected()) {
                channel.addTarget(conn);
                delivered.add(privateTarget.getUUID());
            }
        } else {
            for (ServerPlayer player : server.getPlayerList().getPlayers()) {
                VoicechatConnection conn = api.getConnectionOf(player.getUUID());
                if (conn != null && conn.isInstalled() && conn.isConnected()) {
                    channel.addTarget(conn);
                    delivered.add(player.getUUID());
                }
            }
        }
        if (delivered.isEmpty()) {
            return null;
        }
        return new SvcStreamHandle(api, channel, delivered, false, 0L, "svc_call");
    }

    private static final class SvcStreamHandle implements SvcVoiceBridge.StreamHandle {

        private static final int MAX_DEV_TAP_BYTES = 2_400_000;

        private final VoicechatServerApi api;
        private final StaticAudioChannel channel;
        private final Set<UUID> delivered;
        private final boolean muteEcho;
        private final VoicePcmStreamBuffer buffer;
        private final String streamTag;
        @Nullable
        private final ByteArrayOutputStream devTapBuf;
        private int devTapSampleRate = 24_000;
        private long devTapStartedAtMs = 0L;
        private volatile boolean started = false;
        @Nullable
        private volatile AudioPlayer audioPlayer;

        SvcStreamHandle(
                        VoicechatServerApi api,
                        StaticAudioChannel channel,
                        Set<UUID> delivered,
                        boolean muteEcho,
                        long idleAbortMs,
                        String streamTag) {
            this.api = api;
            this.channel = channel;
            this.delivered = Collections.unmodifiableSet(new HashSet<>(delivered));
            this.muteEcho = muteEcho;
            this.buffer = new VoicePcmStreamBuffer(18L, idleAbortMs);
            this.streamTag = streamTag;
            this.devTapBuf = VoiceDevTap.isEnabled() ? new ByteArrayOutputStream() : null;
        }

        private void flushDevTap(String reason) {
            if (devTapBuf == null || devTapBuf.size() < 2) {
                return;
            }
            VoiceDevTap.recordPcm(
                    devTapBuf.toByteArray(),
                    devTapSampleRate,
                    devTapStartedAtMs,
                    "boga",
                    streamTag,
                    reason);
            devTapBuf.reset();
            devTapStartedAtMs = 0L;
        }

        @Override
        public synchronized void pushPcm(byte[] pcmBytes, int sampleRate) {
            if (pcmBytes == null || pcmBytes.length < 2) {
                return;
            }
            if (devTapBuf != null && devTapBuf.size() < MAX_DEV_TAP_BYTES) {
                if (devTapBuf.size() == 0) {
                    devTapStartedAtMs = System.currentTimeMillis();
                }
                devTapSampleRate = sampleRate;
                int room = MAX_DEV_TAP_BYTES - devTapBuf.size();
                devTapBuf.write(pcmBytes, 0, Math.min(pcmBytes.length, room));
            }
            if (muteEcho) {
                long chunkMs = VoicePcmCodec.estimateDurationMs(pcmBytes.length, sampleRate);
                for (UUID id : delivered) {
                    VoiceMicManager.muteEchoFor(id, chunkMs);
                }
            }
            buffer.pushPcm(pcmBytes, sampleRate);
            if (!started) {
                started = true;
                AudioPlayer player = api.createAudioPlayer(channel, api.createEncoder(), buffer);
                audioPlayer = player;
                player.startPlaying();
                SkufAddon.LOGGER.info("[SVC] Started streaming StaticAudioChannel ({} targets)", delivered.size());
            }
        }

        @Override
        public synchronized void flushForBargeIn() {
            flushDevTap("barge_in");
            buffer.flushForBargeIn();
        }

        @Override
        public synchronized void markTurnBoundary(String label) {
            flushDevTap(label == null || label.isBlank() ? "turn" : label);
        }

        @Override
        public synchronized void finish() {
            flushDevTap("finish");
            buffer.finish();
        }

        @Override
        public synchronized void abort() {
            flushDevTap("abort");
            buffer.abort();
            AudioPlayer player = audioPlayer;
            if (player != null) {
                player.stopPlaying();
            }
        }

        @Override
        public Set<UUID> deliveredPlayers() {
            return delivered;
        }
    }

    public static void onPlayerLogout(UUID playerUuid) {
        PlayerMicState state = MIC_STATES.remove(playerUuid);
        if (state != null) {
            state.buffer.reset();
            try {
                state.decoder.close();
            } catch (Exception ignored) {}
        }
    }

    public static void shutdown() {
        stopSweepLoop();
        for (PlayerMicState state : MIC_STATES.values()) {
            state.buffer.reset();
            try {
                state.decoder.close();
            } catch (Exception ignored) {}
        }
        MIC_STATES.clear();
    }
}
