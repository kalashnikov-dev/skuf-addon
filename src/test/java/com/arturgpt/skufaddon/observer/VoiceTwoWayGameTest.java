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
import java.net.URI;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.util.List;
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
            if (VoiceMicManager.isEchoGateEnabled(p)) {
                helper.fail("Echo gate must default to OFF for parallel mic capture");
                return;
            }
            VoiceMicManager.muteEchoFor(p, 1500L, 10_000L);
            if (VoiceMicManager.isEchoMuted(p, 11_800L)) {
                helper.fail("Mic must NOT be echo-muted when echo gate is disabled");
                return;
            }
            VoiceMicManager.setEchoGateEnabled(p, true);
            VoiceMicManager.muteEchoFor(p, 1500L, 10_000L);
            if (!VoiceMicManager.isEchoMuted(p, 11_800L) || VoiceMicManager.isEchoMuted(p, 12_600L)) {
                helper.fail("Unexpected MicGate echo suppression window when enabled");
                return;
            }
            VoiceMicManager.muteEchoFor(p, 1500L, 10_000L);
            VoiceMicManager.setEchoGateEnabled(p, false);
            if (VoiceMicManager.isEchoMuted(p, 11_800L)) {
                helper.fail("Disabling echo gate must clear active mute immediately");
                return;
            }

            // 5. VoicePcmStreamBuffer: default idle abort >= 15s, cross-chunk 24k -> 48k, 960 frames, silence while
            // open, null EOF on finish()
            if (VoicePcmStreamBuffer.DEFAULT_IDLE_ABORT_MS < 15_000L) {
                helper.fail("Expected DEFAULT_IDLE_ABORT_MS >= 15000ms to survive multi-clause TTS pauses, got " +
                        VoicePcmStreamBuffer.DEFAULT_IDLE_ABORT_MS);
                return;
            }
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

            // 6. Staccato chat split preserves up to 10 lines and merges overflow into the last line
            List<String> nineLines = ObserverHttpClient.splitStaccatoLines(
                    "л1\nл2\nл3\nл4\nл5\nл6\nл7\nл8\nперед тобой коровы куры овцы");
            if (nineLines.size() != 9 || !"перед тобой коровы куры овцы".equals(nineLines.get(8))) {
                helper.fail("Expected 9 preserved lines, got size=" + nineLines.size());
                return;
            }
            List<String> twelveLines = ObserverHttpClient.splitStaccatoLines(
                    "1\n2\n3\n4\n5\n6\n7\n8\n9\nдесять\nодиннадцать\nдвенадцать");
            if (twelveLines.size() != 10 || !"десять одиннадцать двенадцать".equals(twelveLines.get(9))) {
                helper.fail("Expected 10 lines with merged tail, got size=" + twelveLines.size() +
                        " tail=" + (twelveLines.isEmpty() ? "" : twelveLines.get(twelveLines.size() - 1)));
                return;
            }

            helper.succeed();
        } finally {
            VoiceMicManager.resetForTest();
        }
    }

    @GameTest(batch = "observer_voice_input_payload", template = "empty_5x5", timeoutTicks = 160)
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
        server.getCommands().performPrefixedCommand(src, "/boga mic echo on");
        server.getCommands().performPrefixedCommand(src, "/boga mic echo off");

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

    @GameTest(batch = "observer_voice_two_way", template = "empty_5x5", timeoutTicks = 60)
    public static void callBargeInBufferAndWsUriAndCommands(GameTestHelper helper) {
        // 1. VoicePcmCodec.shortsToLeBytes round-trip
        short[] samples = new short[] { 1234, -5678, 0, 32000 };
        byte[] le = VoicePcmCodec.shortsToLeBytes(samples);
        if (le.length != 8) {
            helper.fail("Expected 8 LE bytes, got " + le.length);
            return;
        }
        ByteBuffer bb = ByteBuffer.wrap(le).order(ByteOrder.LITTLE_ENDIAN);
        for (short expected : samples) {
            if (bb.getShort() != expected) {
                helper.fail("shortsToLeBytes round-trip mismatch");
                return;
            }
        }

        // 2. VoicePcmStreamBuffer barge-in + infinite idleAbortMs (0L)
        VoicePcmStreamBuffer callBuf = new VoicePcmStreamBuffer(2L, 0L);
        byte[] frame24k = new byte[1920];
        callBuf.pushPcm(frame24k, 24_000);
        callBuf.pushPcm(frame24k, 24_000);
        if (callBuf.queuedFrameCount() <= 0) {
            helper.fail("Expected queued frames before barge-in flush");
            return;
        }
        callBuf.flushForBargeIn();
        if (callBuf.isClosed() || callBuf.queuedFrameCount() != 0) {
            helper.fail("flushForBargeIn must clear queue while keeping stream open");
            return;
        }
        short[] idleFrame = callBuf.get();
        if (idleFrame == null || idleFrame.length != VoicePcmCodec.SVC_FRAME_SAMPLES) {
            helper.fail("Call buffer with idleAbortMs=0 must return silence instead of null EOF");
            return;
        }
        callBuf.pushPcm(frame24k, 24_000);
        callBuf.pushPcm(frame24k, 24_000);
        if (callBuf.queuedFrameCount() <= 0) {
            helper.fail("Expected call buffer to accept new PCM after barge-in");
            return;
        }
        callBuf.abort();

        // 3. VoiceCallManager WS URI builder & status & commands
        URI ws1 = VoiceCallManager.buildCallWsUri("http://127.0.0.1:8088/");
        URI ws2 = VoiceCallManager.buildCallWsUri("https://boga.example.com/api/");
        if (!"ws://127.0.0.1:8088/voice/call".equals(ws1.toString()) ||
                !"wss://boga.example.com/api/voice/call".equals(ws2.toString())) {
            helper.fail("Unexpected WS URIs: " + ws1 + " / " + ws2);
            return;
        }
        if (VoiceCallManager.isPlayerInActiveCall(UUID.randomUUID())) {
            helper.fail("Unexpected active call when idle");
            return;
        }
        MinecraftServer server = helper.getLevel().getServer();
        var src = server.createCommandSourceStack();
        int statusRc = server.getCommands().performPrefixedCommand(src, "/boga call status");
        int hangupRc = server.getCommands().performPrefixedCommand(src, "/boga hangup");
        if (statusRc <= 0 && hangupRc <= 0) {
            helper.fail("Expected /boga call status or /boga hangup command registered");
            return;
        }

        // 4. Voice Vision triggers ("вот артур смотри" / "артур зацени")
        if (!ServerVisionAssembler.isVisionTrigger("вот артур смотри") ||
                !ServerVisionAssembler.isVisionTrigger("артур зацени")) {
            helper.fail("Expected voice vision triggers to match 'вот артур смотри' and 'артур зацени'");
            return;
        }

        helper.succeed();
    }

    @GameTest(batch = "observer_voice_stream_vision", template = "empty_5x5", timeoutTicks = 120)
    public static void voiceStreamVisionRequestHandledCleanly(GameTestHelper helper) {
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
            String ndjson = "{\"type\":\"meta\",\"triggered\":true,\"reason\":\"vision_trigger\",\"vision_request\":true,\"transcript\":\"артур зацени\",\"private\":false}\n" +
                    "{\"type\":\"done\",\"ttfa_ms\":0,\"llm_latency_ms\":0,\"total_ms\":5,\"voice_duration_s\":0.0}\n";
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

        MinecraftServer server = helper.getLevel().getServer();
        byte[] wav = VoicePcmCodec.encodeWav16k(new short[8000]);
        JsonObject snap = new JsonObject();
        snap.addProperty("biome", "minecraft:plains");
        ObserverHttpClient.sendVoiceInputPayload(
                server,
                "Dev",
                UUID.randomUUID(),
                wav,
                false,
                VoiceMicManager.MicMode.WAKE,
                "minecraft:overworld",
                new BlockPos(1, 64, 2),
                snap);

        helper.succeedWhen(() -> {
            if (captured.isEmpty()) {
                helper.fail("Waiting for /voice/input/stream");
                return;
            }
            mock.stop(0);
            ObserverConfig.ENABLED.set(prevEnabled);
            ObserverConfig.BASE_URL.set(prevUrl);
            JsonObject sent = captured.get(0);
            if (!sent.has("guide_snapshot") ||
                    !"minecraft:plains".equals(sent.getAsJsonObject("guide_snapshot").get("biome").getAsString())) {
                helper.fail("Expected guide_snapshot in /voice/input/stream body, got: " + sent);
                return;
            }
            if (!sent.has("online_player_states") || !sent.get("online_player_states").isJsonObject()) {
                helper.fail("Expected online_player_states in /voice/input/stream body, got: " + sent);
            }
        });
    }

    @GameTest(batch = "observer_voice_two_way", template = "empty_5x5", timeoutTicks = 60)
    public static void privateVisionCaptionAndSpeechQueueSynchronize(GameTestHelper helper) {
        String dmCap = ServerVisionAssembler.buildChatVisionCaption("  артур зацени базу  ", true);
        if (!ServerVisionAssembler.isDmVisionCaption(dmCap) ||
                !"артур зацени базу".equals(ServerVisionAssembler.stripDmVisionPrefix(dmCap))) {
            helper.fail("Expected private caption wrapped with DM_VISION_PREFIX, got: " + dmCap);
            return;
        }
        String pubCap = ServerVisionAssembler.buildChatVisionCaption("  артур зацени базу  ", false);
        if (ServerVisionAssembler.isDmVisionCaption(pubCap) || !"артур зацени базу".equals(pubCap)) {
            helper.fail("Expected public caption without DM_VISION_PREFIX, got: " + pubCap);
            return;
        }
        // Null-safe 3-arg overload exists for whisper-private voice vision routing
        ServerVisionAssembler.requestFromChat(null, "артур зацени", true);

        ObserverHttpClient.resetSpeechQueueForTest();
        try {
            if (ObserverHttpClient.currentSpeechDelayMsForTest() != 0L) {
                helper.fail("Expected 0ms speech queue delay right after reset");
                return;
            }
            ObserverHttpClient.reserveSpeechWindowMs(2500L);
            long queuedDelay = ObserverHttpClient.currentSpeechDelayMsForTest();
            if (queuedDelay < 1500L || queuedDelay > 2600L) {
                helper.fail("Expected reserved speech window delay ~2500ms, got: " + queuedDelay);
                return;
            }
            MinecraftServer server = helper.getLevel().getServer();
            CopyOnWriteArrayList<String> order = new CopyOnWriteArrayList<>();
            long scheduledDelay = ObserverHttpClient.scheduleSynchronizedSpeechTurn(
                    server, 400L, 0L, () -> order.add("delivered"));
            if (scheduledDelay < 1500L) {
                helper.fail("Expected overlapping turn to be deferred until previous speech completes, delay=" +
                        scheduledDelay);
                return;
            }
            if (!order.isEmpty()) {
                helper.fail("Expected text+audio delivery NOT to fire synchronously while prior speech plays");
                return;
            }
        } finally {
            ObserverHttpClient.resetSpeechQueueForTest();
        }
        helper.succeed();
    }

    @GameTest(batch = "observer_voice_two_way", template = "empty_5x5", timeoutTicks = 60)
    public static void extractWorldActionsHandlesArrayAndLegacySingleWithoutDuplication(GameTestHelper helper) {
        JsonObject both = JsonParser.parseString(
                "{\"world_action\":{\"effect_id\":\"afk_nudge\",\"target_player\":\"Dev\"}," +
                        "\"world_actions\":[{\"effect_id\":\"afk_nudge\",\"target_player\":\"Dev\"}," +
                        "{\"effect_id\":\"god_note\",\"target_player\":\"Dev\",\"note\":\"hi\"}]}")
                .getAsJsonObject();
        List<JsonObject> fromBoth = ObserverHttpClient.extractWorldActions(both);
        if (fromBoth.size() != 2 ||
                !"afk_nudge".equals(fromBoth.get(0).get("effect_id").getAsString()) ||
                !"god_note".equals(fromBoth.get(1).get("effect_id").getAsString())) {
            helper.fail("Expected 2 deduplicated actions from world_actions array, got: " + fromBoth);
            return;
        }

        JsonObject legacy = JsonParser.parseString(
                "{\"world_action\":{\"effect_id\":\"god_note\",\"target_player\":\"Arsen\"}}")
                .getAsJsonObject();
        List<JsonObject> fromLegacy = ObserverHttpClient.extractWorldActions(legacy);
        if (fromLegacy.size() != 1 || !"god_note".equals(fromLegacy.get(0).get("effect_id").getAsString())) {
            helper.fail("Expected 1 legacy action from world_action, got: " + fromLegacy);
            return;
        }
        helper.succeed();
    }
}
