package com.arturgpt.skufaddon.phone;

/**
 * Lightweight 48 kHz telephone bandpass filter (300 Hz high-pass + 3400 Hz low-pass)
 * with gentle soft-clipping for authentic P2P mobile call audio.
 */
public final class PhoneAudioFilter {

    private static final double SAMPLE_RATE = 48_000.0;
    private static final double HP_CUTOFF_HZ = 300.0;
    private static final double LP_CUTOFF_HZ = 3_400.0;
    private static final double Q = 0.70710678;

    private final double[] hpB = new double[3];
    private final double[] hpA = new double[2];
    private final double[] lpB = new double[3];
    private final double[] lpA = new double[2];

    private double hpX1, hpX2, hpY1, hpY2;
    private double lpX1, lpX2, lpY1, lpY2;

    public PhoneAudioFilter() {
        computeHighPass(HP_CUTOFF_HZ, Q);
        computeLowPass(LP_CUTOFF_HZ, Q);
    }

    private void computeHighPass(double freq, double q) {
        double w0 = 2.0 * Math.PI * freq / SAMPLE_RATE;
        double cos = Math.cos(w0);
        double alpha = Math.sin(w0) / (2.0 * q);
        double a0 = 1.0 + alpha;
        hpB[0] = ((1.0 + cos) * 0.5) / a0;
        hpB[1] = (-(1.0 + cos)) / a0;
        hpB[2] = ((1.0 + cos) * 0.5) / a0;
        hpA[0] = (-2.0 * cos) / a0;
        hpA[1] = (1.0 - alpha) / a0;
    }

    private void computeLowPass(double freq, double q) {
        double w0 = 2.0 * Math.PI * freq / SAMPLE_RATE;
        double cos = Math.cos(w0);
        double alpha = Math.sin(w0) / (2.0 * q);
        double a0 = 1.0 + alpha;
        lpB[0] = ((1.0 - cos) * 0.5) / a0;
        lpB[1] = (1.0 - cos) / a0;
        lpB[2] = ((1.0 - cos) * 0.5) / a0;
        lpA[0] = (-2.0 * cos) / a0;
        lpA[1] = (1.0 - alpha) / a0;
    }

    public synchronized void reset() {
        hpX1 = hpX2 = hpY1 = hpY2 = 0.0;
        lpX1 = lpX2 = lpY1 = lpY2 = 0.0;
    }

    /** Returns a filtered copy of the input 48 kHz mono PCM16 frame. */
    public synchronized short[] process(short[] input) {
        if (input == null || input.length == 0) {
            return new short[0];
        }
        short[] out = new short[input.length];
        for (int i = 0; i < input.length; i++) {
            double x = input[i] / 32768.0;

            double hy = hpB[0] * x + hpB[1] * hpX1 + hpB[2] * hpX2 - hpA[0] * hpY1 - hpA[1] * hpY2;
            hpX2 = hpX1;
            hpX1 = x;
            hpY2 = hpY1;
            hpY1 = hy;

            double ly = lpB[0] * hy + lpB[1] * lpX1 + lpB[2] * lpX2 - lpA[0] * lpY1 - lpA[1] * lpY2;
            lpX2 = lpX1;
            lpX1 = hy;
            lpY2 = lpY1;
            lpY1 = ly;

            // Gentle phone-speaker presence boost + tanh soft clip
            double driven = Math.tanh(ly * 1.15);
            int sample = (int) Math.round(driven * 30_000.0);
            if (sample > Short.MAX_VALUE) sample = Short.MAX_VALUE;
            else if (sample < Short.MIN_VALUE) sample = Short.MIN_VALUE;
            out[i] = (short) sample;
        }
        return out;
    }
}
