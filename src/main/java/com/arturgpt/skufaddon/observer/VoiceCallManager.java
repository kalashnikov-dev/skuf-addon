package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.ChatFormatting;
import net.minecraft.core.BlockPos;
import net.minecraft.network.chat.Component;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerPlayer;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

import java.io.ByteArrayOutputStream;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.WebSocket;
import java.nio.ByteBuffer;
import java.time.Duration;
import java.util.Base64;
import java.util.Collections;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;

import javax.annotation.Nullable;

/**
 * Full-duplex Gemini Live API call controller (/boga call [all] / /boga hangup).
 * Strictly one active call per server ("один Бог А — один рот").
 */
public final class VoiceCallManager {

    private static final int UPSTREAM_BATCH_BYTES = 1_920; // 60 ms @ 16 kHz mono PCM16
    private static final int MAX_OPENAL_TURN_BYTES = 960_000;

    private static final HttpClient WS_HTTP = HttpClient.newBuilder()
            .version(HttpClient.Version.HTTP_1_1)
            .connectTimeout(Duration.ofSeconds(5))
            .build();

    private static final ExecutorService TX_EXEC = Executors.newSingleThreadExecutor(r -> {
        Thread t = new Thread(r, "skuf-voice-call-tx");
        t.setDaemon(true);
        return t;
    });

    private static final Object STATE_LOCK = new Object();
    @Nullable
    private static volatile ActiveCall activeCall;

    private static final class ActiveCall {

        final UUID callerUuid;
        final String callerName;
        final boolean broadcastAll;
        final MinecraftServer server;
        @Nullable
        final SvcVoiceBridge.StreamHandle svcStream;
        final ByteArrayOutputStream upstreamBatch = new ByteArrayOutputStream(UPSTREAM_BATCH_BYTES);
        final ByteArrayOutputStream openAlTurnBuf = new ByteArrayOutputStream();
        final ByteArrayOutputStream wsBinaryBuf = new ByteArrayOutputStream();
        final StringBuilder wsTextBuf = new StringBuilder();
        final AtomicBoolean closing = new AtomicBoolean(false);
        volatile String lastSpeaker = "";
        volatile String model = "";
        volatile String voice = "";
        volatile boolean ready = false;
        @Nullable
        volatile WebSocket ws;

        ActiveCall(
                   UUID callerUuid,
                   String callerName,
                   boolean broadcastAll,
                   MinecraftServer server,
                   @Nullable SvcVoiceBridge.StreamHandle svcStream) {
            this.callerUuid = callerUuid;
            this.callerName = callerName;
            this.broadcastAll = broadcastAll;
            this.server = server;
            this.svcStream = svcStream;
            this.lastSpeaker = callerName;
        }
    }

    private VoiceCallManager() {}

    public static URI buildCallWsUri(String rawBaseUrl) {
        String base = (rawBaseUrl == null || rawBaseUrl.isBlank()) ? "http://127.0.0.1:8080" : rawBaseUrl.trim();
        while (base.endsWith("/")) {
            base = base.substring(0, base.length() - 1);
        }
        if (base.startsWith("https://")) {
            base = "wss://" + base.substring("https://".length());
        } else if (base.startsWith("http://")) {
            base = "ws://" + base.substring("http://".length());
        } else if (!base.startsWith("ws://") && !base.startsWith("wss://")) {
            base = "ws://" + base;
        }
        return URI.create(base + "/voice/call");
    }

    public static boolean isPlayerInActiveCall(@Nullable UUID playerUuid) {
        ActiveCall call = activeCall;
        if (call == null || playerUuid == null || call.closing.get()) {
            return false;
        }
        return call.broadcastAll || call.callerUuid.equals(playerUuid);
    }

    public static String getStatusText() {
        ActiveCall call = activeCall;
        if (call == null) {
            return "[Бог А] Активного звонка нет. Запуск: /boga call (1-на-1) или /boga call all (общий).";
        }
        String modeLabel = call.broadcastAll ? "общий" : "1-на-1";
        String state = call.ready ? "в эфире" : "подключение";
        String modelInfo = call.model.isEmpty() ? "..." : (call.model + "/" + call.voice);
        return "[Бог А] Звонок (" + state + "): инициатор=" + call.callerName +
                ", режим=" + modeLabel + ", голос=" + modelInfo + ".";
    }

    public static boolean startCall(ServerPlayer caller, boolean broadcastAll) {
        if (caller == null || caller.getServer() == null) {
            return false;
        }
        if (!ObserverConfig.ENABLED.get()) {
            caller.sendSystemMessage(Component.literal("[Бог А] Observer выключен в конфиге."));
            return false;
        }
        if (!VoiceNetwork.isVoiceEnabled()) {
            caller.sendSystemMessage(Component.literal("[Бог А] Голос выключен (/boga voice on)."));
            return false;
        }

        MinecraftServer server = caller.getServer();
        String callerName = caller.getGameProfile().getName();
        UUID callerUuid = caller.getUUID();
        ActiveCall call;

        synchronized (STATE_LOCK) {
            if (activeCall != null && !activeCall.closing.get()) {
                String holder = activeCall.callerName;
                caller.sendSystemMessage(
                        Component.literal("[Бог А] Занято: Бог А уже на линии с " + holder +
                                " (/boga hangup чтобы сбросить).")
                                .withStyle(ChatFormatting.YELLOW));
                return false;
            }
            SvcVoiceBridge.StreamHandle svcStream = SvcVoiceBridge.openCallStream(
                    server,
                    broadcastAll ? null : caller);
            call = new ActiveCall(callerUuid, callerName, broadcastAll, server, svcStream);
            activeCall = call;
        }

        caller.sendSystemMessage(
                Component.literal("[Бог А] Набираю Артура (" + (broadcastAll ? "общий" : "1-на-1") + ")...")
                        .withStyle(ChatFormatting.GRAY));

        URI wsUri = buildCallWsUri(ObserverConfig.BASE_URL.get());
        WebSocket.Builder builder = WS_HTTP.newWebSocketBuilder()
                .connectTimeout(Duration.ofSeconds(6));
        String apiKey = ObserverConfig.API_KEY.get();
        if (apiKey != null && !apiKey.isBlank()) {
            builder.header("Authorization", "Bearer " + apiKey.trim());
        }

        JsonObject startPayload = buildStartPayload(caller, broadcastAll);
        builder.buildAsync(wsUri, new CallWsListener(call))
                .whenComplete((ws, err) -> {
                    if (err != null || ws == null) {
                        SkufAddon.LOGGER.warn("[VoiceCall] WebSocket connect failed: {}",
                                err != null ? err.toString() : "null");
                        cleanupCall(call, "Не удалось дозвониться до observer-service: " +
                                (err != null ? err.getMessage() : "unknown"));
                        return;
                    }
                    if (call.closing.get()) {
                        try {
                            ws.sendClose(WebSocket.NORMAL_CLOSURE, "cancelled");
                        } catch (Exception ignored) {}
                        return;
                    }
                    call.ws = ws;
                    enqueueText(call, startPayload.toString());
                });
        return true;
    }

    private static JsonObject buildStartPayload(ServerPlayer caller, boolean broadcastAll) {
        JsonObject obj = new JsonObject();
        obj.addProperty("type", "start");
        obj.addProperty("player", caller.getGameProfile().getName());
        obj.addProperty("mode", broadcastAll ? "all" : "private");

        JsonArray online = new JsonArray();
        MinecraftServer server = caller.getServer();
        if (server != null) {
            for (ServerPlayer p : server.getPlayerList().getPlayers()) {
                online.add(p.getGameProfile().getName());
            }
        }
        obj.add("online_players", online);
        obj.addProperty("dimension", caller.level().dimension().location().toString());
        BlockPos pos = caller.blockPosition();
        JsonArray posArr = new JsonArray();
        posArr.add(pos.getX());
        posArr.add(pos.getY());
        posArr.add(pos.getZ());
        obj.add("pos", posArr);
        return obj;
    }

    public static void onAudioFrame(ServerPlayer speaker, short[] pcm16k) {
        ActiveCall call = activeCall;
        if (call == null || call.closing.get() || speaker == null || pcm16k == null || pcm16k.length == 0) {
            return;
        }
        if (!call.broadcastAll && !call.callerUuid.equals(speaker.getUUID())) {
            return;
        }
        if (!call.ready || call.ws == null) {
            return;
        }
        String name = speaker.getGameProfile().getName();
        byte[] le = VoicePcmCodec.shortsToLeBytes(pcm16k);
        if (le.length == 0) {
            return;
        }

        byte[] chunkToSend = null;
        boolean speakerChanged = false;
        synchronized (call.upstreamBatch) {
            if (call.broadcastAll && !name.equals(call.lastSpeaker)) {
                call.lastSpeaker = name;
                speakerChanged = true;
            }
            call.upstreamBatch.writeBytes(le);
            if (call.upstreamBatch.size() >= UPSTREAM_BATCH_BYTES) {
                chunkToSend = call.upstreamBatch.toByteArray();
                call.upstreamBatch.reset();
            }
        }
        if (speakerChanged) {
            JsonObject sp = new JsonObject();
            sp.addProperty("type", "speaker");
            sp.addProperty("player", name);
            enqueueText(call, sp.toString());
        }
        if (chunkToSend != null) {
            enqueueBinary(call, chunkToSend);
        }
    }

    public static void onAudioEnd(ServerPlayer speaker) {
        ActiveCall call = activeCall;
        if (call == null || call.closing.get() || speaker == null || !call.ready || call.ws == null) {
            return;
        }
        if (!call.broadcastAll && !call.callerUuid.equals(speaker.getUUID())) {
            return;
        }
        byte[] rem;
        synchronized (call.upstreamBatch) {
            rem = call.upstreamBatch.size() > 0 ? call.upstreamBatch.toByteArray() : null;
            call.upstreamBatch.reset();
        }
        if (rem != null && rem.length > 0) {
            enqueueBinary(call, rem);
        }
        JsonObject end = new JsonObject();
        end.addProperty("type", "audio_end");
        enqueueText(call, end.toString());
    }

    public static boolean hangup(@Nullable ServerPlayer requester, String reason) {
        ActiveCall call = activeCall;
        if (call == null) {
            return false;
        }
        if (!call.closing.compareAndSet(false, true)) {
            return false;
        }
        if (call.ws != null) {
            JsonObject msg = new JsonObject();
            msg.addProperty("type", "hangup");
            msg.addProperty("reason", reason == null ? "command" : reason);
            enqueueTextAndClose(call, msg.toString());
        }
        String who = requester != null ? requester.getGameProfile().getName() : "";
        String note = who.isEmpty() ? "[Бог А] Звонок завершён." : "[Бог А] Звонок завершён (" + who + ").";
        cleanupCall(call, note);
        return true;
    }

    public static void onPlayerLogout(UUID playerUuid) {
        ActiveCall call = activeCall;
        if (call == null || playerUuid == null) {
            return;
        }
        if (!call.broadcastAll && call.callerUuid.equals(playerUuid)) {
            hangup(null, "player_logout");
        }
    }

    public static void shutdown() {
        ActiveCall call = activeCall;
        if (call != null) {
            hangup(null, "server_stop");
        }
    }

    private static void enqueueText(ActiveCall call, String json) {
        TX_EXEC.execute(() -> {
            WebSocket ws = call.ws;
            if (ws == null || call.closing.get()) {
                return;
            }
            try {
                ws.sendText(json, true).join();
            } catch (Exception e) {
                SkufAddon.LOGGER.debug("[VoiceCall] sendText failed: {}", e.toString());
            }
        });
    }

    private static void enqueueBinary(ActiveCall call, byte[] data) {
        TX_EXEC.execute(() -> {
            WebSocket ws = call.ws;
            if (ws == null || call.closing.get()) {
                return;
            }
            try {
                ws.sendBinary(ByteBuffer.wrap(data), true).join();
            } catch (Exception e) {
                SkufAddon.LOGGER.debug("[VoiceCall] sendBinary failed: {}", e.toString());
            }
        });
    }

    private static void enqueueTextAndClose(ActiveCall call, String json) {
        TX_EXEC.execute(() -> {
            WebSocket ws = call.ws;
            if (ws == null) {
                return;
            }
            try {
                ws.sendText(json, true).join();
                ws.sendClose(WebSocket.NORMAL_CLOSURE, "hangup").join();
            } catch (Exception ignored) {}
        });
    }

    private static void cleanupCall(ActiveCall call, @Nullable String chatNotice) {
        call.closing.set(true);
        synchronized (STATE_LOCK) {
            if (activeCall == call) {
                activeCall = null;
            }
        }
        if (call.svcStream != null) {
            call.svcStream.abort();
        }
        WebSocket ws = call.ws;
        call.ws = null;
        if (ws != null) {
            TX_EXEC.execute(() -> {
                try {
                    ws.abort();
                } catch (Exception ignored) {}
            });
        }
        if (chatNotice != null && !chatNotice.isBlank()) {
            deliverChatNotice(call, Component.literal(chatNotice).withStyle(ChatFormatting.GRAY));
        }
    }

    private static void deliverChatNotice(ActiveCall call, Component comp) {
        MinecraftServer server = call.server;
        if (server == null || !server.isRunning()) {
            return;
        }
        server.execute(() -> {
            if (call.broadcastAll) {
                server.getPlayerList().broadcastSystemMessage(comp, false);
            } else {
                ServerPlayer target = server.getPlayerList().getPlayer(call.callerUuid);
                if (target != null && !target.hasDisconnected()) {
                    target.sendSystemMessage(comp);
                }
            }
        });
    }

    private static final class CallWsListener implements WebSocket.Listener {

        private final ActiveCall call;

        CallWsListener(ActiveCall call) {
            this.call = call;
        }

        @Override
        public void onOpen(WebSocket webSocket) {
            webSocket.request(1);
        }

        @Override
        public CompletionStage<?> onBinary(WebSocket webSocket, ByteBuffer data, boolean last) {
            byte[] bytes = new byte[data.remaining()];
            data.get(bytes);
            if (!last) {
                call.wsBinaryBuf.writeBytes(bytes);
                webSocket.request(1);
                return null;
            }
            byte[] full;
            if (call.wsBinaryBuf.size() > 0) {
                call.wsBinaryBuf.writeBytes(bytes);
                full = call.wsBinaryBuf.toByteArray();
                call.wsBinaryBuf.reset();
            } else {
                full = bytes;
            }
            if (!call.closing.get() && full.length >= 2) {
                if (call.svcStream != null) {
                    call.svcStream.pushPcm(full, 24_000);
                } else {
                    synchronized (call.openAlTurnBuf) {
                        if (call.openAlTurnBuf.size() < MAX_OPENAL_TURN_BYTES) {
                            call.openAlTurnBuf.writeBytes(full);
                        }
                    }
                }
            }
            webSocket.request(1);
            return null;
        }

        @Override
        public CompletionStage<?> onText(WebSocket webSocket, CharSequence data, boolean last) {
            call.wsTextBuf.append(data);
            if (!last) {
                webSocket.request(1);
                return null;
            }
            String raw = call.wsTextBuf.toString();
            call.wsTextBuf.setLength(0);
            try {
                handleServerJson(JsonParser.parseString(raw).getAsJsonObject());
            } catch (Exception e) {
                SkufAddon.LOGGER.debug("[VoiceCall] bad JSON frame: {}", e.toString());
            }
            webSocket.request(1);
            return null;
        }

        @Override
        public CompletionStage<?> onClose(WebSocket webSocket, int statusCode, String reason) {
            if (!call.closing.get()) {
                cleanupCall(call, "[Бог А] Связь прервана (" + statusCode + ").");
            }
            return CompletableFuture.completedFuture(null);
        }

        @Override
        public void onError(WebSocket webSocket, Throwable error) {
            if (!call.closing.get()) {
                SkufAddon.LOGGER.warn("[VoiceCall] WS error: {}", error.toString());
                cleanupCall(call, "[Бог А] Ошибка связи в звонке.");
            }
        }

        private void handleServerJson(JsonObject obj) {
            String type = obj.has("type") ? obj.get("type").getAsString() : "";
            switch (type) {
                case "ready" -> {
                    call.model = obj.has("model") ? obj.get("model").getAsString() : "?";
                    call.voice = obj.has("voice") ? obj.get("voice").getAsString() : "Fenrir";
                    call.ready = true;
                    String modeRu = call.broadcastAll ? "общий" : "1-на-1";
                    deliverChatNotice(call, Component.literal(
                            "[Бог А] На линии (" + call.model + "/" + call.voice + ", режим: " + modeRu +
                                    "). Говори — перебивать можно. /boga hangup — сбросить.")
                            .withStyle(ChatFormatting.GREEN));
                }
                case "interrupted" -> {
                    if (call.svcStream != null) {
                        call.svcStream.flushForBargeIn();
                    }
                    synchronized (call.openAlTurnBuf) {
                        call.openAlTurnBuf.reset();
                    }
                }
                case "transcript" -> {
                    String role = obj.has("role") ? obj.get("role").getAsString() : "";
                    String text = obj.has("text") ? obj.get("text").getAsString() : "";
                    if ("user".equals(role) && !text.isBlank()) {
                        String pl = obj.has("player") ? obj.get("player").getAsString() : call.callerName;
                        deliverChatNotice(call, Component.literal("[Звонок] " + pl + ": " + text)
                                .withStyle(ChatFormatting.GRAY));
                    } else if ("assistant".equals(role)) {
                        if (!text.isBlank()) {
                            deliverChatNotice(call, Component.literal("[Звонок ← Бог А] " + text)
                                    .withStyle(ChatFormatting.AQUA));
                        }
                        if (call.svcStream != null) {
                            call.svcStream.markTurnBoundary("call_turn");
                        } else {
                            byte[] turnPcm;
                            synchronized (call.openAlTurnBuf) {
                                turnPcm = call.openAlTurnBuf.toByteArray();
                                call.openAlTurnBuf.reset();
                            }
                            if (turnPcm.length >= 2) {
                                UUID target = call.broadcastAll ? null : call.callerUuid;
                                Set<UUID> empty = Collections.emptySet();
                                call.server.execute(() -> VoiceNetwork.sendOpenAlFallback(
                                        call.server, target, empty, turnPcm, 24_000));
                            }
                        }
                    }
                }
                case "world_action", "world_actions" -> ObserverHttpClient.executeWorldActionEnvelope(call.server, obj);
                case "vision_request" -> {
                    call.server.execute(() -> {
                        ServerPlayer target = (call.broadcastAll && call.lastSpeaker != null &&
                                !call.lastSpeaker.isBlank()) ?
                                        call.server.getPlayerList().getPlayerByName(call.lastSpeaker) : null;
                        if (target == null) {
                            target = call.server.getPlayerList().getPlayer(call.callerUuid);
                        }
                        if (target == null || target.hasDisconnected()) {
                            JsonObject emptyFrame = new JsonObject();
                            emptyFrame.addProperty("type", "vision_frame");
                            emptyFrame.addProperty("error", "player_offline");
                            enqueueText(call, emptyFrame.toString());
                            return;
                        }
                        ServerVisionAssembler.requestForLiveCall(target,
                                (jpeg, snap) -> sendVisionFrame(call, jpeg, snap));
                    });
                }
                case "ended" -> {
                    String reason = obj.has("reason") ? obj.get("reason").getAsString() : "ended";
                    String msg = switch (reason) {
                        case "idle_timeout" -> "[Бог А] Звонок закрыт из-за тишины (idle timeout).";
                        case "max_duration" -> "[Бог А] Звонок завершён по лимиту времени.";
                        case "hangup" -> "[Бог А] Звонок завершён.";
                        default -> "[Бог А] Звонок завершён (" + reason + ").";
                    };
                    cleanupCall(call, msg);
                }
                case "error" -> {
                    String code = obj.has("code") ? obj.get("code").getAsString() : "error";
                    String detail = obj.has("detail") ? obj.get("detail").getAsString() : code;
                    cleanupCall(call, "[Бог А] Ошибка звонка: " + detail);
                }
                default -> {}
            }
        }
    }

    private static void sendVisionFrame(ActiveCall call, byte[] jpegBytes, @Nullable JsonObject snapshot) {
        if (call.closing.get() || call.ws == null || jpegBytes == null || jpegBytes.length == 0) {
            return;
        }
        JsonObject msg = new JsonObject();
        msg.addProperty("type", "vision_frame");
        msg.addProperty("jpeg_b64", Base64.getEncoder().encodeToString(jpegBytes));
        if (snapshot != null && snapshot.has("looking_at") && snapshot.get("looking_at").isJsonObject()) {
            JsonObject la = snapshot.getAsJsonObject("looking_at");
            String name = la.has("name") ? la.get("name").getAsString() : "";
            String id = la.has("id") ? la.get("id").getAsString() : "";
            if (!name.isEmpty() || !id.isEmpty()) {
                msg.addProperty("looking_at", name + (id.isEmpty() ? "" : " (" + id + ")"));
            }
        }
        if (snapshot != null && !snapshot.entrySet().isEmpty()) {
            msg.add("guide_snapshot", snapshot);
        }
        enqueueText(call, msg.toString());
    }
}
