package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;

import java.nio.file.DirectoryStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * Dev-only ring buffer capturing outgoing Bog A audio (SVC + OpenAL + /boga call)
 * and player injected WAVs for automated voice inspection and video timeline muxing.
 * Strictly inert unless {@code -Dskufaddon.devBridge=true} is set.
 */
public final class VoiceDevTap {

    public static final int MAX_CLIPS = 50;

    public record ClipRecord(
                             int id,
                             long startedAtMs,
                             long recordedAtMs,
                             int durationMs,
                             int sampleRate,
                             double rmsDb,
                             String role,
                             String transport,
                             String label,
                             String wavPath) {}

    private static final Object LOCK = new Object();
    private static final AtomicInteger NEXT_ID = new AtomicInteger(1);
    private static final Deque<ClipRecord> CLIPS = new ArrayDeque<>();
    private static volatile Path baseDir = Path.of("devbridge_audio").toAbsolutePath();

    private VoiceDevTap() {}

    public static boolean isEnabled() {
        return Boolean.getBoolean("skufaddon.devBridge");
    }

    public static void setBaseDir(Path dir) {
        if (dir != null) {
            baseDir = dir.toAbsolutePath();
        }
    }

    public static Path getBaseDir() {
        return baseDir;
    }

    public static int latestClipId() {
        synchronized (LOCK) {
            return CLIPS.isEmpty() ? 0 : CLIPS.peekLast().id();
        }
    }

    /** Records raw 16-bit mono LE PCM bytes as a numbered WAV inside devbridge_audio/. */
    public static ClipRecord recordPcm(
                                       byte[] pcm,
                                       int sampleRate,
                                       long startedAtMs,
                                       String role,
                                       String transport,
                                       String label) {
        if (!isEnabled() || pcm == null || pcm.length < 2 || sampleRate <= 0) {
            return null;
        }
        try {
            Path dir = baseDir;
            Files.createDirectories(dir);
            int id = NEXT_ID.getAndIncrement();
            long now = System.currentTimeMillis();
            long start = startedAtMs > 0 ? startedAtMs : now;
            String safeRole = sanitize(role, "boga");
            String safeTransport = sanitize(transport, "unknown");
            String fileName = String.format(Locale.ROOT, "clip_%04d_%s_%s_%d.wav", id, safeRole, safeTransport, now);
            Path out = dir.resolve(fileName).toAbsolutePath();
            byte[] wav = VoiceChunkAssembler.encodeWav(pcm, sampleRate);
            Files.write(out, wav);
            VoiceChunkAssembler.PcmStats stats = VoiceChunkAssembler.computePcmStats(pcm, sampleRate);
            ClipRecord rec = new ClipRecord(
                    id,
                    start,
                    now,
                    stats.durationMs(),
                    sampleRate,
                    stats.rmsDb(),
                    safeRole,
                    safeTransport,
                    label == null ? "" : label,
                    out.toString());
            append(rec);
            return rec;
        } catch (Exception e) {
            SkufAddon.LOGGER.warn("[VoiceDevTap] Failed recording PCM clip: {}", e.toString());
            return null;
        }
    }

    /** Copies an injected player WAV file into devbridge_audio/ so timeline muxing has a stable copy. */
    public static ClipRecord recordWavFile(
                                           Path sourceWav,
                                           long startedAtMs,
                                           String role,
                                           String transport,
                                           String label) {
        if (!isEnabled() || sourceWav == null || !Files.isRegularFile(sourceWav)) {
            return null;
        }
        try {
            Path dir = baseDir;
            Files.createDirectories(dir);
            int id = NEXT_ID.getAndIncrement();
            long now = System.currentTimeMillis();
            long start = startedAtMs > 0 ? startedAtMs : now;
            String safeRole = sanitize(role, "player");
            String safeTransport = sanitize(transport, "wav");
            String fileName = String.format(Locale.ROOT, "clip_%04d_%s_%s_%d.wav", id, safeRole, safeTransport, now);
            Path out = dir.resolve(fileName).toAbsolutePath();
            Files.copy(sourceWav, out, StandardCopyOption.REPLACE_EXISTING);

            WavMeta meta = inspectWav(Files.readAllBytes(out));
            ClipRecord rec = new ClipRecord(
                    id,
                    start,
                    now,
                    meta.durationMs(),
                    meta.sampleRate(),
                    meta.rmsDb(),
                    safeRole,
                    safeTransport,
                    label == null ? "" : label,
                    out.toString());
            append(rec);
            return rec;
        } catch (Exception e) {
            SkufAddon.LOGGER.warn("[VoiceDevTap] Failed recording WAV file {}: {}", sourceWav, e.toString());
            return null;
        }
    }

    public static List<ClipRecord> getClipsSince(int sinceId) {
        synchronized (LOCK) {
            List<ClipRecord> out = new ArrayList<>();
            for (ClipRecord rec : CLIPS) {
                if (rec.id() > sinceId) {
                    out.add(rec);
                }
            }
            return out;
        }
    }

    public static List<ClipRecord> getClipsBetween(long startMs, long endMs) {
        synchronized (LOCK) {
            List<ClipRecord> out = new ArrayList<>();
            for (ClipRecord rec : CLIPS) {
                if (rec.startedAtMs() >= startMs && rec.startedAtMs() <= endMs) {
                    out.add(rec);
                }
            }
            return out;
        }
    }

    public static int clear() {
        int removed;
        synchronized (LOCK) {
            removed = CLIPS.size();
            for (ClipRecord rec : CLIPS) {
                deleteQuietly(rec.wavPath());
            }
            CLIPS.clear();
        }
        Path dir = baseDir;
        if (Files.isDirectory(dir)) {
            try (DirectoryStream<Path> ds = Files.newDirectoryStream(dir, "*.wav")) {
                for (Path p : ds) {
                    try {
                        Files.deleteIfExists(p);
                    } catch (Exception ignored) {}
                }
            } catch (Exception ignored) {}
        }
        return removed;
    }

    private static void append(ClipRecord rec) {
        String evictedPath = null;
        synchronized (LOCK) {
            CLIPS.addLast(rec);
            while (CLIPS.size() > MAX_CLIPS) {
                ClipRecord old = CLIPS.removeFirst();
                evictedPath = old.wavPath();
                deleteQuietly(evictedPath);
            }
        }
    }

    private static void deleteQuietly(String path) {
        if (path == null || path.isBlank()) {
            return;
        }
        try {
            Files.deleteIfExists(Path.of(path));
        } catch (Exception ignored) {}
    }

    private static String sanitize(String raw, String fallback) {
        if (raw == null || raw.isBlank()) {
            return fallback;
        }
        String cleaned = raw.replaceAll("[^a-zA-Z0-9_-]", "");
        return cleaned.isEmpty() ? fallback : cleaned.substring(0, Math.min(cleaned.length(), 24));
    }

    private record WavMeta(int sampleRate, int durationMs, double rmsDb) {}

    private static WavMeta inspectWav(byte[] wav) {
        if (wav.length < 44 || wav[0] != 'R' || wav[1] != 'I' || wav[2] != 'F' || wav[3] != 'F') {
            return new WavMeta(16_000, 0, -120.0);
        }
        int channels = 1;
        int sampleRate = 16_000;
        int bitsPerSample = 16;
        int dataOffset = -1;
        int dataSize = 0;

        int pos = 12;
        while (pos + 8 <= wav.length) {
            String chunkId = new String(wav, pos, 4, java.nio.charset.StandardCharsets.US_ASCII);
            int size = readLeInt(wav, pos + 4);
            if (size < 0 || pos + 8 + size > wav.length) {
                break;
            }
            if ("fmt ".equals(chunkId) && size >= 16) {
                channels = Math.max(1, readLeShort(wav, pos + 10));
                sampleRate = Math.max(1, readLeInt(wav, pos + 12));
                bitsPerSample = Math.max(8, readLeShort(wav, pos + 22));
            } else if ("data".equals(chunkId)) {
                dataOffset = pos + 8;
                dataSize = size;
                break;
            }
            pos += 8 + size + (size & 1);
        }

        int bytesPerFrame = Math.max(1, channels * (bitsPerSample / 8));
        int frames = dataSize / bytesPerFrame;
        int durationMs = (int) Math.round((frames * 1000.0) / sampleRate);
        double rmsDb = -120.0;
        if (dataOffset >= 0 && bitsPerSample == 16 && channels == 1 && dataSize >= 2) {
            byte[] pcm = java.util.Arrays.copyOfRange(wav, dataOffset, Math.min(wav.length, dataOffset + dataSize));
            rmsDb = VoiceChunkAssembler.computePcmStats(pcm, sampleRate).rmsDb();
        }
        return new WavMeta(sampleRate, durationMs, rmsDb);
    }

    private static int readLeShort(byte[] b, int off) {
        return (b[off] & 0xFF) | ((b[off + 1] & 0xFF) << 8);
    }

    private static int readLeInt(byte[] b, int off) {
        return (b[off] & 0xFF) |
                ((b[off + 1] & 0xFF) << 8) |
                ((b[off + 2] & 0xFF) << 16) |
                ((b[off + 3] & 0xFF) << 24);
    }
}
