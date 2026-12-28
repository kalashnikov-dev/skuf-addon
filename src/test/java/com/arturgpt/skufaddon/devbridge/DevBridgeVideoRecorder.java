package com.arturgpt.skufaddon.devbridge;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.observer.VoiceDevTap;

import net.minecraft.client.Minecraft;

import com.google.gson.JsonObject;
import com.mojang.blaze3d.pipeline.RenderTarget;
import com.mojang.blaze3d.platform.GlStateManager;
import com.mojang.blaze3d.systems.RenderSystem;
import org.lwjgl.opengl.GL11;
import org.lwjgl.opengl.GL15;
import org.lwjgl.opengl.GL21;
import org.lwjgl.opengl.GL30;
import org.lwjgl.opengl.GL32;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

/**
 * Dev-only Forge 1.20.1 async 3-PBO framebuffer recorder piped into local ffmpeg.
 * Lives exclusively in {@code src/test} and is never packaged in release JARs.
 */
final class DevBridgeVideoRecorder {

    private static final int PBO_COUNT = 3;
    private static final int QUEUE_CAPACITY = 8;
    private static final int MAX_STDERR_BYTES = 8192;
    private static final long MAX_DUPLICATE_BURST_SECONDS = 2L;
    private static final DateTimeFormatter TS_FMT = DateTimeFormatter.ofPattern("yyyyMMdd_HHmmss");

    private static final Object STATE_LOCK = new Object();
    private static volatile Session activeSession;
    private static volatile JsonObject lastResult;

    private DevBridgeVideoRecorder() {}

    static boolean isRecording() {
        Session s = activeSession;
        return s != null && s.recording.get();
    }

    static JsonObject start(
                            Minecraft mc,
                            String label,
                            int requestedFps,
                            double requestedScale,
                            int requestedMaxSeconds,
                            boolean muxAudio) {
        synchronized (STATE_LOCK) {
            if (activeSession != null && activeSession.recording.get()) {
                JsonObject err = new JsonObject();
                err.addProperty("ok", false);
                err.addProperty("error", "Recording already active");
                err.addProperty("path", activeSession.finalMp4.toString());
                return err;
            }

            RenderTarget target = mc.getMainRenderTarget();
            int w = target != null ? target.width : 0;
            int h = target != null ? target.height : 0;
            if (w <= 0 || h <= 0) {
                JsonObject err = new JsonObject();
                err.addProperty("ok", false);
                err.addProperty("error", "Invalid main render target dimensions: " + w + "x" + h);
                return err;
            }

            int fps = Math.max(30, Math.min(60, requestedFps <= 0 ? 30 : requestedFps));
            double scale = Math.max(0.25, Math.min(1.0, requestedScale <= 0.0 ? 1.0 : requestedScale));
            int maxSeconds = Math.max(5, Math.min(600, requestedMaxSeconds <= 0 ? 180 : requestedMaxSeconds));

            Path dir = mc.gameDirectory.toPath().resolve("recordings").toAbsolutePath();
            try {
                Files.createDirectories(dir);
            } catch (Exception e) {
                JsonObject err = new JsonObject();
                err.addProperty("ok", false);
                err.addProperty("error", "Failed creating recordings dir: " + e.getMessage());
                return err;
            }

            String safeLabel = sanitizeLabel(label);
            String baseName = "rec_" + TS_FMT.format(LocalDateTime.now()) +
                    (safeLabel.isEmpty() ? "" : "_" + safeLabel);
            Path rawMp4 = dir.resolve(baseName + ".raw.mp4").toAbsolutePath();
            Path finalMp4 = dir.resolve(baseName + ".mp4").toAbsolutePath();

            String ffmpeg = resolveFfmpeg();
            String vf = buildVideoFilter(scale);
            List<String> cmd = List.of(
                    ffmpeg,
                    "-hide_banner",
                    "-loglevel", "error",
                    "-y",
                    "-f", "rawvideo",
                    "-pixel_format", "rgba",
                    "-video_size", w + "x" + h,
                    "-framerate", String.valueOf(fps),
                    "-i", "pipe:0",
                    "-vf", vf,
                    "-c:v", "libx264",
                    "-preset", "ultrafast",
                    "-crf", "20",
                    "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart",
                    rawMp4.toString());

            Process proc;
            try {
                proc = new ProcessBuilder(cmd).start();
            } catch (Exception e) {
                JsonObject err = new JsonObject();
                err.addProperty("ok", false);
                err.addProperty("error", "Failed starting ffmpeg (" + ffmpeg + "): " + e.getMessage());
                return err;
            }

            Session session = new Session(
                    proc,
                    ffmpeg,
                    rawMp4,
                    finalMp4,
                    w,
                    h,
                    fps,
                    scale,
                    maxSeconds,
                    muxAudio,
                    System.currentTimeMillis());
            session.startThreads();
            activeSession = session;

            SkufAddon.LOGGER.info(
                    "[DevBridgeRecorder] Started recording {}x{} @ {}fps (scale={}, max={}s, mux={}) -> {}",
                    w, h, fps, scale, maxSeconds, muxAudio, finalMp4);

            JsonObject res = new JsonObject();
            res.addProperty("ok", true);
            res.addProperty("recording", true);
            res.addProperty("path", finalMp4.toString());
            res.addProperty("width", w);
            res.addProperty("height", h);
            res.addProperty("fps", fps);
            res.addProperty("scale", scale);
            res.addProperty("max_seconds", maxSeconds);
            res.addProperty("mux_audio", muxAudio);
            res.addProperty("started_at_ms", session.startedAtMs);
            return res;
        }
    }

    static JsonObject stop() {
        Session session;
        synchronized (STATE_LOCK) {
            session = activeSession;
            if (session == null) {
                JsonObject res = lastResult != null ? lastResult.deepCopy() : new JsonObject();
                res.addProperty("ok", lastResult != null);
                if (lastResult == null) {
                    res.addProperty("error", "No active recording");
                }
                res.addProperty("recording", false);
                return res;
            }
            activeSession = null;
        }
        JsonObject finalized = finalizeSession(session, "manual");
        lastResult = finalized;
        return finalized;
    }

    static void stopIfRecording() {
        Session session;
        synchronized (STATE_LOCK) {
            session = activeSession;
            if (session == null) {
                return;
            }
            activeSession = null;
        }
        lastResult = finalizeSession(session, "shutdown");
    }

    static JsonObject status() {
        Session s = activeSession;
        if (s == null) {
            JsonObject out = new JsonObject();
            out.addProperty("ok", true);
            out.addProperty("recording", false);
            if (lastResult != null && lastResult.has("path")) {
                out.addProperty("last_path", lastResult.get("path").getAsString());
            }
            out.addProperty("frames_emitted", lastResult != null && lastResult.has("frames_emitted") ?
                    lastResult.get("frames_emitted").getAsLong() : 0L);
            out.addProperty("frames_dropped", lastResult != null && lastResult.has("frames_dropped") ?
                    lastResult.get("frames_dropped").getAsLong() : 0L);
            out.addProperty("elapsed_ms", lastResult != null && lastResult.has("duration_ms") ?
                    lastResult.get("duration_ms").getAsLong() : 0L);
            out.addProperty("last_error", lastResult != null && lastResult.has("last_error") ?
                    lastResult.get("last_error").getAsString() : "");
            return out;
        }
        JsonObject out = new JsonObject();
        out.addProperty("ok", true);
        out.addProperty("recording", s.recording.get());
        out.addProperty("path", s.finalMp4.toString());
        out.addProperty("frames_emitted", s.framesEmitted.get());
        out.addProperty("frames_dropped", s.framesDropped.get());
        out.addProperty("elapsed_ms", Math.max(0L, System.currentTimeMillis() - s.startedAtMs));
        out.addProperty("width", s.width);
        out.addProperty("height", s.height);
        out.addProperty("fps", s.fps);
        out.addProperty("last_error", s.lastError);
        return out;
    }

    /** Called strictly on the Minecraft render thread (RenderGuiEvent.Post / ScreenEvent.Render.Post / AFTER_LEVEL). */
    static void onRenderFrame(Minecraft mc) {
        Session s = activeSession;
        if (s == null || !s.recording.get()) {
            return;
        }
        long elapsedMs = System.currentTimeMillis() - s.startedAtMs;
        if (elapsedMs >= s.maxSeconds * 1000L) {
            triggerAsyncAutoStop(s, "max_seconds");
            return;
        }
        RenderTarget target = mc.getMainRenderTarget();
        if (target == null || target.width != s.width || target.height != s.height) {
            triggerAsyncAutoStop(s, "resize");
            return;
        }
        if (!s.glInitialized) {
            s.initGl();
        }
        s.pollInFlight(false);

        long nowNanos = System.nanoTime();
        if (s.nextCaptureNanos != 0L && nowNanos < s.nextCaptureNanos) {
            return;
        }

        s.queueReadback(target, nowNanos);

        long intervalNanos = 1_000_000_000L / s.fps;
        if (s.nextCaptureNanos == 0L || nowNanos - s.nextCaptureNanos > intervalNanos * 3L) {
            s.nextCaptureNanos = nowNanos + intervalNanos;
        } else {
            s.nextCaptureNanos += intervalNanos;
        }
    }

    private static void triggerAsyncAutoStop(Session s, String reason) {
        if (!s.recording.compareAndSet(true, false)) {
            return;
        }
        Thread t = new Thread(() -> {
            synchronized (STATE_LOCK) {
                if (activeSession == s) {
                    activeSession = null;
                }
            }
            lastResult = finalizeSession(s, reason);
        }, "skuf-devbridge-rec-autostop");
        t.setDaemon(true);
        t.start();
    }

    private static JsonObject finalizeSession(Session s, String reason) {
        s.recording.set(false);
        long stopMs = System.currentTimeMillis();

        // Drain in-flight PBOs and delete GL objects on the render thread if client loop is still alive.
        try {
            Minecraft mc = Minecraft.getInstance();
            if (mc != null && mc.isRunning() && !"shutdown".equals(reason)) {
                ClientDevBridge.onClientThread(() -> {
                    s.pollInFlight(true);
                    s.destroyGl();
                    return null;
                });
            }
        } catch (Throwable t) {
            SkufAddon.LOGGER.warn("[DevBridgeRecorder] GL cleanup warning: {}", t.toString());
        }

        s.stopWriterAndWait();

        String muxError = "";
        int muxedClips = 0;
        Path finalPath = s.finalMp4;
        if (s.muxAudio && Files.isRegularFile(s.rawMp4)) {
            List<VoiceDevTap.ClipRecord> clips = VoiceDevTap.getClipsBetween(s.startedAtMs - 500L, stopMs);
            List<VoiceDevTap.ClipRecord> existing = new ArrayList<>();
            for (VoiceDevTap.ClipRecord c : clips) {
                if (c.wavPath() != null && Files.isRegularFile(Path.of(c.wavPath()))) {
                    existing.add(c);
                }
            }
            if (!existing.isEmpty()) {
                muxError = muxAudioTimeline(s.ffmpeg, s.rawMp4, s.finalMp4, existing, s.startedAtMs);
                if (muxError.isEmpty()) {
                    muxedClips = existing.size();
                    try {
                        Files.deleteIfExists(s.rawMp4);
                    } catch (Exception ignored) {}
                }
            }
        }
        if (!Files.isRegularFile(finalPath) && Files.isRegularFile(s.rawMp4)) {
            try {
                Files.move(s.rawMp4, finalPath, StandardCopyOption.REPLACE_EXISTING);
            } catch (Exception e) {
                finalPath = s.rawMp4;
                if (muxError.isEmpty()) {
                    muxError = "move_failed:" + e.getMessage();
                }
            }
        }

        long durationMs = Math.max(0L, stopMs - s.startedAtMs);
        long bytes = 0L;
        try {
            if (Files.isRegularFile(finalPath)) {
                bytes = Files.size(finalPath);
            }
        } catch (Exception ignored) {}

        SkufAddon.LOGGER.info(
                "[DevBridgeRecorder] Stopped ({}) frames={} dropped={} duration={}ms audioClips={} bytes={} path={}",
                reason, s.framesEmitted.get(), s.framesDropped.get(), durationMs, muxedClips, bytes, finalPath);

        JsonObject res = new JsonObject();
        res.addProperty("ok", Files.isRegularFile(finalPath) && bytes > 0L);
        res.addProperty("recording", false);
        res.addProperty("reason", reason);
        res.addProperty("path", finalPath.toString());
        res.addProperty("bytes", bytes);
        res.addProperty("width", s.width);
        res.addProperty("height", s.height);
        res.addProperty("fps", s.fps);
        res.addProperty("frames_emitted", s.framesEmitted.get());
        res.addProperty("frames_dropped", s.framesDropped.get());
        res.addProperty("duration_ms", durationMs);
        res.addProperty("audio_clips_muxed", muxedClips);
        if (!muxError.isEmpty()) {
            res.addProperty("audio_mux_error", muxError);
        }
        String stderr = s.getStderr();
        if (!stderr.isBlank() || !s.lastError.isBlank()) {
            res.addProperty("last_error", s.lastError.isBlank() ? stderr : s.lastError);
        }
        return res;
    }

    private static String muxAudioTimeline(
                                           String ffmpeg,
                                           Path rawMp4,
                                           Path finalMp4,
                                           List<VoiceDevTap.ClipRecord> clips,
                                           long recordStartMs) {
        List<String> cmd = new ArrayList<>();
        cmd.add(ffmpeg);
        cmd.add("-hide_banner");
        cmd.add("-loglevel");
        cmd.add("error");
        cmd.add("-y");
        cmd.add("-i");
        cmd.add(rawMp4.toString());

        StringBuilder filter = new StringBuilder();
        StringBuilder mixInputs = new StringBuilder();
        int idx = 1;
        for (VoiceDevTap.ClipRecord clip : clips) {
            cmd.add("-i");
            cmd.add(clip.wavPath());
            long delayMs = Math.max(0L, clip.startedAtMs() - recordStartMs);
            filter.append('[')
                    .append(idx)
                    .append(":a]aresample=24000,aformat=channel_layouts=mono,adelay=")
                    .append(delayMs)
                    .append('|')
                    .append(delayMs)
                    .append("[a")
                    .append(idx)
                    .append("];");
            mixInputs.append("[a").append(idx).append(']');
            idx++;
        }
        int n = clips.size();
        if (n == 1) {
            filter.append("[a1]anull[aout]");
        } else {
            filter.append(mixInputs)
                    .append("amix=inputs=")
                    .append(n)
                    .append(":duration=longest:dropout_transition=0:normalize=0[aout]");
        }

        cmd.add("-filter_complex");
        cmd.add(filter.toString());
        cmd.add("-map");
        cmd.add("0:v");
        cmd.add("-map");
        cmd.add("[aout]");
        cmd.add("-c:v");
        cmd.add("copy");
        cmd.add("-c:a");
        cmd.add("aac");
        cmd.add("-b:a");
        cmd.add("128k");
        cmd.add("-shortest");
        cmd.add("-movflags");
        cmd.add("+faststart");
        cmd.add(finalMp4.toString());

        try {
            Process p = new ProcessBuilder(cmd).start();
            ByteArrayOutputStream errBuf = new ByteArrayOutputStream();
            Thread errDrain = new Thread(() -> drainStream(p.getErrorStream(), errBuf), "skuf-devbridge-mux-err");
            errDrain.setDaemon(true);
            errDrain.start();
            boolean finished = p.waitFor(30, TimeUnit.SECONDS);
            if (!finished) {
                p.destroyForcibly();
                return "mux_timeout";
            }
            errDrain.join(1000L);
            if (p.exitValue() != 0) {
                return "mux_exit_" + p.exitValue() + ": " + errBuf.toString(StandardCharsets.UTF_8).trim();
            }
            return "";
        } catch (Exception e) {
            return "mux_exception:" + e.getMessage();
        }
    }

    private static String buildVideoFilter(double scale) {
        if (scale >= 0.999) {
            return "vflip,pad=ceil(iw/2)*2:ceil(ih/2)*2";
        }
        String s = String.format(Locale.ROOT, "%.4f", scale);
        return "vflip,scale=trunc(iw*" + s + "/2)*2:trunc(ih*" + s + "/2)*2";
    }

    private static String resolveFfmpeg() {
        String prop = System.getProperty("skufaddon.ffmpegPath", "").trim();
        return prop.isEmpty() ? "ffmpeg" : prop;
    }

    private static String sanitizeLabel(String raw) {
        if (raw == null || raw.isBlank()) {
            return "";
        }
        String cleaned = raw.replaceAll("[^a-zA-Z0-9_-]", "");
        return cleaned.substring(0, Math.min(cleaned.length(), 32));
    }

    private static void drainStream(InputStream in, ByteArrayOutputStream out) {
        byte[] buf = new byte[512];
        try {
            int r;
            while ((r = in.read(buf)) != -1) {
                synchronized (out) {
                    if (out.size() < MAX_STDERR_BYTES) {
                        out.write(buf, 0, Math.min(r, MAX_STDERR_BYTES - out.size()));
                    }
                }
            }
        } catch (Exception ignored) {}
    }

    private record QueuedFrame(byte[] rgba, long captureNanos) {}

    private static final class Slot {

        int pbo;
        long fence;
        long captureNanos;
        boolean inFlight;
    }

    private static final class Session {

        final Process proc;
        final String ffmpeg;
        final Path rawMp4;
        final Path finalMp4;
        final int width;
        final int height;
        final int fps;
        final double scale;
        final int maxSeconds;
        final boolean muxAudio;
        final long startedAtMs;
        final int frameBytes;

        final AtomicBoolean recording = new AtomicBoolean(true);
        final AtomicBoolean writerStop = new AtomicBoolean(false);
        final AtomicLong framesEmitted = new AtomicLong(0L);
        final AtomicLong framesDropped = new AtomicLong(0L);
        final AtomicInteger pendingCount = new AtomicInteger(0);
        final ArrayBlockingQueue<QueuedFrame> queue = new ArrayBlockingQueue<>(QUEUE_CAPACITY);
        final ArrayBlockingQueue<byte[]> bytePool = new ArrayBlockingQueue<>(QUEUE_CAPACITY + 2);
        final ByteArrayOutputStream stderrBuf = new ByteArrayOutputStream();
        final Slot[] slots = new Slot[PBO_COUNT];

        boolean glInitialized = false;
        long nextCaptureNanos = 0L;
        volatile String lastError = "";
        Thread writerThread;
        Thread stderrThread;

        Session(
                Process proc,
                String ffmpeg,
                Path rawMp4,
                Path finalMp4,
                int width,
                int height,
                int fps,
                double scale,
                int maxSeconds,
                boolean muxAudio,
                long startedAtMs) {
            this.proc = proc;
            this.ffmpeg = ffmpeg;
            this.rawMp4 = rawMp4;
            this.finalMp4 = finalMp4;
            this.width = width;
            this.height = height;
            this.fps = fps;
            this.scale = scale;
            this.maxSeconds = maxSeconds;
            this.muxAudio = muxAudio;
            this.startedAtMs = startedAtMs;
            this.frameBytes = width * height * 4;
            for (int i = 0; i < PBO_COUNT; i++) {
                slots[i] = new Slot();
            }
        }

        void startThreads() {
            stderrThread = new Thread(() -> drainStream(proc.getErrorStream(), stderrBuf), "skuf-devbridge-ff-err");
            stderrThread.setDaemon(true);
            stderrThread.start();

            writerThread = new Thread(this::runWriterLoop, "skuf-devbridge-ff-writer");
            writerThread.setDaemon(true);
            writerThread.start();
        }

        void initGl() {
            RenderSystem.assertOnRenderThread();
            for (Slot slot : slots) {
                slot.pbo = GL15.glGenBuffers();
                GL15.glBindBuffer(GL21.GL_PIXEL_PACK_BUFFER, slot.pbo);
                GL15.glBufferData(GL21.GL_PIXEL_PACK_BUFFER, frameBytes, GL15.GL_STREAM_READ);
                GL15.glBindBuffer(GL21.GL_PIXEL_PACK_BUFFER, 0);
                slot.fence = 0L;
                slot.inFlight = false;
            }
            glInitialized = true;
        }

        void destroyGl() {
            if (!glInitialized) {
                return;
            }
            RenderSystem.assertOnRenderThread();
            for (Slot slot : slots) {
                if (slot.fence != 0L) {
                    GL32.glDeleteSync(slot.fence);
                    slot.fence = 0L;
                }
                if (slot.pbo != 0) {
                    GL15.glDeleteBuffers(slot.pbo);
                    slot.pbo = 0;
                }
                slot.inFlight = false;
            }
            glInitialized = false;
        }

        void queueReadback(RenderTarget target, long captureNanos) {
            Slot free = null;
            for (Slot slot : slots) {
                if (!slot.inFlight) {
                    free = slot;
                    break;
                }
            }
            if (free == null) {
                framesDropped.incrementAndGet();
                return;
            }

            int prevFbo = GL11.glGetInteger(GL30.GL_FRAMEBUFFER_BINDING);
            int prevAlign = GL11.glGetInteger(GL11.GL_PACK_ALIGNMENT);
            GL11.glPixelStorei(GL11.GL_PACK_ALIGNMENT, 1);
            try {
                if (prevFbo != target.frameBufferId) {
                    GlStateManager._glBindFramebuffer(GL30.GL_FRAMEBUFFER, target.frameBufferId);
                }
                GL11.glReadBuffer(GL30.GL_COLOR_ATTACHMENT0);
                GL15.glBindBuffer(GL21.GL_PIXEL_PACK_BUFFER, free.pbo);
                GL11.glReadPixels(0, 0, width, height, GL11.GL_RGBA, GL11.GL_UNSIGNED_BYTE, 0L);
                free.fence = GL32.glFenceSync(GL32.GL_SYNC_GPU_COMMANDS_COMPLETE, 0);
                free.captureNanos = captureNanos;
                free.inFlight = true;
            } finally {
                GL15.glBindBuffer(GL21.GL_PIXEL_PACK_BUFFER, 0);
                GL11.glPixelStorei(GL11.GL_PACK_ALIGNMENT, prevAlign);
                GlStateManager._glBindFramebuffer(GL30.GL_FRAMEBUFFER, prevFbo);
            }

            int err = GL11.glGetError();
            if (err != 0) {
                lastError = "glReadPixels_error_" + err;
                if (free.fence != 0L) {
                    GL32.glDeleteSync(free.fence);
                    free.fence = 0L;
                }
                free.inFlight = false;
                triggerAsyncAutoStop(this, "gl_error");
            }
        }

        void pollInFlight(boolean waitAll) {
            if (!glInitialized) {
                return;
            }
            for (Slot slot : slots) {
                if (!slot.inFlight) {
                    continue;
                }
                int status;
                if (slot.fence == 0L) {
                    status = GL32.GL_ALREADY_SIGNALED;
                } else {
                    long timeout = waitAll ? 250_000_000L : 0L;
                    int flags = waitAll ? GL32.GL_SYNC_FLUSH_COMMANDS_BIT : 0;
                    status = GL32.glClientWaitSync(slot.fence, flags, timeout);
                }
                if (status == GL32.GL_ALREADY_SIGNALED || status == GL32.GL_CONDITION_SATISFIED) {
                    if (slot.fence != 0L) {
                        GL32.glDeleteSync(slot.fence);
                        slot.fence = 0L;
                    }
                    readMappedSlot(slot);
                    slot.inFlight = false;
                } else if (status == GL32.GL_WAIT_FAILED || waitAll) {
                    if (slot.fence != 0L) {
                        GL32.glDeleteSync(slot.fence);
                        slot.fence = 0L;
                    }
                    slot.inFlight = false;
                    if (status == GL32.GL_WAIT_FAILED) {
                        lastError = "glClientWaitSync_failed";
                    }
                }
            }
        }

        private void readMappedSlot(Slot slot) {
            GL15.glBindBuffer(GL21.GL_PIXEL_PACK_BUFFER, slot.pbo);
            try {
                ByteBuffer mapped = GL15.glMapBuffer(GL21.GL_PIXEL_PACK_BUFFER, GL15.GL_READ_ONLY);
                if (mapped == null) {
                    lastError = "glMapBuffer_null";
                    framesDropped.incrementAndGet();
                    return;
                }
                try {
                    byte[] copy = bytePool.poll();
                    if (copy == null || copy.length != frameBytes) {
                        copy = new byte[frameBytes];
                    }
                    mapped.position(0);
                    mapped.get(copy, 0, frameBytes);
                    if (!queue.offer(new QueuedFrame(copy, slot.captureNanos))) {
                        framesDropped.incrementAndGet();
                        bytePool.offer(copy);
                    } else {
                        pendingCount.incrementAndGet();
                    }
                } finally {
                    GL15.glUnmapBuffer(GL21.GL_PIXEL_PACK_BUFFER);
                }
            } finally {
                GL15.glBindBuffer(GL21.GL_PIXEL_PACK_BUFFER, 0);
            }
        }

        private void runWriterLoop() {
            long firstFrameNanos = 0L;
            long emitted = 0L;
            long maxBurst = fps * MAX_DUPLICATE_BURST_SECONDS;
            byte[] lastWritten = null;

            try (OutputStream os = proc.getOutputStream()) {
                while (!writerStop.get() || !queue.isEmpty()) {
                    QueuedFrame item = queue.poll(50L, TimeUnit.MILLISECONDS);
                    if (item == null) {
                        continue;
                    }
                    pendingCount.decrementAndGet();
                    if (firstFrameNanos == 0L) {
                        firstFrameNanos = item.captureNanos();
                    }
                    long targetIdx = Math.max(0L, ((item.captureNanos() - firstFrameNanos) * fps) / 1_000_000_000L);
                    if (targetIdx > emitted) {
                        long gap = Math.min(maxBurst, targetIdx - emitted);
                        byte[] fill = lastWritten != null ? lastWritten : item.rgba();
                        for (long g = 0; g < gap; g++) {
                            os.write(fill);
                            emitted++;
                            framesEmitted.incrementAndGet();
                        }
                    }
                    os.write(item.rgba());
                    emitted++;
                    framesEmitted.incrementAndGet();
                    if (lastWritten != null && lastWritten != item.rgba()) {
                        bytePool.offer(lastWritten);
                    }
                    lastWritten = item.rgba();
                }
                os.flush();
            } catch (Exception e) {
                if (lastError.isBlank()) {
                    lastError = "writer:" + e.getMessage();
                }
                SkufAddon.LOGGER.warn("[DevBridgeRecorder] ffmpeg writer stopped: {}", e.toString());
            }
        }

        void stopWriterAndWait() {
            writerStop.set(true);
            try {
                if (writerThread != null) {
                    writerThread.join(10_000L);
                }
            } catch (InterruptedException ignored) {
                Thread.currentThread().interrupt();
            }
            try {
                boolean ok = proc.waitFor(15, TimeUnit.SECONDS);
                if (!ok) {
                    proc.destroyForcibly();
                    lastError = "ffmpeg_encode_timeout";
                } else if (proc.exitValue() != 0 && lastError.isBlank()) {
                    lastError = "ffmpeg_exit_" + proc.exitValue();
                }
            } catch (InterruptedException ignored) {
                Thread.currentThread().interrupt();
                proc.destroyForcibly();
            }
            try {
                if (stderrThread != null) {
                    stderrThread.join(1000L);
                }
            } catch (InterruptedException ignored) {
                Thread.currentThread().interrupt();
            }
        }

        String getStderr() {
            synchronized (stderrBuf) {
                return stderrBuf.toString(StandardCharsets.UTF_8).trim();
            }
        }
    }
}
