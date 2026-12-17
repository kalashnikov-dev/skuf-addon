package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;

import java.util.Arrays;
import java.util.UUID;

@PrefixGameTestTemplate(false)
@GameTestHolder(SkufAddon.MOD_ID)
public final class VisionAssemblerGameTest {

    private VisionAssemblerGameTest() {}

    @GameTest(template = "empty_5x5", timeoutTicks = 60)
    public static void visionAssemblerChunkingValidationAndTrigger(GameTestHelper helper) {
        ServerVisionAssembler.resetForTest();
        try {
            // 1. Trigger precision
            if (!ServerVisionAssembler.isVisionTrigger("бог а зацени базу") ||
                    !ServerVisionAssembler.isVisionTrigger("глянь сюда че построил") ||
                    !ServerVisionAssembler.isVisionTrigger("смотри сейчас куда я смотрю") ||
                    !ServerVisionAssembler.isVisionTrigger("а что именно на экране") ||
                    !ServerVisionAssembler.isVisionTrigger("на что я смотрю") ||
                    !ServerVisionAssembler.isVisionTrigger("что передо мной") ||
                    !ServerVisionAssembler.isVisionTrigger("а сейчас?") ||
                    ServerVisionAssembler.isVisionTrigger("бог а привет") ||
                    ServerVisionAssembler.isVisionTrigger("посмотри в вики") ||
                    ServerVisionAssembler.isVisionTrigger("как дела")) {
                helper.fail("isVisionTrigger precision failed");
                return;
            }

            // 2. Valid 3-chunk JPEG assembly
            UUID playerA = UUID.randomUUID();
            byte[] jpeg = new byte[50_000];
            jpeg[0] = (byte) 0xFF;
            jpeg[1] = (byte) 0xD8;
            jpeg[2] = (byte) 0xFF;
            jpeg[3] = (byte) 0xE0;
            jpeg[49_999] = (byte) 0xD9;

            var r0 = ServerVisionAssembler.acceptChunk(playerA, 0, 0, 3, Arrays.copyOfRange(jpeg, 0, 20_000),
                    "зацени цех");
            var r1 = ServerVisionAssembler.acceptChunk(playerA, 0, 1, 3, Arrays.copyOfRange(jpeg, 20_000, 40_000), "");
            var r2 = ServerVisionAssembler.acceptChunk(playerA, 0, 2, 3, Arrays.copyOfRange(jpeg, 40_000, 50_000), "");
            if (r0.status() != ServerVisionAssembler.Status.INCOMPLETE ||
                    r1.status() != ServerVisionAssembler.Status.INCOMPLETE ||
                    r2.status() != ServerVisionAssembler.Status.COMPLETE ||
                    !Arrays.equals(r2.jpegBytes(), jpeg) ||
                    !"зацени цех".equals(r2.caption())) {
                helper.fail("Valid 3-chunk JPEG assembly failed: " + r2.status());
                return;
            }

            // 3. Per-player cooldown blocks immediate repeat
            var rCooldown = ServerVisionAssembler.acceptChunk(playerA, 0, 0, 1, Arrays.copyOfRange(jpeg, 0, 1024), "");
            if (rCooldown.status() != ServerVisionAssembler.Status.REJECTED ||
                    !"cooldown".equals(rCooldown.rejectReason())) {
                helper.fail("Expected cooldown rejection, got: " + rCooldown.rejectReason());
                return;
            }

            // 4. Reject non-JPEG magic bytes
            UUID playerB = UUID.randomUUID();
            byte[] fake = new byte[] { 0x00, 0x01, 0x02, 0x03, 0x04 };
            var rBadMagic = ServerVisionAssembler.acceptChunk(playerB, 0, 0, 1, fake, "");
            if (rBadMagic.status() != ServerVisionAssembler.Status.REJECTED ||
                    !"invalid_jpeg_magic".equals(rBadMagic.rejectReason())) {
                helper.fail("Expected invalid_jpeg_magic, got: " + rBadMagic.rejectReason());
                return;
            }

            // 5. Reject oversized upload (> 180 KB)
            UUID playerC = UUID.randomUUID();
            byte[] bigChunk = new byte[ServerVisionAssembler.MAX_CHUNK_BYTES];
            bigChunk[0] = (byte) 0xFF;
            bigChunk[1] = (byte) 0xD8;
            bigChunk[2] = (byte) 0xFF;
            boolean sawSizeReject = false;
            for (int i = 0; i < 8; i++) {
                var rBig = ServerVisionAssembler.acceptChunk(playerC, 0, i, 8, bigChunk, "");
                if (rBig.status() == ServerVisionAssembler.Status.REJECTED &&
                        "max_total_exceeded".equals(rBig.rejectReason())) {
                    sawSizeReject = true;
                    break;
                }
            }
            if (!sawSizeReject) {
                helper.fail("Expected max_total_exceeded rejection");
                return;
            }

            helper.succeed();
        } finally {
            ServerVisionAssembler.resetForTest();
        }
    }
}
