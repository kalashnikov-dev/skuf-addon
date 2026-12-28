package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;

@GameTestHolder(SkufAddon.MOD_ID)
@PrefixGameTestTemplate(false)
public final class VoiceDevTapTest {

    @GameTest(batch = "observer_voice_devtap", template = "empty_5x5", timeoutTicks = 60)
    public static void devTapCursorWindowRingAndClear(GameTestHelper helper) {
        String prevFlag = System.getProperty("skufaddon.devBridge");
        Path prevDir = VoiceDevTap.getBaseDir();
        Path tmpDir = null;
        try {
            tmpDir = Files.createTempDirectory("skuf_devtap_test");
            System.setProperty("skufaddon.devBridge", "true");
            VoiceDevTap.setBaseDir(tmpDir);
            VoiceDevTap.clear();

            byte[] pcm = new byte[24_000 * 2 / 4]; // 250ms @ 24kHz mono PCM16
            VoiceDevTap.ClipRecord c1 = VoiceDevTap.recordPcm(pcm, 24_000, 1_000L, "boga", "svc_dm", "dm");
            VoiceDevTap.ClipRecord c2 = VoiceDevTap.recordPcm(pcm, 24_000, 2_500L, "boga", "openal", "clip_2");
            helper.assertTrue(c1 != null && c2 != null, "Expected both PCM clips recorded");
            helper.assertTrue(Files.isRegularFile(Path.of(c1.wavPath())), "Expected WAV file created for clip 1");
            helper.assertTrue(c1.durationMs() >= 200 && c1.durationMs() <= 300,
                    "Unexpected durationMs: " + c1.durationMs());

            List<VoiceDevTap.ClipRecord> since1 = VoiceDevTap.getClipsSince(c1.id());
            helper.assertTrue(since1.size() == 1 && since1.get(0).id() == c2.id(),
                    "Cursor getClipsSince should return only clip 2");

            List<VoiceDevTap.ClipRecord> between = VoiceDevTap.getClipsBetween(2_000L, 3_000L);
            helper.assertTrue(between.size() == 1 && between.get(0).id() == c2.id(),
                    "Window getClipsBetween should filter by startedAtMs");

            // Verify recordWavFile copies player WAV cleanly.
            Path srcWav = tmpDir.resolve("src_player.wav");
            Files.write(srcWav, VoiceChunkAssembler.encodeWav(pcm, 24_000));
            VoiceDevTap.ClipRecord playerClip = VoiceDevTap.recordWavFile(srcWav, 3_000L, "player", "voice_wav",
                    "wake");
            helper.assertTrue(playerClip != null && Files.isRegularFile(Path.of(playerClip.wavPath())),
                    "Expected player WAV copied into devbridge_audio");

            // Verify ring cap evicts oldest clips.
            for (int i = 0; i < VoiceDevTap.MAX_CLIPS + 5; i++) {
                VoiceDevTap.recordPcm(pcm, 24_000, 4_000L + i, "boga", "svc_call", "turn_" + i);
            }
            helper.assertTrue(VoiceDevTap.getClipsSince(0).size() == VoiceDevTap.MAX_CLIPS,
                    "Expected ring cap to retain at most MAX_CLIPS");
            helper.assertTrue(!Files.exists(Path.of(c1.wavPath())), "Evicted clip WAV should be deleted");

            int cleared = VoiceDevTap.clear();
            helper.assertTrue(cleared == VoiceDevTap.MAX_CLIPS && VoiceDevTap.getClipsSince(0).isEmpty(),
                    "clear() should remove all clips from memory and disk");
        } catch (Exception e) {
            helper.fail("VoiceDevTapTest failed: " + e);
            return;
        } finally {
            VoiceDevTap.clear();
            VoiceDevTap.setBaseDir(prevDir);
            if (prevFlag == null) {
                System.clearProperty("skufaddon.devBridge");
            } else {
                System.setProperty("skufaddon.devBridge", prevFlag);
            }
            if (tmpDir != null) {
                try {
                    Files.deleteIfExists(tmpDir.resolve("src_player.wav"));
                    Files.deleteIfExists(tmpDir);
                } catch (Exception ignored) {}
            }
        }
        helper.succeed();
    }
}
