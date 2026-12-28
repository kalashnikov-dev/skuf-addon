package com.arturgpt.skufaddon.client.observer;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.common.data.SkufSounds;
import com.arturgpt.skufaddon.observer.VoiceChunkAssembler;
import com.arturgpt.skufaddon.observer.VoiceDevTap;

import net.minecraft.client.Minecraft;
import net.minecraft.client.resources.sounds.AbstractSoundInstance;
import net.minecraft.client.resources.sounds.Sound;
import net.minecraft.client.resources.sounds.SoundInstance;
import net.minecraft.client.sounds.AudioStream;
import net.minecraft.client.sounds.SoundBufferLibrary;
import net.minecraft.sounds.SoundSource;

import com.google.gson.JsonObject;
import org.lwjgl.openal.AL10;

import java.nio.ByteBuffer;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

import javax.annotation.Nullable;
import javax.sound.sampled.AudioFormat;

/**
 * Клиентский проигрыватель 24 kHz mono PCM голоса Бога А через нативный Forge {@link SoundInstance#getStream}.
 * Громкость регулируется стандартным ползунком «Голос» ({@link SoundSource#VOICE}).
 */
public final class VoiceClient {

    private static final VoiceChunkAssembler ASSEMBLER = new VoiceChunkAssembler();
    private static final AtomicInteger CHUNKS_RECEIVED = new AtomicInteger(0);
    private static final AtomicInteger CLIPS_PLAYED = new AtomicInteger(0);
    private static final AtomicLong BYTES_FED_TO_OPENAL = new AtomicLong(0L);
    private static final AtomicInteger LOCAL_TEST_CLIP_ID = new AtomicInteger(-1);

    private static volatile int activeClipId = 0;
    private static volatile int lastDurationMs = 0;
    private static volatile double lastRmsDb = -120.0;
    private static volatile double lastPeak = 0.0;
    private static volatile String lastWavPath = "";
    private static volatile String lastError = "";
    private static volatile int lastAlErrorCode = 0;
    @Nullable
    private static volatile SoundInstance activeSound = null;

    private VoiceClient() {}

    public static void handleChunk(int clipId, int index, int total, int sampleRate, byte[] data) {
        CHUNKS_RECEIVED.incrementAndGet();
        VoiceChunkAssembler.AssemblyResult res = ASSEMBLER.acceptChunk(clipId, index, total, sampleRate, data);
        if (res.status() == VoiceChunkAssembler.Status.REJECTED) {
            lastError = "rejected:" + res.rejectReason();
            SkufAddon.LOGGER.warn("[VoiceClient] Rejected clip={} chunk={}/{}: {}",
                    clipId, index, total, res.rejectReason());
            return;
        }
        if (res.status() == VoiceChunkAssembler.Status.COMPLETE && res.pcmBytes() != null) {
            playPcm(res.clipId(), res.pcmBytes(), res.sampleRate());
        }
    }

    public static void playPcm(int clipId, byte[] pcm, int sampleRate) {
        Minecraft mc = Minecraft.getInstance();
        VoiceChunkAssembler.PcmStats stats = VoiceChunkAssembler.computePcmStats(pcm, sampleRate);
        activeClipId = clipId;
        lastDurationMs = stats.durationMs();
        lastRmsDb = stats.rmsDb();
        lastPeak = stats.peakNorm();
        lastError = "";

        if (Boolean.getBoolean("skufaddon.devBridge")) {
            try {
                Path wavOut = mc.gameDirectory.toPath().resolve("boga_last_played.wav").toAbsolutePath();
                Files.write(wavOut, VoiceChunkAssembler.encodeWav(pcm, sampleRate));
                lastWavPath = wavOut.toString();
            } catch (Exception e) {
                lastError = "wav_dump:" + e.getMessage();
                SkufAddon.LOGGER.warn("[VoiceClient] Failed writing boga_last_played.wav: {}", e.toString());
            }
            VoiceDevTap.recordPcm(pcm, sampleRate, System.currentTimeMillis(), "boga", "openal", "clip_" + clipId);
        }

        SoundInstance prev = activeSound;
        if (prev != null) {
            try {
                mc.getSoundManager().stop(prev);
            } catch (Exception ignored) {}
        }

        BogaVoiceSoundInstance instance = new BogaVoiceSoundInstance(pcm, sampleRate, BYTES_FED_TO_OPENAL);
        activeSound = instance;
        try {
            mc.getSoundManager().play(instance);
            try {
                lastAlErrorCode = AL10.alGetError();
            } catch (Throwable ignored) {
                lastAlErrorCode = 0;
            }
            CLIPS_PLAYED.incrementAndGet();
            SkufAddon.LOGGER.info(
                    "[VoiceClient] Playing clip={} {}Hz {}ms (rms={}dB, bytes={})",
                    clipId,
                    sampleRate,
                    stats.durationMs(),
                    stats.rmsDb(),
                    pcm.length);
        } catch (Throwable t) {
            lastError = t.getClass().getSimpleName() + ": " + t.getMessage();
            SkufAddon.LOGGER.error("[VoiceClient] Failed to start SoundInstance playback", t);
        }
    }

    /** Детерминированный 440Hz тест через полный цикл чанкинга/сборки/OpenAL для DevBridge. */
    public static void playTestTone() {
        int sampleRate = 24_000;
        int samples = sampleRate / 2;
        byte[] pcm = new byte[samples * 2];
        for (int i = 0; i < samples; i++) {
            double phase = (2.0 * Math.PI * 440.0 * i) / sampleRate;
            short val = (short) Math.round(Math.sin(phase) * (32767.0 * 0.30));
            pcm[i * 2] = (byte) (val & 0xFF);
            pcm[i * 2 + 1] = (byte) ((val >> 8) & 0xFF);
        }
        int clipId = LOCAL_TEST_CLIP_ID.getAndDecrement();
        List<byte[]> chunks = VoiceChunkAssembler.splitChunks(pcm);
        for (int i = 0; i < chunks.size(); i++) {
            handleChunk(clipId, i, chunks.size(), sampleRate, chunks.get(i));
        }
    }

    public static JsonObject getTelemetry() {
        Minecraft mc = Minecraft.getInstance();
        JsonObject out = new JsonObject();
        SoundInstance cur = activeSound;
        boolean isActive = false;
        if (cur != null) {
            try {
                isActive = mc.getSoundManager().isActive(cur);
            } catch (Throwable ignored) {}
        }
        float masterVol = 0.0F;
        float voiceVol = 0.0F;
        if (mc.options != null) {
            masterVol = mc.options.getSoundSourceVolume(SoundSource.MASTER);
            voiceVol = mc.options.getSoundSourceVolume(SoundSource.VOICE);
        }
        out.addProperty("soundManagerActive", isActive);
        out.addProperty("masterVolume", masterVol);
        out.addProperty("voiceVolume", voiceVol);
        out.addProperty("activeClipId", activeClipId);
        out.addProperty("chunksReceived", CHUNKS_RECEIVED.get());
        out.addProperty("clipsPlayed", CLIPS_PLAYED.get());
        out.addProperty("bytesFedToOpenAl", BYTES_FED_TO_OPENAL.get());
        out.addProperty("lastDurationMs", lastDurationMs);
        out.addProperty("lastRmsDb", lastRmsDb);
        out.addProperty("lastPeak", lastPeak);
        out.addProperty("lastWavPath", lastWavPath);
        out.addProperty("lastError", lastError);
        out.addProperty("alErrorCode", lastAlErrorCode);
        return out;
    }

    private static final class BogaVoiceSoundInstance extends AbstractSoundInstance {

        private final byte[] pcm;
        private final int sampleRate;
        private final AtomicLong bytesCounter;

        BogaVoiceSoundInstance(byte[] pcm, int sampleRate, AtomicLong bytesCounter) {
            super(SkufSounds.BOGA_VOICE.get(), SoundSource.VOICE, SoundInstance.createUnseededRandom());
            this.pcm = pcm;
            this.sampleRate = sampleRate;
            this.bytesCounter = bytesCounter;
            this.relative = true;
            this.attenuation = Attenuation.NONE;
            this.looping = false;
            this.volume = 1.0F;
            this.pitch = 1.0F;
        }

        @Override
        public CompletableFuture<AudioStream> getStream(SoundBufferLibrary soundBuffers, Sound sound, boolean looping) {
            return CompletableFuture.completedFuture(new PcmAudioStream(pcm, sampleRate, bytesCounter));
        }
    }

    private static final class PcmAudioStream implements AudioStream {

        private final byte[] pcm;
        private final AudioFormat format;
        private final AtomicLong bytesCounter;
        private int offset = 0;

        PcmAudioStream(byte[] pcm, int sampleRate, AtomicLong bytesCounter) {
            this.pcm = pcm;
            this.format = new AudioFormat(sampleRate, 16, 1, true, false);
            this.bytesCounter = bytesCounter;
        }

        @Override
        public AudioFormat getFormat() {
            return format;
        }

        @Override
        @Nullable
        public ByteBuffer read(int size) {
            if (offset >= pcm.length) {
                return null;
            }
            int len = Math.min(size, pcm.length - offset) & ~1;
            if (len <= 0) {
                offset = pcm.length;
                return null;
            }
            // SoundBuffer -> AL10.alBufferData требует прямой (direct) ByteBuffer.
            ByteBuffer buf = ByteBuffer.allocateDirect(len);
            buf.put(pcm, offset, len);
            buf.flip();
            offset += len;
            bytesCounter.addAndGet(len);
            return buf;
        }

        @Override
        public void close() {}
    }
}
