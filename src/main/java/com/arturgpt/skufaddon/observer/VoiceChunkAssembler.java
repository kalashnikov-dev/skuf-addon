package com.arturgpt.skufaddon.observer;

import java.io.ByteArrayOutputStream;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

import javax.annotation.Nullable;

/**
 * Общая (client + server + GameTest) утилита для нарезки, сборки и проверки 16-bit mono PCM звука Бога А.
 * Не импортирует клиентские классы Minecraft/LWJGL.
 */
public final class VoiceChunkAssembler {

    public static final int MAX_CHUNK_BYTES = 24_576;
    public static final int MAX_TOTAL_BYTES = 480_000;
    public static final int MAX_CHUNKS = 20;
    public static final int MIN_SAMPLE_RATE = 8_000;
    public static final int MAX_SAMPLE_RATE = 48_000;
    private static final long UPLOAD_TIMEOUT_MS = 15_000L;

    public enum Status {
        INCOMPLETE,
        COMPLETE,
        REJECTED
    }

    public record AssemblyResult(
                                 Status status,
                                 @Nullable byte[] pcmBytes,
                                 int sampleRate,
                                 int clipId,
                                 @Nullable String rejectReason) {}

    public record PcmStats(double rmsDb, double peakNorm, int durationMs) {}

    private static final class PendingClip {

        final int sampleRate;
        final int total;
        final byte[][] chunks;
        final long startedAtMs;
        int receivedCount;
        int totalBytes;

        PendingClip(int sampleRate, int total, long startedAtMs) {
            this.sampleRate = sampleRate;
            this.total = total;
            this.chunks = new byte[total][];
            this.startedAtMs = startedAtMs;
        }
    }

    private final Map<Integer, PendingClip> clips = new ConcurrentHashMap<>();

    public void reset() {
        clips.clear();
    }

    /** Нарезает чётный 16-bit PCM буфер на чанки <= 24 КБ (каждый чётной длины). */
    public static List<byte[]> splitChunks(@Nullable byte[] pcm) {
        if (pcm == null || pcm.length < 2 || (pcm.length & 1) != 0 || pcm.length > MAX_TOTAL_BYTES) {
            return List.of();
        }
        int step = MAX_CHUNK_BYTES & ~1;
        List<byte[]> out = new ArrayList<>((pcm.length + step - 1) / step);
        for (int off = 0; off < pcm.length; off += step) {
            int end = Math.min(pcm.length, off + step);
            byte[] part = new byte[end - off];
            System.arraycopy(pcm, off, part, 0, part.length);
            out.add(part);
        }
        return out;
    }

    /** Принимает очередной чанк (поддерживает порядок out-of-order) и собирает полный PCM. */
    public synchronized AssemblyResult acceptChunk(
                                                   int clipId,
                                                   int index,
                                                   int total,
                                                   int sampleRate,
                                                   @Nullable byte[] data) {
        if (total < 1 || total > MAX_CHUNKS || index < 0 || index >= total) {
            return rejected(clipId, "invalid_chunk_bounds");
        }
        if (sampleRate < MIN_SAMPLE_RATE || sampleRate > MAX_SAMPLE_RATE) {
            return rejected(clipId, "invalid_sample_rate");
        }
        if (data == null || data.length == 0 || data.length > MAX_CHUNK_BYTES || (data.length & 1) != 0) {
            return rejected(clipId, "invalid_chunk_size");
        }

        long now = System.currentTimeMillis();
        clips.entrySet().removeIf(e -> (now - e.getValue().startedAtMs) > UPLOAD_TIMEOUT_MS);

        PendingClip pending = clips.get(clipId);
        if (pending == null || pending.total != total || pending.sampleRate != sampleRate ||
                (now - pending.startedAtMs) > UPLOAD_TIMEOUT_MS) {
            pending = new PendingClip(sampleRate, total, now);
            clips.put(clipId, pending);
        }

        if (pending.chunks[index] == null) {
            pending.totalBytes += data.length;
            if (pending.totalBytes > MAX_TOTAL_BYTES) {
                clips.remove(clipId);
                return rejected(clipId, "oversized_clip");
            }
            pending.chunks[index] = data;
            pending.receivedCount++;
        }

        if (pending.receivedCount < pending.total) {
            return new AssemblyResult(Status.INCOMPLETE, null, pending.sampleRate, clipId, null);
        }

        clips.remove(clipId);
        ByteArrayOutputStream assembled = new ByteArrayOutputStream(pending.totalBytes);
        for (byte[] chunk : pending.chunks) {
            if (chunk == null) {
                return rejected(clipId, "missing_chunk");
            }
            assembled.writeBytes(chunk);
        }
        byte[] pcm = assembled.toByteArray();
        if (pcm.length < 2 || (pcm.length & 1) != 0) {
            return rejected(clipId, "odd_pcm_length");
        }
        return new AssemblyResult(Status.COMPLETE, pcm, pending.sampleRate, clipId, null);
    }

    private static AssemblyResult rejected(int clipId, String reason) {
        return new AssemblyResult(Status.REJECTED, null, 0, clipId, reason);
    }

    /** Вычисляет RMS в dBFS, пиковую амплитуду [0..1] и длительность (мс) 16-bit LE PCM. */
    public static PcmStats computePcmStats(@Nullable byte[] pcm, int sampleRate) {
        if (pcm == null || pcm.length < 2 || sampleRate <= 0) {
            return new PcmStats(-120.0, 0.0, 0);
        }
        int samples = pcm.length / 2;
        double sumSq = 0.0;
        double peak = 0.0;
        for (int i = 0; i < samples * 2; i += 2) {
            short sample = (short) ((pcm[i] & 0xFF) | (pcm[i + 1] << 8));
            double norm = sample / 32768.0;
            sumSq += norm * norm;
            double abs = Math.abs(norm);
            if (abs > peak) {
                peak = abs;
            }
        }
        double rms = Math.sqrt(sumSq / samples);
        double rmsDb = rms > 1e-6 ? 20.0 * Math.log10(rms) : -120.0;
        int durationMs = (int) Math.round((samples * 1000.0) / sampleRate);
        return new PcmStats(Math.round(rmsDb * 100.0) / 100.0, Math.round(peak * 10000.0) / 10000.0, durationMs);
    }

    /** Упаковывает 16-bit mono LE PCM в стандартный RIFF/WAVE файл. */
    public static byte[] encodeWav(byte[] pcm, int sampleRate) {
        int byteRate = sampleRate * 2;
        int dataLen = pcm != null ? pcm.length : 0;
        ByteBuffer buf = ByteBuffer.allocate(44 + dataLen).order(ByteOrder.LITTLE_ENDIAN);
        buf.put(new byte[] { 'R', 'I', 'F', 'F' });
        buf.putInt(36 + dataLen);
        buf.put(new byte[] { 'W', 'A', 'V', 'E' });
        buf.put(new byte[] { 'f', 'm', 't', ' ' });
        buf.putInt(16);
        buf.putShort((short) 1);
        buf.putShort((short) 1);
        buf.putInt(sampleRate);
        buf.putInt(byteRate);
        buf.putShort((short) 2);
        buf.putShort((short) 16);
        buf.put(new byte[] { 'd', 'a', 't', 'a' });
        buf.putInt(dataLen);
        if (pcm != null && dataLen > 0) {
            buf.put(pcm);
        }
        return buf.array();
    }
}
