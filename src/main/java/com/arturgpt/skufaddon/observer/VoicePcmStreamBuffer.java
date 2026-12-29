package com.arturgpt.skufaddon.observer;

import java.util.Arrays;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.function.Supplier;

import javax.annotation.Nullable;

/**
 * Thread-safe streaming PCM16 FIFO supplying 48 kHz 960-sample frames to Simple Voice Chat AudioPlayer.
 * Supports seamless chunked 24 kHz -> 48 kHz linear upsampling across network chunk boundaries.
 */
public final class VoicePcmStreamBuffer implements Supplier<short[]> {

    private static final long POLL_TIMEOUT_MS = 18L;
    public static final long DEFAULT_IDLE_ABORT_MS = 15_000L;
    private static final short[] SILENCE_FRAME = new short[VoicePcmCodec.SVC_FRAME_SAMPLES];

    private final BlockingQueue<short[]> frames = new LinkedBlockingQueue<>();
    private final short[] partialFrame = new short[VoicePcmCodec.SVC_FRAME_SAMPLES];
    private int partialCount = 0;

    private boolean hasPendingByte = false;
    private byte pendingByte = 0;

    private boolean hasPending24k = false;
    private short pending24k = 0;

    private volatile boolean closed = false;
    private volatile long lastActivityMs = System.currentTimeMillis();
    private final long pollTimeoutMs;
    private final long idleAbortMs;

    public VoicePcmStreamBuffer() {
        this(POLL_TIMEOUT_MS, DEFAULT_IDLE_ABORT_MS);
    }

    VoicePcmStreamBuffer(long pollTimeoutMs) {
        this(pollTimeoutMs, DEFAULT_IDLE_ABORT_MS);
    }

    public VoicePcmStreamBuffer(long pollTimeoutMs, long idleAbortMs) {
        this.pollTimeoutMs = Math.max(1L, pollTimeoutMs);
        this.idleAbortMs = idleAbortMs;
    }

    public synchronized void pushPcm(@Nullable byte[] pcmBytes, int sampleRate) {
        if (closed || pcmBytes == null || pcmBytes.length == 0) {
            return;
        }
        lastActivityMs = System.currentTimeMillis();

        byte[] effective = pcmBytes;
        if (hasPendingByte) {
            effective = new byte[1 + pcmBytes.length];
            effective[0] = pendingByte;
            System.arraycopy(pcmBytes, 0, effective, 1, pcmBytes.length);
            hasPendingByte = false;
        }
        int usableBytes = effective.length & ~1;
        if ((effective.length & 1) != 0) {
            hasPendingByte = true;
            pendingByte = effective[effective.length - 1];
        }
        if (usableBytes < 2) {
            return;
        }

        if (sampleRate == 24_000) {
            push24kLe(effective, usableBytes);
            return;
        }
        if (sampleRate == VoicePcmCodec.SVC_SAMPLE_RATE) {
            int samples = usableBytes / 2;
            for (int i = 0; i < samples; i++) {
                short s = readLeShort(effective, i * 2);
                push48kSample(s);
            }
            return;
        }
        byte[] slice = (usableBytes == effective.length) ? effective : Arrays.copyOf(effective, usableBytes);
        short[] resampled = VoicePcmCodec.toSvc48kPadded(slice, sampleRate);
        for (short s : resampled) {
            push48kSample(s);
        }
    }

    private void push24kLe(byte[] le, int usableBytes) {
        int inLen = usableBytes / 2;
        int start = 0;
        if (hasPending24k && inLen > 0) {
            short first = readLeShort(le, 0);
            push48kSample(pending24k);
            push48kSample((short) ((pending24k + first) / 2));
            hasPending24k = false;
        }
        for (int i = start; i < inLen - 1; i++) {
            short s0 = readLeShort(le, i * 2);
            short s1 = readLeShort(le, (i + 1) * 2);
            push48kSample(s0);
            push48kSample((short) ((s0 + s1) / 2));
        }
        if (inLen > 0) {
            pending24k = readLeShort(le, (inLen - 1) * 2);
            hasPending24k = true;
        }
    }

    private static short readLeShort(byte[] buf, int off) {
        return (short) ((buf[off] & 0xFF) | (buf[off + 1] << 8));
    }

    private void push48kSample(short sample) {
        partialFrame[partialCount++] = sample;
        if (partialCount >= VoicePcmCodec.SVC_FRAME_SAMPLES) {
            frames.offer(Arrays.copyOf(partialFrame, VoicePcmCodec.SVC_FRAME_SAMPLES));
            partialCount = 0;
        }
    }

    public synchronized void finish() {
        if (closed) {
            return;
        }
        lastActivityMs = System.currentTimeMillis();
        if (hasPending24k) {
            push48kSample(pending24k);
            push48kSample(pending24k);
            hasPending24k = false;
        }
        if (partialCount > 0) {
            Arrays.fill(partialFrame, partialCount, VoicePcmCodec.SVC_FRAME_SAMPLES, (short) 0);
            frames.offer(Arrays.copyOf(partialFrame, VoicePcmCodec.SVC_FRAME_SAMPLES));
            partialCount = 0;
        }
        closed = true;
    }

    public synchronized void abort() {
        closed = true;
        frames.clear();
        partialCount = 0;
        hasPending24k = false;
        hasPendingByte = false;
    }

    /** Clears queued audio on barge-in interruption while keeping the call stream open. */
    public synchronized void flushForBargeIn() {
        frames.clear();
        partialCount = 0;
        hasPending24k = false;
        hasPendingByte = false;
        lastActivityMs = System.currentTimeMillis();
    }

    public boolean isClosed() {
        return closed;
    }

    public int queuedFrameCount() {
        return frames.size();
    }

    @Override
    @Nullable
    public short[] get() {
        short[] frame = frames.poll();
        if (frame != null) {
            return frame;
        }
        if (closed) {
            return null;
        }
        try {
            frame = frames.poll(pollTimeoutMs, TimeUnit.MILLISECONDS);
            if (frame != null) {
                return frame;
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return null;
        }
        if (closed || (idleAbortMs > 0L && (System.currentTimeMillis() - lastActivityMs) > idleAbortMs)) {
            closed = true;
            return null;
        }
        return SILENCE_FRAME;
    }
}
