package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;

import java.util.Arrays;
import java.util.List;

@PrefixGameTestTemplate(false)
@GameTestHolder(SkufAddon.MOD_ID)
public final class VoiceChunkAssemblerGameTest {

    private VoiceChunkAssemblerGameTest() {}

    @GameTest(template = "empty_5x5", timeoutTicks = 60)
    public static void voiceChunkSplittingOutOfOrderAssemblyAndWavStats(GameTestHelper helper) {
        // 1. Generate 1.5s 440Hz sine @ 24kHz mono (72,000 bytes -> 3 chunks of <=24KB)
        int sampleRate = 24_000;
        int samples = 36_000;
        byte[] pcm = new byte[samples * 2];
        for (int i = 0; i < samples; i++) {
            short val = (short) Math.round(Math.sin(2.0 * Math.PI * 440.0 * i / sampleRate) * 16_000.0);
            pcm[i * 2] = (byte) (val & 0xFF);
            pcm[i * 2 + 1] = (byte) ((val >> 8) & 0xFF);
        }

        List<byte[]> chunks = VoiceChunkAssembler.splitChunks(pcm);
        if (chunks.size() != 3) {
            helper.fail("Expected 3 chunks for 72KB PCM, got: " + chunks.size());
            return;
        }

        // 2. Reassemble out of order (2 -> 0 -> 1)
        VoiceChunkAssembler assembler = new VoiceChunkAssembler();
        var r2 = assembler.acceptChunk(42, 2, 3, sampleRate, chunks.get(2));
        var r0 = assembler.acceptChunk(42, 0, 3, sampleRate, chunks.get(0));
        var r1 = assembler.acceptChunk(42, 1, 3, sampleRate, chunks.get(1));
        if (r2.status() != VoiceChunkAssembler.Status.INCOMPLETE ||
                r0.status() != VoiceChunkAssembler.Status.INCOMPLETE ||
                r1.status() != VoiceChunkAssembler.Status.COMPLETE ||
                !Arrays.equals(r1.pcmBytes(), pcm) ||
                r1.sampleRate() != sampleRate) {
            helper.fail("Out-of-order PCM assembly failed: " + r1.status());
            return;
        }

        // 3. Reject invalid sample rate and odd chunk length
        var badRate = assembler.acceptChunk(43, 0, 1, 96_000, chunks.get(0));
        var badOdd = assembler.acceptChunk(44, 0, 1, sampleRate, new byte[] { 1, 2, 3 });
        if (badRate.status() != VoiceChunkAssembler.Status.REJECTED ||
                !"invalid_sample_rate".equals(badRate.rejectReason()) ||
                badOdd.status() != VoiceChunkAssembler.Status.REJECTED ||
                !"invalid_chunk_size".equals(badOdd.rejectReason())) {
            helper.fail("Expected invalid_sample_rate / invalid_chunk_size rejection");
            return;
        }

        // 4. Stats (silence vs sine wave) and RIFF/WAVE header check
        var toneStats = VoiceChunkAssembler.computePcmStats(pcm, sampleRate);
        var silenceStats = VoiceChunkAssembler.computePcmStats(new byte[2400], sampleRate);
        if (toneStats.durationMs() != 1500 || toneStats.rmsDb() <= -20.0 || silenceStats.rmsDb() > -100.0) {
            helper.fail("Unexpected PCM stats: tone=" + toneStats + " silence=" + silenceStats);
            return;
        }

        byte[] wav = VoiceChunkAssembler.encodeWav(pcm, sampleRate);
        if (wav.length != 44 + pcm.length ||
                wav[0] != 'R' || wav[1] != 'I' || wav[2] != 'F' || wav[3] != 'F' ||
                wav[8] != 'W' || wav[9] != 'A' || wav[10] != 'V' || wav[11] != 'E') {
            helper.fail("Invalid WAV header");
            return;
        }

        helper.succeed();
    }
}
