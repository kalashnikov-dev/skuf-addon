package com.arturgpt.skufaddon.observer;

import java.util.Arrays;

import javax.annotation.Nullable;

/**
 * Per-player speech utterance accumulator: stores downsampled 16 kHz PCM samples,
 * gates out short clicks and silence, and segments PTT/VAS speech cleanly.
 */
public final class VoiceUtteranceBuffer {

    public static final int MIN_DURATION_MS = 400;
    public static final int MAX_DURATION_MS = 12_000;
    public static final long SILENCE_FLUSH_MS = 1_000L;
    public static final double MIN_RMS_DBFS = -42.0;

    private static final int MIN_SAMPLES_16K = (VoicePcmCodec.STT_SAMPLE_RATE * MIN_DURATION_MS) / 1000;
    private static final int MAX_SAMPLES_16K = (VoicePcmCodec.STT_SAMPLE_RATE * MAX_DURATION_MS) / 1000;

    public record Utterance(byte[] wavBytes, boolean whispering, int durationMs, double peakRmsDbfs) {}

    private short[] samples = new short[MAX_SAMPLES_16K];
    private int count = 0;
    private long lastFrameMs = 0L;
    private double peakRmsDbfs = -120.0;
    private boolean whispering = false;

    @Nullable
    public synchronized Utterance append48k(short[] pcm48k, boolean isWhispering, long nowMs) {
        if (pcm48k == null || pcm48k.length == 0) {
            return null;
        }
        short[] pcm16 = VoicePcmCodec.downsample48kTo16k(pcm48k);
        if (pcm16.length == 0) {
            return null;
        }
        if (count == 0) {
            peakRmsDbfs = -120.0;
            whispering = isWhispering;
        } else {
            whispering = whispering || isWhispering;
        }
        lastFrameMs = nowMs;

        double rms = VoicePcmCodec.computeRmsDbfs(pcm16);
        if (rms > peakRmsDbfs) {
            peakRmsDbfs = rms;
        }

        int copy = Math.min(pcm16.length, MAX_SAMPLES_16K - count);
        if (copy > 0) {
            System.arraycopy(pcm16, 0, samples, count, copy);
            count += copy;
        }
        if (count >= MAX_SAMPLES_16K) {
            return flushIfReady();
        }
        return null;
    }

    @Nullable
    public synchronized Utterance flushIfSilent(long nowMs) {
        if (count == 0) {
            return null;
        }
        if ((nowMs - lastFrameMs) < SILENCE_FLUSH_MS) {
            return null;
        }
        return flushIfReady();
    }

    @Nullable
    public synchronized Utterance flushIfReady() {
        try {
            if (count < MIN_SAMPLES_16K || peakRmsDbfs < MIN_RMS_DBFS) {
                return null;
            }
            short[] exact = Arrays.copyOf(samples, count);
            byte[] wav = VoicePcmCodec.encodeWav16k(exact);
            int durationMs = (count * 1000) / VoicePcmCodec.STT_SAMPLE_RATE;
            return new Utterance(wav, whispering, durationMs, peakRmsDbfs);
        } finally {
            resetLocked();
        }
    }

    public synchronized void reset() {
        resetLocked();
    }

    private void resetLocked() {
        count = 0;
        lastFrameMs = 0L;
        peakRmsDbfs = -120.0;
        whispering = false;
    }
}
