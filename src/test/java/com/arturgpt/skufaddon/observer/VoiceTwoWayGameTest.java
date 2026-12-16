package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.core.BlockPos;
import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.server.MinecraftServer;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.sun.net.httpserver.HttpServer;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.util.UUID;
import java.util.concurrent.CopyOnWriteArrayList;

@PrefixGameTestTemplate(false)
@GameTestHolder(SkufAddon.MOD_ID)
public final class VoiceTwoWayGameTest {

    private VoiceTwoWayGameTest() {}

    @GameTest(batch = "observer_voice_two_way", template = "empty_5x5", timeoutTicks = 60)
    public static void dspResamplingSegmentationAndEchoGate(GameTestHelper helper) {
        VoiceMicManager.resetForTest();
        try {
            // 1. 24 kHz PCM16 LE -> 48 kHz short[] padded to multiple of 960
            ByteBuffer le = ByteBuffer.allocate(4).order(ByteOrder.LITTLE_ENDIAN);
            le.putShort((short) 1000).putShort((short) 3000);
            short[] up = VoicePcmCodec.upsample24kTo48kPadded(le.array());
            if (up.length != VoicePcmCodec.SVC_FRAME_SAMPLES || up[0] != 1000 || up[1] != 2000 || up[2] != 3000) {
                helper.fail("Unexpected upsample24kTo48kPadded result: len=" + up.length +
                        " samples=[" + up[0] + "," + up[1] + "," + up[2] + "]");
                return;
            }

            // 2. 48 kHz -> 16 kHz downsampling + WAV encoding + RMS dBFS
            short[] loud48 = new short[960];
            for (int i = 0; i < loud48.length; i++) {
                loud48[i] = (i % 2 == 0) ? (short) 6000 : (short) -6000;
            }
            short[] down16 = VoicePcmCodec.downsample48kTo16k(loud48);
            if (down16.length != 320) {
                helper.fail("Expected 320 samples @ 16kHz from 960 @ 48kHz, got " + down16.length);
                return;
            }
            byte[] wav = VoicePcmCodec.encodeWav16k(down16);
            if (wav.length != 44 + 320 * 2 || wav[0] != 'R' || wav[1] != 'I' || wav[8] != 'W' || wav[9] != 'A') {
                helper.fail("Invalid 16 kHz WAV header/length: " + wav.length);
                return;
            }
            if (VoicePcmCodec.computeRmsDbfs(new short[320]) > -80.0 ||
                    VoicePcmCodec.computeRmsDbfs(loud48) < -25.0) {
                helper.fail("Unexpected RMS dBFS thresholds");
                return;
            }

            // 3. Utterance buffer: rejects <400ms and < -42dBFS; emits valid WAV when >=400ms & loud
            VoiceUtteranceBuffer buf = new VoiceUtteranceBuffer();
            long t = 1_000L;
            short[] quiet48 = new short[960];
            for (int i = 0; i < 25; i++) {
                buf.append48k(quiet48, false, t + i * 20L);
            }
            if (buf.flushIfReady() != null) {
                helper.fail("Quiet 500ms noise must not emit an utterance");
                return;
            }

            for (int i = 0; i < 10; i++) {
                buf.append48k(loud48, true, t + 1000L + i * 20L); // 200ms (<400ms)
            }
            if (buf.flushIfReady() != null) {
                helper.fail("Short 200ms speech must not emit an utterance");
                return;
            }

            for (int i = 0; i < 25; i++) {
                buf.append48k(loud48, true, t + 2000L + i * 20L); // 500ms loud whisper
            }
            if (buf.flushIfSilent(t + 2480L + 600L) != null) {
                helper.fail("Silence under 650ms must not flush utterance prematurely");
                return;
            }
            VoiceUtteranceBuffer.Utterance utt = buf.flushIfSilent(t + 2480L + 650L);
            if (utt == null || !utt.whispering() || utt.wavBytes().length <= 44) {
                helper.fail("Expected valid whispered WAV utterance after 650ms silence");
                return;
            }

            // 4. Mic mode & echo gate
            UUID p = UUID.randomUUID();
            if (VoiceMicManager.getMode(p) != VoiceMicManager.MicMode.WAKE) {
                helper.fail("Default MicMode must be WAKE");
                return;
            }
            VoiceMicManager.setMode(p, VoiceMicManager.MicMode.ALWAYS);
            if (VoiceMicManager.getMode(p) != VoiceMicManager.MicMode.ALWAYS) {
                helper.fail("Expected MicMode.ALWAYS");
                return;
            }
            VoiceMicManager.muteEchoFor(p, 1500L, 10_000L);
            if (!VoiceMicManager.isEchoMuted(p, 11_800L) || VoiceMicManager.isEchoMuted(p, 12_600L)) {
                helper.fail("Unexpected MicGate echo suppression window");
                return;
            }

            // 5. VoicePcmStreamBuffer: cross-chunk 24k -> 48k, 960 frames, silence while open, null EOF on finish()
            VoicePcmStreamBuffer sbuf = new VoicePcmStreamBuffer(2L);
            ByteBuffer c1 = ByteBuffer.allocate(960).order(ByteOrder.LITTLE_ENDIAN); // 480 samples @ 24k = 960 @ 48k
            for (int i = 0; i < 480; i++) {
                c1.putShort((short) 1200);
            }
            sbuf.pushPcm(c1.array(), 24_000);
            // Holding last sample until next chunk or finish, so check silence while open after draining
            sbuf.pushPcm(c1.array(), 24_000);
            short[] f1 = sbuf.get();
            if (f1 == null || f1.length != VoicePcmCodec.SVC_FRAME_SAMPLES || f1[0] != 1200) {
                helper.fail("Expected first 960-sample streaming frame");
                return;
            }
            short[] f2 = sbuf.get();
            if (f2 == null || f2.length != VoicePcmCodec.SVC_FRAME_SAMPLES) {
                helper.fail("Expected second frame or silence frame while stream open");
                return;
            }
            sbuf.finish();
            int safety = 10;
            short[] tail;
            do {
                tail = sbuf.get();
            } while (tail != null && --safety > 0);
            if (tail != null) {
                helper.fail("Expected null EOF after finish() and draining frames");
                return;
            }

            helper.succeed();
        } finally {
            VoiceMicManager.resetForTest();
        }
    }

    @GameTest(batch = "observer_voice_two_way", template = "empty_5x5", timeoutTicks = 160)
    public static void voiceInputEndpointPayloadAndMicCommand(GameTestHelper helper) {
        CopyOnWriteArrayList<JsonObject> captured = new CopyOnWriteArrayList<>();
        HttpServer mock;
        try {
            mock = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        } catch (IOException e) {
            helper.fail("Failed to bind mock HTTP server: " + e);
            return;
        }
        mock.createContext("/voice/input/stream", ex -> {
            String body = new String(ex.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
            try {
                captured.add(JsonParser.parseString(body).getAsJsonObject());
            } catch (Exception ignored) {}
            String ndjson = "{\"type\":\"meta\",\"triggered\":true,\"reason\":\"wake_word\",\"transcript\":\"алло артур\",\"private\":true}\n" +
                    "{\"type\":\"text\",\"comment\":\"здорова додик\"}\n" +
                    "{\"type\":\"done\",\"ttfa_ms\":10,\"llm_latency_ms\":10,\"total_ms\":20,\"voice_duration_s\":0.0}\n";
            byte[] resp = ndjson.getBytes(StandardCharsets.UTF_8);
            ex.getResponseHeaders().add("Content-Type", "application/x-ndjson");
            ex.sendResponseHeaders(200, resp.length);
            ex.getResponseBody().write(resp);
            ex.close();
        });
        mock.start();

        boolean prevEnabled = ObserverConfig.ENABLED.get();
        String prevUrl = ObserverConfig.BASE_URL.get();
        ObserverConfig.ENABLED.set(true);
        ObserverConfig.BASE_URL.set("http://127.0.0.1:" + mock.getAddress().getPort());

        // Exercise soft-optional SvcVoiceBridge and server commands safely
        boolean ignored = SvcVoiceBridge.isSvcLoaded();
        MinecraftServer server = helper.getLevel().getServer();
        var src = server.createCommandSourceStack();
        server.getCommands().performPrefixedCommand(src, "/boga voice status");
        server.getCommands().performPrefixedCommand(src, "/boga mic status");

        byte[] wav = VoicePcmCodec.encodeWav16k(new short[8000]);
        ObserverHttpClient.sendVoiceInputPayload(
                server,
                "Dev",
                UUID.randomUUID(),
                wav,
                true,
                VoiceMicManager.MicMode.ALWAYS,
                "minecraft:overworld",
                new BlockPos(1, 64, 2));

        helper.succeedWhen(() -> {
            if (captured.isEmpty()) {
                helper.fail("Waiting for POST /voice/input");
                return;
            }
            mock.stop(0);
            ObserverConfig.ENABLED.set(prevEnabled);
            ObserverConfig.BASE_URL.set(prevUrl);

            JsonObject obj = captured.get(0);
            if (!"Dev".equals(obj.get("player").getAsString()) ||
                    !obj.get("whispering").getAsBoolean() ||
                    !"always".equals(obj.get("mic_mode").getAsString()) ||
                    !obj.has("wav_b64")) {
                helper.fail("Unexpected /voice/input payload (" + ignored + "): " + obj);
            }
        });
    }
}
