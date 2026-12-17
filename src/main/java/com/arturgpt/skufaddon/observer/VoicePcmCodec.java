package com.arturgpt.skufaddon.observer;

import java.nio.ByteBuffer;
import java.nio.ByteOrder;

/**
 * Pure-Java PCM16 DSP helpers bridging Gemini Live (24 kHz output / 16 kHz WAV STT)
 * with Simple Voice Chat (48 kHz mono 960-sample frames).
 */
public final class VoicePcmCodec {

    public static final int SVC_SAMPLE_RATE = 48_000;
    public static final int SVC_FRAME_SAMPLES = 960; // 20 ms @ 48 kHz
    public static final int STT_SAMPLE_RATE = 16_000;

    private VoicePcmCodec() {}

    /** Convert little-endian 16-bit PCM bytes (24 kHz or 48 kHz) into 48 kHz short[] padded to 960-sample frames. */
    public static short[] toSvc48kPadded(byte[] pcmLe, int sampleRate) {
        if (pcmLe == null || pcmLe.length < 2) {
            return new short[0];
        }
        if (sampleRate == SVC_SAMPLE_RATE) {
            return bytesLeToShortsPadded(pcmLe);
        }
        if (sampleRate == 24_000) {
            return upsample24kTo48kPadded(pcmLe);
        }
        // Generic linear resample to 48 kHz
        int inLen = pcmLe.length / 2;
        short[] src = new short[inLen];
        ByteBuffer.wrap(pcmLe).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer().get(src);
        int sr = Math.max(8_000, sampleRate);
        int outLen = Math.max(1, (int) Math.round(inLen * (SVC_SAMPLE_RATE / (double) sr)));
        int paddedLen = ((outLen + SVC_FRAME_SAMPLES - 1) / SVC_FRAME_SAMPLES) * SVC_FRAME_SAMPLES;
        short[] out = new short[paddedLen];
        double ratio = (inLen > 1) ? ((double) (inLen - 1) / Math.max(1, outLen - 1)) : 0.0;
        for (int i = 0; i < outLen; i++) {
            double pos = i * ratio;
            int idx = (int) pos;
            double frac = pos - idx;
            short s0 = src[Math.min(idx, inLen - 1)];
            short s1 = src[Math.min(idx + 1, inLen - 1)];
            out[i] = (short) Math.round(s0 + (s1 - s0) * frac);
        }
        return out;
    }

    public static short[] upsample24kTo48kPadded(byte[] pcm24kLe) {
        if (pcm24kLe == null || pcm24kLe.length < 2) {
            return new short[0];
        }
        int inLen = pcm24kLe.length / 2;
        short[] src = new short[inLen];
        ByteBuffer.wrap(pcm24kLe, 0, inLen * 2).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer().get(src);
        int outLen = inLen * 2;
        int paddedLen = ((outLen + SVC_FRAME_SAMPLES - 1) / SVC_FRAME_SAMPLES) * SVC_FRAME_SAMPLES;
        short[] out = new short[paddedLen];
        for (int i = 0; i < inLen; i++) {
            short s0 = src[i];
            short s1 = (i + 1 < inLen) ? src[i + 1] : s0;
            out[2 * i] = s0;
            out[2 * i + 1] = (short) ((s0 + s1) / 2);
        }
        return out;
    }

    private static short[] bytesLeToShortsPadded(byte[] pcmLe) {
        int inLen = pcmLe.length / 2;
        int paddedLen = ((inLen + SVC_FRAME_SAMPLES - 1) / SVC_FRAME_SAMPLES) * SVC_FRAME_SAMPLES;
        short[] out = new short[paddedLen];
        ByteBuffer.wrap(pcmLe, 0, inLen * 2).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer().get(out, 0, inLen);
        return out;
    }

    /** Downsample 48 kHz mono PCM to 16 kHz (exact 3:1 average box filter). */
    public static short[] downsample48kTo16k(short[] pcm48k) {
        if (pcm48k == null || pcm48k.length < 3) {
            return new short[0];
        }
        int outLen = pcm48k.length / 3;
        short[] out = new short[outLen];
        for (int i = 0; i < outLen; i++) {
            int base = i * 3;
            int sum = pcm48k[base] + pcm48k[base + 1] + pcm48k[base + 2];
            out[i] = (short) (sum / 3);
        }
        return out;
    }

    /** Wrap 16 kHz mono 16-bit PCM into a standard 44-byte RIFF/WAVE container. */
    public static byte[] encodeWav16k(short[] pcm16k) {
        int samples = pcm16k == null ? 0 : pcm16k.length;
        int dataBytes = samples * 2;
        ByteBuffer buf = ByteBuffer.allocate(44 + dataBytes).order(ByteOrder.LITTLE_ENDIAN);
        buf.put((byte) 'R').put((byte) 'I').put((byte) 'F').put((byte) 'F');
        buf.putInt(36 + dataBytes);
        buf.put((byte) 'W').put((byte) 'A').put((byte) 'V').put((byte) 'E');
        buf.put((byte) 'f').put((byte) 'm').put((byte) 't').put((byte) ' ');
        buf.putInt(16); // PCM header size
        buf.putShort((short) 1); // PCM format
        buf.putShort((short) 1); // mono
        buf.putInt(STT_SAMPLE_RATE);
        buf.putInt(STT_SAMPLE_RATE * 2); // byte rate
        buf.putShort((short) 2); // block align
        buf.putShort((short) 16); // bits per sample
        buf.put((byte) 'd').put((byte) 'a').put((byte) 't').put((byte) 'a');
        buf.putInt(dataBytes);
        if (pcm16k != null) {
            for (short s : pcm16k) {
                buf.putShort(s);
            }
        }
        return buf.array();
    }

    public static double computeRmsDbfs(short[] pcm) {
        if (pcm == null || pcm.length == 0) {
            return -120.0;
        }
        double sumSq = 0.0;
        for (short s : pcm) {
            double norm = s / 32768.0;
            sumSq += norm * norm;
        }
        double rms = Math.sqrt(sumSq / pcm.length);
        if (rms <= 1e-6) {
            return -120.0;
        }
        return 20.0 * Math.log10(rms);
    }

    public static long estimateDurationMs(int pcmBytes, int sampleRate) {
        if (pcmBytes <= 0 || sampleRate <= 0) {
            return 0L;
        }
        long samples = pcmBytes / 2L;
        return Math.max(0L, (samples * 1000L) / sampleRate);
    }

    /** Encode mono PCM16 short samples as little-endian bytes for WebSocket streaming. */
    public static byte[] shortsToLeBytes(short[] pcm) {
        if (pcm == null || pcm.length == 0) {
            return new byte[0];
        }
        byte[] out = new byte[pcm.length * 2];
        ByteBuffer.wrap(out).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer().put(pcm);
        return out;
    }
}
