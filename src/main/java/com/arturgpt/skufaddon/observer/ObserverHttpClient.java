package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.ChatFormatting;
import net.minecraft.core.BlockPos;
import net.minecraft.network.chat.Component;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerPlayer;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import org.jetbrains.annotations.Nullable;

import java.io.ByteArrayOutputStream;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Base64;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.ThreadLocalRandom;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;
import java.util.function.Consumer;
import java.util.stream.Stream;

/**
 * Тонкий HTTP-клиент: мод → Python sidecar.
 *
 * Важно: запросы идут в ФОНОВОМ потоке.
 * Поток сервера Minecraft (Server thread) нельзя блокировать на сеть —
 * иначе весь мир «замрёт» на время ответа Python/Azure.
 */
public final class ObserverHttpClient {

    private static volatile @Nullable String testBaseUrlOverride;
    private static volatile @Nullable Boolean testEnabledOverride;

    static void setTestEndpointOverride(@Nullable String baseUrl, @Nullable Boolean enabled) {
        testBaseUrlOverride = baseUrl;
        testEnabledOverride = enabled;
    }

    private static String effectiveBaseUrl() {
        String ov = testBaseUrlOverride;
        return ov != null ? ov : ObserverConfig.BASE_URL.get();
    }

    private static boolean isObserverEnabled() {
        Boolean ov = testEnabledOverride;
        return ov != null ? ov : ObserverConfig.ENABLED.get();
    }

    /**
     * HTTP/1.1 специально: с HTTP/2 Java HttpClient иногда доставляет
     * на локальный uvicorn пустое тело → FastAPI отвечает 422 Field required.
     */
    private static final HttpClient HTTP = HttpClient.newBuilder()
            .version(HttpClient.Version.HTTP_1_1)
            .connectTimeout(Duration.ofSeconds(2))
            .build();

    /** Один фоновый поток для join/death/и т.п. (не блокирует чат). */
    private static final ExecutorService WORKER = Executors.newSingleThreadExecutor(r -> {
        Thread t = new Thread(r, "skuf-observer-http");
        t.setDaemon(true);
        return t;
    });

    /**
     * Отдельный пул для чата: ответы без очереди за death/join и без кулдауна.
     * Несколько сообщений могут анализироваться параллельно.
     */
    private static final ExecutorService CHAT_WORKER = Executors.newCachedThreadPool(r -> {
        Thread t = new Thread(r, "skuf-observer-chat");
        t.setDaemon(true);
        return t;
    });

    /** Планировщик построчной стаккато-доставки реплик Бога А в игровой чат. */
    private static final ScheduledExecutorService STACCATO_SCHEDULER = Executors.newSingleThreadScheduledExecutor(r -> {
        Thread t = new Thread(r, "skuf-observer-staccato");
        t.setDaemon(true);
        return t;
    });

    /** Планировщик 2.5-секундного окна батчинга игровых событий (кроме чата). */
    private static final ScheduledExecutorService BATCH_SCHEDULER = Executors.newSingleThreadScheduledExecutor(r -> {
        Thread t = new Thread(r, "skuf-observer-batch");
        t.setDaemon(true);
        return t;
    });

    private static final int MAX_STACCATO_LINES = 10;
    private static final int MAX_PRIVATE_BUBBLES = 4;
    private static final int PRIVATE_LONG_LINE_THRESHOLD = 120;
    private static final long ACTION_BAR_WAIT_MS = 1500L;
    private static final AtomicInteger ACTIVE_CHAT_TURNS = new AtomicInteger(0);
    private static final ConcurrentHashMap<UUID, AtomicLong> PRIVATE_DELIVERY_GEN = new ConcurrentHashMap<>();
    private static final ConcurrentHashMap<UUID, Long> PRIVATE_SEQUENCE_PENDING = new ConcurrentHashMap<>();
    private static final AtomicLong PUBLIC_DELIVERY_GEN = new AtomicLong(0L);
    private static volatile boolean pendingWorldOrdersFlag = false;
    private static final long MAX_SPEECH_QUEUE_DELAY_MS = 20_000L;
    private static final Object SPEECH_QUEUE_LOCK = new Object();
    private static long nextSpeechFreeAtMs = 0L;

    static void resetSpeechQueueForTest() {
        synchronized (SPEECH_QUEUE_LOCK) {
            nextSpeechFreeAtMs = 0L;
        }
    }

    static long currentSpeechDelayMsForTest() {
        synchronized (SPEECH_QUEUE_LOCK) {
            return Math.max(0L, nextSpeechFreeAtMs - System.currentTimeMillis());
        }
    }

    static void reserveSpeechWindowMs(long durationMs) {
        if (durationMs <= 0L) {
            return;
        }
        synchronized (SPEECH_QUEUE_LOCK) {
            long now = System.currentTimeMillis();
            long base = Math.max(now, nextSpeechFreeAtMs);
            nextSpeechFreeAtMs = Math.min(now + MAX_SPEECH_QUEUE_DELAY_MS, base + durationMs);
        }
    }

    static long scheduleSynchronizedSpeechTurn(
                                               MinecraftServer server,
                                               long audioDurationMs,
                                               long preludeMs,
                                               Runnable deliverTextAndAudio) {
        long delayMs;
        long reserveMs = Math.max(0L, audioDurationMs) + Math.max(0L, preludeMs);
        synchronized (SPEECH_QUEUE_LOCK) {
            long now = System.currentTimeMillis();
            long startAt = Math.max(now, nextSpeechFreeAtMs);
            delayMs = Math.min(MAX_SPEECH_QUEUE_DELAY_MS, Math.max(0L, startAt - now));
            long effStart = now + delayMs;
            if (reserveMs > 0L) {
                nextSpeechFreeAtMs = Math.min(now + MAX_SPEECH_QUEUE_DELAY_MS, effStart + reserveMs);
            }
        }
        if (delayMs <= 0L) {
            server.execute(deliverTextAndAudio);
            return 0L;
        }
        STACCATO_SCHEDULER.schedule(() -> {
            if (server.isRunning()) {
                server.execute(deliverTextAndAudio);
            }
        }, delayMs, TimeUnit.MILLISECONDS);
        return delayMs;
    }

    public static boolean hasPendingWorldOrders() {
        return pendingWorldOrdersFlag;
    }

    /** Окно склейки каскадных событий (например, 3 взрыва УТ подряд) в один POST /events. */
    private static final long DEFAULT_BATCH_WINDOW_MS = 2500L;
    private static volatile long batchWindowMs = DEFAULT_BATCH_WINDOW_MS;
    private static final int MAX_BATCH_EVENTS = 8;

    private static final long CRITICAL_COOLDOWN_MS = 15_000L;
    private static final long NOTABLE_COOLDOWN_MS = 60_000L;

    public enum EventPriority {
        /** Критичные игровые события: F8-рапорт, взрыв/плавка скрытого УТ, смерть (15с кулдаун на категорию). */
        CRITICAL,
        /** Значимый прогресс: веха FTB Quests, ачивка, смена измерения (60с кулдаун на категорию). */
        NOTABLE,
        /** Обычные события: вход игрока (кулдаун из ObserverConfig.COOLDOWN_SECONDS). */
        ORDINARY
    }

    private static final Object BATCH_LOCK = new Object();
    private static final Map<String, Long> LAST_CATEGORY_MILLIS = new HashMap<>();
    private static final List<JsonObject> PENDING_EVENTS = new ArrayList<>();
    private static final Set<String> PENDING_TYPES = new HashSet<>();
    private static MinecraftServer pendingServer = null;
    private static JsonArray pendingOnline = new JsonArray();
    private static boolean flushScheduled = false;

    private ObserverHttpClient() {}

    /** Package-private хук для GameTests: позволяет сжать окно батчинга под unthrottled GameTestServer. */
    static void setBatchWindowMsForTest(long ms) {
        batchWindowMs = ms > 0 ? ms : DEFAULT_BATCH_WINDOW_MS;
    }

    /** Очистка очереди при остановке сервера. */
    public static void clearPendingOnShutdown() {
        synchronized (BATCH_LOCK) {
            PENDING_EVENTS.clear();
            PENDING_TYPES.clear();
            pendingServer = null;
            pendingOnline = new JsonArray();
            flushScheduled = false;
        }
    }

    private static long cooldownMsFor(EventPriority priority) {
        return switch (priority) {
            case CRITICAL -> CRITICAL_COOLDOWN_MS;
            case NOTABLE -> NOTABLE_COOLDOWN_MS;
            case ORDINARY -> ObserverConfig.COOLDOWN_SECONDS.get() * 1000L;
        };
    }

    /**
     * Отправить одно событие и (если Python вернул comment) написать его в чат.
     *
     * @param important если true — приоритет NOTABLE (60с), иначе ORDINARY (из конфига)
     */
    public static void sendEventAndAnnounce(
                                            MinecraftServer server,
                                            ServerPlayer player,
                                            String type,
                                            JsonObject payload,
                                            boolean important) {
        sendEventAndAnnounce(server, player, type, payload, important, false);
    }

    /**
     * @param alwaysAnalyze true = чат: без кулдауна и батчинга, сразу в отдельном пуле
     */
    public static void sendEventAndAnnounce(
                                            MinecraftServer server,
                                            ServerPlayer player,
                                            String type,
                                            JsonObject payload,
                                            boolean important,
                                            boolean alwaysAnalyze) {
        if (!isObserverEnabled() || server == null || player == null) {
            return;
        }
        if (!alwaysAnalyze) {
            EventPriority prio = important ? EventPriority.NOTABLE : EventPriority.ORDINARY;
            sendWorldEvent(
                    server,
                    player,
                    type,
                    payload,
                    prio,
                    player.blockPosition(),
                    player.level().dimension().location().toString());
            return;
        }

        JsonArray online = captureOnlinePlayers(server);
        JsonObject event = buildEventObject(
                player.getGameProfile().getName(),
                type,
                payload,
                player.level().dimension().location().toString(),
                player.blockPosition());
        JsonArray events = new JsonArray();
        events.add(event);

        postEventsAsync(server, CHAT_WORKER, events, online, "chat", null);
    }

    /**
     * Отправить приватное сообщение в ЛС Богу А (@а / /boga dm):
     * ответ [ЛС ← Бог А] и голос вернутся строго отправителю.
     */
    public static void sendPrivateChatEvent(
                                            MinecraftServer server,
                                            ServerPlayer player,
                                            String message,
                                            @Nullable JsonObject guideSnapshot) {
        if (!isObserverEnabled() || server == null || player == null || message == null || message.isBlank()) {
            return;
        }
        sendPrivateChatEventPayload(server, player.getGameProfile().getName(), player.getUUID(), message,
                guideSnapshot);
    }

    static void sendPrivateChatEventPayload(
                                            MinecraftServer server,
                                            String playerName,
                                            UUID playerUuid,
                                            String message,
                                            @Nullable JsonObject guideSnapshot) {
        if (!isObserverEnabled() || server == null || message == null || message.isBlank()) {
            return;
        }
        JsonObject payload = new JsonObject();
        payload.addProperty("message", message.trim());
        payload.addProperty("private", true);
        payload.addProperty("recipient", playerName);
        if (DmChatNetwork.isDmTtsEnabled(playerUuid)) {
            payload.addProperty("tts", true);
        }
        if (guideSnapshot != null) {
            payload.add("guide_snapshot", guideSnapshot);
        }
        payload.add("online_player_states", ObserverEvents.captureOnlinePlayerStates(server));
        JsonArray online = captureOnlinePlayers(server);
        String dim = "minecraft:overworld";
        BlockPos pos = BlockPos.ZERO;
        ServerPlayer live = server.getPlayerList().getPlayer(playerUuid);
        if (live != null) {
            dim = live.level().dimension().location().toString();
            pos = live.blockPosition();
        }
        JsonObject event = buildEventObject(playerName, "chat", payload, dim, pos);
        JsonArray events = new JsonArray();
        events.add(event);
        postEventsAsync(server, CHAT_WORKER, events, online, "dm:" + playerName, playerUuid);
    }

    /**
     * Отправить речевой фрагмент (16 kHz WAV из Simple Voice Chat) в Python /voice/input (STT + wake-word + Bog A).
     */
    public static void sendVoiceInputAsync(
                                           MinecraftServer server,
                                           ServerPlayer player,
                                           byte[] wavBytes,
                                           boolean whispering,
                                           VoiceMicManager.MicMode micMode) {
        if (!isObserverEnabled() || server == null || player == null ||
                wavBytes == null || wavBytes.length <= 44) {
            return;
        }
        final String pName = player.getGameProfile().getName();
        final UUID pUuid = player.getUUID();
        final String dim = player.level().dimension().location().toString();
        final BlockPos pPos = player.blockPosition();
        server.execute(() -> {
            ServerPlayer sp = server.getPlayerList().getPlayer(pUuid);
            if (sp == null) {
                sendVoiceInputPayload(server, pName, pUuid, wavBytes, whispering, micMode, dim, pPos, null);
                return;
            }
            ServerVisionAssembler.requestClientGuiTelemetry(sp, 250L, clientGui -> {
                JsonObject sceneSnap = ObserverGuideContext.captureSceneTelemetry(sp);
                ServerVisionAssembler.mergeClientGui(sceneSnap, clientGui);
                sendVoiceInputPayload(
                        server,
                        pName,
                        pUuid,
                        wavBytes,
                        whispering,
                        micMode,
                        dim,
                        pPos,
                        sceneSnap);
            });
        });
    }

    static void sendVoiceInputPayload(
                                      MinecraftServer server,
                                      String playerName,
                                      UUID playerUuid,
                                      byte[] wavBytes,
                                      boolean whispering,
                                      VoiceMicManager.MicMode micMode,
                                      String dimension,
                                      BlockPos pos) {
        sendVoiceInputPayload(
                server,
                playerName,
                playerUuid,
                wavBytes,
                whispering,
                micMode,
                dimension,
                pos,
                null);
    }

    static void sendVoiceInputPayload(
                                      MinecraftServer server,
                                      String playerName,
                                      UUID playerUuid,
                                      byte[] wavBytes,
                                      boolean whispering,
                                      VoiceMicManager.MicMode micMode,
                                      String dimension,
                                      BlockPos pos,
                                      @Nullable JsonObject guideSnapshot) {
        if (!isObserverEnabled() || server == null || wavBytes == null || wavBytes.length <= 44) {
            return;
        }
        String baseUrl = effectiveBaseUrl();
        String apiKey = ObserverConfig.API_KEY.get();
        int timeoutSec = ObserverConfig.REQUEST_TIMEOUT_SECONDS.get();

        JsonObject body = new JsonObject();
        body.addProperty("player", playerName);
        body.addProperty("wav_b64", Base64.getEncoder().encodeToString(wavBytes));
        body.addProperty("whispering", whispering);
        body.addProperty("mic_mode", (micMode != null ? micMode : VoiceMicManager.MicMode.WAKE).code());
        body.add("online_players", captureOnlinePlayers(server));
        body.add("online_player_states", ObserverEvents.captureOnlinePlayerStates(server));
        body.addProperty("dimension", dimension != null ? dimension : "minecraft:overworld");
        body.add("pos", posArray(pos.getX(), pos.getY(), pos.getZ()));
        if (guideSnapshot != null) {
            body.add("guide_snapshot", guideSnapshot);
        }

        byte[] jsonBytes = body.toString().getBytes(StandardCharsets.UTF_8);

        CHAT_WORKER.execute(() -> {
            String streamUrl = trimSlash(baseUrl) + "/voice/input/stream";
            try {
                SkufAddon.LOGGER.info(
                        "[Observer] POST {} [player={}, whisper={}, {} bytes]",
                        streamUrl,
                        playerName,
                        whispering,
                        jsonBytes.length);
                HttpRequest.Builder req = HttpRequest.newBuilder()
                        .uri(URI.create(streamUrl))
                        .timeout(Duration.ofSeconds(timeoutSec))
                        .header("Content-Type", "application/json; charset=utf-8")
                        .POST(HttpRequest.BodyPublishers.ofByteArray(jsonBytes));
                if (apiKey != null && !apiKey.isBlank()) {
                    req.header("Authorization", "Bearer " + apiKey);
                }

                HttpResponse<Stream<String>> streamResp = HTTP.send(req.build(), HttpResponse.BodyHandlers.ofLines());
                if (streamResp.statusCode() == 404) {
                    try (Stream<String> ignoredLines = streamResp.body()) {
                        // Backwards-compatible fallback to unary /voice/input
                    }
                    sendVoiceInputUnary(server, trimSlash(baseUrl) + "/voice/input", apiKey, timeoutSec, jsonBytes,
                            playerName, playerUuid);
                    return;
                }
                if (streamResp.statusCode() < 200 || streamResp.statusCode() >= 300) {
                    String errBody;
                    try (Stream<String> lines = streamResp.body()) {
                        errBody = lines.limit(5).reduce("", (a, b) -> a + b);
                    }
                    SkufAddon.LOGGER.warn(
                            "[Observer] /voice/input/stream returned HTTP {}: {}",
                            streamResp.statusCode(),
                            errBody);
                    return;
                }
                try (Stream<String> lines = streamResp.body()) {
                    consumeVoiceInputStream(server, lines, playerName, playerUuid, whispering);
                }
            } catch (Exception e) {
                SkufAddon.LOGGER.warn("[Observer] /voice/input/stream failed: {}", e.toString());
            }
        });
    }

    private static void sendVoiceInputUnary(
                                            MinecraftServer server,
                                            String endpointUrl,
                                            @Nullable String apiKey,
                                            int timeoutSec,
                                            byte[] jsonBytes,
                                            String playerName,
                                            UUID playerUuid) throws Exception {
        HttpRequest.Builder req = HttpRequest.newBuilder()
                .uri(URI.create(endpointUrl))
                .timeout(Duration.ofSeconds(timeoutSec))
                .header("Content-Type", "application/json; charset=utf-8")
                .POST(HttpRequest.BodyPublishers.ofByteArray(jsonBytes));
        if (apiKey != null && !apiKey.isBlank()) {
            req.header("Authorization", "Bearer " + apiKey);
        }
        HttpResponse<String> response = HTTP.send(req.build(), HttpResponse.BodyHandlers.ofString());
        if (response.statusCode() < 200 || response.statusCode() >= 300) {
            SkufAddon.LOGGER.warn(
                    "[Observer] /voice/input returned HTTP {}: {}",
                    response.statusCode(),
                    response.body());
            return;
        }
        announceVoiceInputResponse(server, response.body(), playerName, playerUuid);
    }

    private static void consumeVoiceInputStream(
                                                MinecraftServer server,
                                                Stream<String> lines,
                                                String playerName,
                                                UUID playerUuid,
                                                boolean defaultPrivate) {
        final boolean[] isPrivateHolder = { defaultPrivate };
        final SvcVoiceBridge.StreamHandle[] svcStream = { null };
        final boolean[] streamInitAttempted = { false };
        final ByteArrayOutputStream openAlFallbackBuf = new ByteArrayOutputStream();
        final int[] fallbackSampleRate = { 24_000 };

        try {
            lines.forEach(line -> {
                String trimmed = (line == null) ? "" : line.trim();
                if (trimmed.isEmpty()) {
                    return;
                }
                JsonObject obj;
                try {
                    obj = JsonParser.parseString(trimmed).getAsJsonObject();
                } catch (Exception e) {
                    SkufAddon.LOGGER.warn("[Observer] Malformed NDJSON line in /voice/input/stream: {}", trimmed);
                    return;
                }
                String type = extractNullableString(obj, "type");
                if (type == null) {
                    announceVoiceInputResponse(server, trimmed, playerName, playerUuid);
                    return;
                }
                switch (type) {
                    case "meta" -> {
                        boolean triggered = obj.has("triggered") && !obj.get("triggered").isJsonNull() &&
                                obj.get("triggered").getAsBoolean();
                        if (!triggered) {
                            return;
                        }
                        if (obj.has("private") && !obj.get("private").isJsonNull()) {
                            isPrivateHolder[0] = obj.get("private").getAsBoolean();
                        }
                        String transcript = extractNullableString(obj, "transcript");
                        if (transcript != null && !transcript.isBlank()) {
                            announceTranscriptOnly(server, transcript.trim(), playerName, playerUuid,
                                    isPrivateHolder[0]);
                        }
                        boolean visionReq = obj.has("vision_request") && !obj.get("vision_request").isJsonNull() &&
                                obj.get("vision_request").getAsBoolean();
                        if (visionReq && transcript != null && !transcript.isBlank()) {
                            final String visionMsg = transcript.trim();
                            final boolean privVision = isPrivateHolder[0];
                            server.execute(() -> {
                                ServerPlayer sp = server.getPlayerList().getPlayer(playerUuid);
                                if (sp != null && !sp.hasDisconnected()) {
                                    ServerVisionAssembler.requestFromChat(sp, visionMsg, privVision);
                                }
                            });
                        }
                    }
                    case "text" -> {
                        String comment = extractNullableString(obj, "comment");
                        boolean isInterjection = obj.has("interjection") && !obj.get("interjection").isJsonNull() &&
                                obj.get("interjection").getAsBoolean();
                        if (comment != null && !comment.isBlank()) {
                            boolean priv = isPrivateHolder[0];
                            boolean hasVoice = !isInterjection &&
                                    (streamInitAttempted[0] || openAlFallbackBuf.size() >= 2);
                            server.execute(() -> {
                                if (priv) {
                                    sendPrivate(server, playerUuid, comment, !isInterjection, hasVoice);
                                } else {
                                    broadcast(server, comment, hasVoice);
                                }
                            });
                        }
                    }
                    case "audio" -> {
                        if (!VoiceNetwork.isVoiceEnabled()) {
                            return;
                        }
                        byte[] pcm = decodeBase64Safely(extractNullableString(obj, "pcm_b64"));
                        if (pcm == null || pcm.length < 2) {
                            return;
                        }
                        int sr = (obj.has("sample_rate") && !obj.get("sample_rate").isJsonNull()) ?
                                obj.get("sample_rate").getAsInt() : 24_000;
                        fallbackSampleRate[0] = sr;
                        reserveSpeechWindowMs(VoicePcmCodec.estimateDurationMs(pcm.length, sr));
                        if (!streamInitAttempted[0]) {
                            streamInitAttempted[0] = true;
                            svcStream[0] = openSvcStreamSafely(server, playerUuid, isPrivateHolder[0]);
                        }
                        if (svcStream[0] != null) {
                            svcStream[0].pushPcm(pcm, sr);
                        }
                        if (needOpenAlFallback(server, svcStream[0], isPrivateHolder[0], playerUuid)) {
                            openAlFallbackBuf.write(pcm, 0, pcm.length);
                        }
                    }
                    case "world_action", "world_actions" -> executeWorldActionEnvelope(server, obj);
                    case "done" -> {
                        // Finished normally; cleanup handled in finally
                    }
                    default -> {}
                }
            });
        } finally {
            SvcVoiceBridge.StreamHandle handle = svcStream[0];
            if (handle != null) {
                handle.finish();
            }
            if (openAlFallbackBuf.size() >= 2) {
                byte[] fullPcm = openAlFallbackBuf.toByteArray();
                int sr = fallbackSampleRate[0];
                boolean priv = isPrivateHolder[0];
                Set<UUID> delivered = (handle != null) ? handle.deliveredPlayers() : Collections.emptySet();
                server.execute(() -> VoiceNetwork.sendOpenAlFallback(
                        server,
                        priv ? playerUuid : null,
                        delivered,
                        fullPcm,
                        sr));
            }
            clearPrivateStatusIfIdle(server, playerUuid);
        }
    }

    private static void clearPrivateStatusIfIdle(MinecraftServer server, @Nullable UUID playerUuid) {
        if (playerUuid == null || !server.isRunning() || PRIVATE_SEQUENCE_PENDING.containsKey(playerUuid)) {
            return;
        }
        server.execute(() -> {
            if (PRIVATE_SEQUENCE_PENDING.containsKey(playerUuid)) {
                return;
            }
            ServerPlayer sp = server.getPlayerList().getPlayer(playerUuid);
            if (sp != null && !sp.hasDisconnected()) {
                DmChatNetwork.pushStatus(sp, false);
            }
        });
    }

    private static void announceTranscriptOnly(
                                               MinecraftServer server,
                                               String transcript,
                                               String playerName,
                                               UUID playerUuid,
                                               boolean isPrivate) {
        server.execute(() -> {
            if (isPrivate) {
                ServerPlayer target = server.getPlayerList().getPlayer(playerUuid);
                if (target != null && !target.hasDisconnected()) {
                    long nowSec = System.currentTimeMillis() / 1000L;
                    DmChatNetwork.pushMessage(
                            target,
                            new DmChatNetwork.DmEntry(0L, false, true, nowSec, transcript),
                            true);
                    DmChatNetwork.pushStatus(target, true);
                }
                return;
            }
            Component line = Component.literal("[Голос] " + playerName + ": " + transcript)
                    .withStyle(ChatFormatting.GRAY);
            for (ServerPlayer p : server.getPlayerList().getPlayers()) {
                p.sendSystemMessage(line);
            }
        });
    }

    @Nullable
    private static SvcVoiceBridge.StreamHandle openSvcStreamSafely(
                                                                   MinecraftServer server,
                                                                   UUID playerUuid,
                                                                   boolean isPrivate) {
        if (!SvcVoiceBridge.isSvcActive()) {
            return null;
        }
        try {
            return CompletableFuture.supplyAsync(() -> {
                if (isPrivate) {
                    ServerPlayer target = server.getPlayerList().getPlayer(playerUuid);
                    return (target != null && !target.hasDisconnected()) ?
                            SvcVoiceBridge.openPrivateStream(target) : null;
                }
                return SvcVoiceBridge.openBroadcastStream(server);
            }, server).get(2, TimeUnit.SECONDS);
        } catch (Exception e) {
            SkufAddon.LOGGER.debug("[Observer] openSvcStreamSafely fallback to OpenAL: {}", e.toString());
            return null;
        }
    }

    private static boolean needOpenAlFallback(
                                              MinecraftServer server,
                                              @Nullable SvcVoiceBridge.StreamHandle handle,
                                              boolean isPrivate,
                                              UUID playerUuid) {
        if (handle == null) {
            return true;
        }
        if (isPrivate) {
            return !handle.deliveredPlayers().contains(playerUuid);
        }
        return handle.deliveredPlayers().size() < server.getPlayerList().getPlayerCount();
    }

    private static void announceVoiceInputResponse(
                                                   MinecraftServer server,
                                                   String responseBody,
                                                   String playerName,
                                                   UUID playerUuid) {
        JsonObject parsed = JsonParser.parseString(responseBody).getAsJsonObject();
        executeWorldActionEnvelope(server, parsed);
        boolean triggered = parsed.has("triggered") && !parsed.get("triggered").isJsonNull() &&
                parsed.get("triggered").getAsBoolean();
        if (!triggered) {
            return;
        }
        String transcript = extractNullableString(parsed, "transcript");
        boolean visionReq = parsed.has("vision_request") && !parsed.get("vision_request").isJsonNull() &&
                parsed.get("vision_request").getAsBoolean();
        if (visionReq && transcript != null && !transcript.isBlank()) {
            final String visionMsg = transcript.trim();
            final boolean privFlag = parsed.has("private") && !parsed.get("private").isJsonNull() &&
                    parsed.get("private").getAsBoolean();
            announceTranscriptOnly(server, visionMsg, playerName, playerUuid, privFlag);
            server.execute(() -> {
                ServerPlayer sp = server.getPlayerList().getPlayer(playerUuid);
                if (sp != null && !sp.hasDisconnected()) {
                    ServerVisionAssembler.requestFromChat(sp, visionMsg, privFlag);
                }
            });
            return;
        }
        String comment = extractNullableString(parsed, "comment");
        boolean isPrivate = parsed.has("private") && !parsed.get("private").isJsonNull() &&
                parsed.get("private").getAsBoolean();
        String audioB64 = extractNullableString(parsed, "audio_pcm_b64");
        int sampleRate = parsed.has("audio_sample_rate") && !parsed.get("audio_sample_rate").isJsonNull() ?
                parsed.get("audio_sample_rate").getAsInt() : 24_000;
        byte[] pcmBytes = decodeBase64Safely(audioB64);

        server.execute(() -> {
            if (isPrivate) {
                ServerPlayer target = server.getPlayerList().getPlayer(playerUuid);
                if (target == null || target.hasDisconnected()) {
                    return; // Шёпот оффлайн-игрока не сливаем в общий чат
                }
                if (transcript != null && !transcript.isBlank()) {
                    long nowSec = System.currentTimeMillis() / 1000L;
                    DmChatNetwork.pushMessage(
                            target,
                            new DmChatNetwork.DmEntry(0L, false, true, nowSec, transcript.trim()),
                            true);
                }
                if (comment != null && !comment.isBlank()) {
                    sendPrivate(server, playerUuid, comment, true, pcmBytes != null);
                } else {
                    DmChatNetwork.pushStatus(target, false);
                }
                if (pcmBytes != null) {
                    VoiceNetwork.sendPcmToPlayer(target, pcmBytes, sampleRate);
                }
                return;
            }

            if (transcript != null && !transcript.isBlank()) {
                Component line = Component.literal("[Голос] " + playerName + ": " + transcript.trim())
                        .withStyle(ChatFormatting.GRAY);
                for (ServerPlayer p : server.getPlayerList().getPlayers()) {
                    p.sendSystemMessage(line);
                }
            }
            if (comment != null && !comment.isBlank()) {
                broadcast(server, comment);
            }
            if (pcmBytes != null) {
                VoiceNetwork.broadcastPcm(server, pcmBytes, sampleRate);
            }
        });
    }

    /**
     * Отправить кадр экрана (Vision) + серверный снимок looking_at без буферизации.
     */
    public static void sendVisionEvent(
                                       MinecraftServer server,
                                       ServerPlayer player,
                                       @Nullable String caption,
                                       byte[] jpegBytes,
                                       @Nullable JsonObject guideSnapshot) {
        if (!isObserverEnabled() || server == null || player == null ||
                jpegBytes == null || jpegBytes.length == 0) {
            return;
        }
        JsonObject payload = new JsonObject();
        if (caption != null && !caption.isBlank()) {
            payload.addProperty("caption", caption.trim());
        }
        payload.addProperty("image_mime", "image/jpeg");
        payload.addProperty("image_b64", Base64.getEncoder().encodeToString(jpegBytes));
        if (guideSnapshot != null) {
            payload.add("guide_snapshot", guideSnapshot);
        }
        payload.add("online_player_states", ObserverEvents.captureOnlinePlayerStates(server));
        sendEventAndAnnounce(server, player, "vision", payload, false, true);
    }

    /**
     * Тихий авто-скрин игрока: отправляет vision(auto_peek=true) для персонального ЛС в F7 / HUD-оверлей.
     */
    public static void sendAutoPeekVisionEvent(
                                               MinecraftServer server,
                                               ServerPlayer player,
                                               @Nullable String reason,
                                               boolean force,
                                               byte[] jpegBytes,
                                               @Nullable JsonObject guideSnapshot) {
        if (!isObserverEnabled() || server == null || player == null ||
                jpegBytes == null || jpegBytes.length == 0) {
            return;
        }
        JsonObject payload = new JsonObject();
        payload.addProperty("auto_peek", true);
        payload.addProperty("force_peek", force);
        payload.addProperty("proactive_mode", DmChatNetwork.getProactiveMode(player.getUUID()));
        if (reason != null && !reason.isBlank()) {
            payload.addProperty("peek_reason", reason.trim());
        }
        payload.addProperty("image_mime", "image/jpeg");
        payload.addProperty("image_b64", Base64.getEncoder().encodeToString(jpegBytes));
        if (guideSnapshot != null) {
            payload.add("guide_snapshot", guideSnapshot);
        }
        payload.add("online_player_states", ObserverEvents.captureOnlinePlayerStates(server));
        sendEventAndAnnounce(server, player, "vision", payload, false, true);
    }

    /**
     * Отправить server_pulse в обход 5-минутного ORDINARY-кулдауна (периодичностью управляет Python StorytellerPacer).
     */
    public static void sendProactivePulseEvent(
                                               MinecraftServer server,
                                               @Nullable ServerPlayer targetPlayer,
                                               JsonObject payload,
                                               boolean force) {
        long cooldownMs = force ? 0L : 45_000L;
        BlockPos pos = targetPlayer != null ? targetPlayer.blockPosition() : BlockPos.ZERO;
        String dim = targetPlayer != null ? targetPlayer.level().dimension().location().toString() :
                "minecraft:overworld";
        sendImmediateWorldEvent(
                server,
                targetPlayer,
                "server_pulse",
                payload,
                force ? "server_pulse_force" : "server_pulse",
                cooldownMs,
                pos,
                dim);
    }

    /** Отправить приватный кадр экрана (из кнопки «Глянь» окна F7) строго в личку игроку. */
    public static void sendPrivateVisionEvent(
                                              MinecraftServer server,
                                              ServerPlayer player,
                                              @Nullable String caption,
                                              byte[] jpegBytes,
                                              @Nullable JsonObject guideSnapshot) {
        if (!isObserverEnabled() || server == null || player == null ||
                jpegBytes == null || jpegBytes.length == 0) {
            return;
        }
        String playerName = player.getGameProfile().getName();
        JsonObject payload = new JsonObject();
        payload.addProperty("private", true);
        payload.addProperty("recipient", playerName);
        if (DmChatNetwork.isDmTtsEnabled(player.getUUID())) {
            payload.addProperty("tts", true);
        }
        if (caption != null && !caption.isBlank()) {
            payload.addProperty("caption", caption.trim());
        }
        payload.addProperty("image_mime", "image/jpeg");
        payload.addProperty("image_b64", Base64.getEncoder().encodeToString(jpegBytes));
        if (guideSnapshot != null) {
            payload.add("guide_snapshot", guideSnapshot);
        }
        payload.add("online_player_states", ObserverEvents.captureOnlinePlayerStates(server));
        DmChatNetwork.pushStatus(player, true);
        JsonObject event = buildEventObject(
                playerName,
                "vision",
                payload,
                player.level().dimension().location().toString(),
                player.blockPosition());
        JsonArray events = new JsonArray();
        events.add(event);
        postEventsAsync(server, CHAT_WORKER, events, captureOnlinePlayers(server), "dm-vision:" + playerName,
                player.getUUID());
    }

    /**
     * Отправить игровое событие с 2.5-секундным батчингом и per-category кулдауном.
     * Допускает {@code player == null} (например, взрыв машины вдали от игроков).
     */
    /** Немедленная отправка критичного события (например, F8-рапорта на самого Бога А) в обход батч-окна. */
    public static void sendImmediateWorldEvent(
                                               MinecraftServer server,
                                               @Nullable ServerPlayer player,
                                               String type,
                                               JsonObject payload,
                                               String cooldownKey,
                                               long cooldownMs,
                                               @Nullable BlockPos pos,
                                               @Nullable String dimension) {
        if (!isObserverEnabled() || server == null) {
            return;
        }
        long now = System.currentTimeMillis();
        synchronized (BATCH_LOCK) {
            Long lastTs = LAST_CATEGORY_MILLIS.get(cooldownKey);
            if (lastTs != null && (now - lastTs) < cooldownMs) {
                SkufAddon.LOGGER.info(
                        "[Observer] skipped immediate '{}' event (cooldown {}s active)",
                        cooldownKey,
                        cooldownMs / 1000L);
                return;
            }
            LAST_CATEGORY_MILLIS.put(cooldownKey, now);
        }
        String playerName = player != null ? player.getGameProfile().getName() : "кто-то";
        String dim = dimension != null ? dimension :
                (player != null ? player.level().dimension().location().toString() : "minecraft:overworld");
        BlockPos eventPos = pos != null ? pos : (player != null ? player.blockPosition() : BlockPos.ZERO);
        JsonArray events = new JsonArray();
        events.add(buildEventObject(playerName, type, payload, dim, eventPos));
        postEventsAsync(server, WORKER, events, captureOnlinePlayers(server), "immediate:" + type, null);
    }

    public static void sendWorldEvent(
                                      MinecraftServer server,
                                      @Nullable ServerPlayer player,
                                      String type,
                                      JsonObject payload,
                                      EventPriority priority,
                                      @Nullable BlockPos pos,
                                      @Nullable String dimension) {
        if (!isObserverEnabled() || server == null) {
            return;
        }
        String playerName = player != null ? player.getGameProfile().getName() : "кто-то";
        String dim = dimension != null ? dimension :
                (player != null ? player.level().dimension().location().toString() : "minecraft:overworld");
        BlockPos eventPos = pos != null ? pos : (player != null ? player.blockPosition() : BlockPos.ZERO);

        JsonObject event = buildEventObject(playerName, type, payload, dim, eventPos);
        JsonArray onlineSnapshot = captureOnlinePlayers(server);

        long now = System.currentTimeMillis();
        long cooldownMs = cooldownMsFor(priority);

        boolean shouldScheduleFlush = false;
        synchronized (BATCH_LOCK) {
            boolean sameTypeInOpenBatch = flushScheduled && PENDING_TYPES.contains(type);
            if (!sameTypeInOpenBatch) {
                Long lastTs = LAST_CATEGORY_MILLIS.get(type);
                if (lastTs != null && (now - lastTs) < cooldownMs) {
                    SkufAddon.LOGGER.info(
                            "[Observer] skipped '{}' event (category cooldown {}s active)",
                            type,
                            cooldownMs / 1000L);
                    return;
                }
                LAST_CATEGORY_MILLIS.put(type, now);
            }
            if (PENDING_EVENTS.size() < MAX_BATCH_EVENTS) {
                PENDING_EVENTS.add(event);
                PENDING_TYPES.add(type);
            }
            pendingServer = server;
            pendingOnline = onlineSnapshot;
            if (!flushScheduled) {
                flushScheduled = true;
                shouldScheduleFlush = true;
            }
        }

        if (shouldScheduleFlush) {
            BATCH_SCHEDULER.schedule(ObserverHttpClient::flushPendingEvents, batchWindowMs, TimeUnit.MILLISECONDS);
        }
    }

    private static void flushPendingEvents() {
        MinecraftServer server;
        JsonArray events = new JsonArray();
        JsonArray online;
        synchronized (BATCH_LOCK) {
            flushScheduled = false;
            if (PENDING_EVENTS.isEmpty() || pendingServer == null) {
                PENDING_EVENTS.clear();
                PENDING_TYPES.clear();
                return;
            }
            server = pendingServer;
            online = pendingOnline;
            for (JsonObject ev : PENDING_EVENTS) {
                events.add(ev);
            }
            PENDING_EVENTS.clear();
            PENDING_TYPES.clear();
        }
        if (!server.isRunning()) {
            return;
        }
        postEventsAsync(server, WORKER, events, online, "batch(" + events.size() + ")", null);
    }

    private static JsonArray captureOnlinePlayers(MinecraftServer server) {
        JsonArray online = new JsonArray();
        for (ServerPlayer p : server.getPlayerList().getPlayers()) {
            online.add(p.getGameProfile().getName());
        }
        return online;
    }

    private static JsonObject buildEventObject(
                                               String playerName,
                                               String type,
                                               @Nullable JsonObject payload,
                                               String dimension,
                                               BlockPos pos) {
        JsonObject event = new JsonObject();
        event.addProperty("event_id", UUID.randomUUID().toString());
        event.addProperty("timestamp", System.currentTimeMillis() / 1000.0);
        event.addProperty("player", playerName);
        event.addProperty("type", type);
        event.add("payload", payload != null ? payload : new JsonObject());
        event.addProperty("dimension", dimension);
        event.add("pos", posArray(pos.getX(), pos.getY(), pos.getZ()));
        return event;
    }

    private static void postEventsAsync(
                                        MinecraftServer server,
                                        ExecutorService executor,
                                        JsonArray events,
                                        JsonArray online,
                                        String tag,
                                        @Nullable UUID privateRecipientUuid) {
        String baseUrl = effectiveBaseUrl();
        String apiKey = ObserverConfig.API_KEY.get();

        JsonObject body = new JsonObject();
        body.add("events", events);
        body.add("online_players", online);

        byte[] jsonBytes = body.toString().getBytes(StandardCharsets.UTF_8);

        int activeNow = ACTIVE_CHAT_TURNS.incrementAndGet();
        ScheduledFuture<?> waitCue = null;
        if (privateRecipientUuid != null) {
            final String cueText = activeNow > 1 ? "Бог А ща занят, погодь..." : "Бог А чето строчит...";
            waitCue = STACCATO_SCHEDULER.schedule(() -> {
                if (server.isRunning()) {
                    server.execute(() -> {
                        ServerPlayer target = server.getPlayerList().getPlayer(privateRecipientUuid);
                        if (target != null && !target.hasDisconnected()) {
                            target.displayClientMessage(
                                    Component.literal(cueText).withStyle(ChatFormatting.GRAY),
                                    true);
                        }
                    });
                }
            }, ACTION_BAR_WAIT_MS, TimeUnit.MILLISECONDS);
        }

        final ScheduledFuture<?> finalWaitCue = waitCue;
        executor.execute(() -> {
            try {
                int timeoutSec = ObserverConfig.REQUEST_TIMEOUT_SECONDS.get();
                String trimmedBase = trimSlash(baseUrl);
                SkufAddon.LOGGER.info(
                        "[Observer] POST {}/events/stream [{}] ({} bytes, timeout {}s)",
                        trimmedBase,
                        tag,
                        jsonBytes.length,
                        timeoutSec);

                HttpResponse<Stream<String>> streamResp = HTTP.send(
                        buildEventsPostRequest(trimmedBase + "/events/stream", apiKey, timeoutSec, jsonBytes),
                        HttpResponse.BodyHandlers.ofLines());
                int streamCode = streamResp.statusCode();
                if (streamCode == 404 || streamCode == 405 || streamCode == 501) {
                    HttpResponse<String> unaryResp = HTTP.send(
                            buildEventsPostRequest(trimmedBase + "/events", apiKey, timeoutSec, jsonBytes),
                            HttpResponse.BodyHandlers.ofString());
                    if (unaryResp.statusCode() < 200 || unaryResp.statusCode() >= 300) {
                        SkufAddon.LOGGER.warn(
                                "[Observer] Python returned HTTP {}: {}",
                                unaryResp.statusCode(),
                                unaryResp.body());
                        return;
                    }
                    announceEventsResponse(server, unaryResp.body(), true, privateRecipientUuid);
                    return;
                }
                if (streamCode < 200 || streamCode >= 300) {
                    SkufAddon.LOGGER.warn("[Observer] Python /events/stream returned HTTP {}", streamCode);
                    return;
                }
                try (Stream<String> lines = streamResp.body()) {
                    consumeEventsStreamLines(lines, (comment, isInterjection, rawLine) -> {
                        if (isInterjection) {
                            if (finalWaitCue != null) {
                                finalWaitCue.cancel(false);
                            }
                            announceInterjectionLine(server, rawLine, comment, privateRecipientUuid);
                        } else {
                            announceEventsResponse(server, rawLine, true, privateRecipientUuid);
                        }
                    });
                }
            } catch (Exception e) {
                // Fail-open: игра живёт, даже если Python выключен
                SkufAddon.LOGGER.warn("[Observer] Failed to reach Python sidecar: {}", e.toString());
            } finally {
                ACTIVE_CHAT_TURNS.decrementAndGet();
                if (finalWaitCue != null) {
                    finalWaitCue.cancel(false);
                }
                clearPrivateStatusIfIdle(server, privateRecipientUuid);
            }
        });
    }

    private static HttpRequest buildEventsPostRequest(
                                                      String url,
                                                      @Nullable String apiKey,
                                                      int timeoutSec,
                                                      byte[] jsonBytes) {
        HttpRequest.Builder req = HttpRequest.newBuilder()
                .uri(URI.create(url))
                .timeout(Duration.ofSeconds(timeoutSec))
                .header("Content-Type", "application/json; charset=utf-8")
                .POST(HttpRequest.BodyPublishers.ofByteArray(jsonBytes));
        if (apiKey != null && !apiKey.isBlank()) {
            req.header("Authorization", "Bearer " + apiKey);
        }
        return req.build();
    }

    @FunctionalInterface
    interface EventsStreamLineConsumer {

        void onLine(String comment, boolean isInterjection, String rawLine);
    }

    static void consumeEventsStreamLines(Stream<String> lines, EventsStreamLineConsumer consumer) {
        if (lines == null || consumer == null) {
            return;
        }
        lines.forEach(line -> {
            String trimmed = (line == null) ? "" : line.trim();
            if (trimmed.isEmpty()) {
                return;
            }
            JsonObject obj;
            try {
                obj = JsonParser.parseString(trimmed).getAsJsonObject();
            } catch (Exception e) {
                SkufAddon.LOGGER.warn("[Observer] Malformed NDJSON line in /events/stream: {}", trimmed);
                return;
            }
            String type = extractNullableString(obj, "type");
            String comment = extractNullableString(obj, "comment");
            if (type == null || "result".equalsIgnoreCase(type)) {
                consumer.onLine(comment == null ? "" : comment, false, trimmed);
                return;
            }
            if ("interjection".equalsIgnoreCase(type) && comment != null && !comment.isBlank()) {
                consumer.onLine(comment, true, trimmed);
            }
        });
    }

    private static void announceInterjectionLine(
                                                 MinecraftServer server,
                                                 String rawLine,
                                                 String comment,
                                                 @Nullable UUID privateRecipientUuid) {
        if (comment == null || comment.isBlank()) {
            return;
        }
        JsonObject parsed = null;
        try {
            parsed = JsonParser.parseString(rawLine).getAsJsonObject();
        } catch (Exception ignored) {}
        boolean isPrivate = privateRecipientUuid != null ||
                (parsed != null && parsed.has("private") && !parsed.get("private").isJsonNull() &&
                        parsed.get("private").getAsBoolean());
        String respRecipient = parsed != null ? extractNullableString(parsed, "recipient") : null;
        server.execute(() -> {
            if (isPrivate) {
                UUID targetUuid = privateRecipientUuid;
                if (targetUuid == null && respRecipient != null && !respRecipient.isBlank()) {
                    ServerPlayer byName = server.getPlayerList().getPlayerByName(respRecipient);
                    if (byName != null) {
                        targetUuid = byName.getUUID();
                    }
                }
                if (targetUuid != null) {
                    sendPrivate(server, targetUuid, comment, false, false);
                }
                return;
            }
            broadcast(server, comment);
        });
    }

    private static String effectiveChatPrefix() {
        String prefix = ObserverConfig.CHAT_PREFIX.get();
        return (prefix == null || prefix.isBlank()) ? "Бог А" : prefix;
    }

    public static String formatPrivateLine(String prefix, String text) {
        String p = (prefix == null || prefix.isBlank()) ? "Бог А" : prefix;
        String clean = stripLeadingPrefix(text == null ? "" : text.trim(), p);
        return clean.isEmpty() ? "" : "[ЛС ← " + p + "] " + clean;
    }

    private static void sendPrivateLine(ServerPlayer target, String prefix, String cleanLine) {
        if (target.hasDisconnected() || cleanLine.isEmpty()) {
            return;
        }
        target.sendSystemMessage(
                Component.literal("[ЛС ← " + prefix + "] ").withStyle(ChatFormatting.LIGHT_PURPLE)
                        .append(Component.literal(cleanLine).withStyle(ChatFormatting.WHITE)));
    }

    private static void sendPrivate(MinecraftServer server, @Nullable UUID recipientUuid, String comment) {
        sendPrivate(server, recipientUuid, comment, true, false);
    }

    private static void sendPrivate(
                                    MinecraftServer server,
                                    @Nullable UUID recipientUuid,
                                    String comment,
                                    boolean clearThinking,
                                    boolean hasVoice) {
        sendPrivate(server, recipientUuid, comment, clearThinking, hasVoice, false);
    }

    private static void sendPrivate(
                                    MinecraftServer server,
                                    @Nullable UUID recipientUuid,
                                    String comment,
                                    boolean clearThinking,
                                    boolean hasVoice,
                                    boolean proactive) {
        if (recipientUuid == null || comment == null || comment.isBlank()) {
            return;
        }
        String prefix = effectiveChatPrefix();
        String text = stripLeadingPrefix(comment.trim(), prefix);
        List<String> bubbles = clearThinking ? splitPrivateBubbles(text) : List.of(text);
        if (bubbles.isEmpty()) {
            return;
        }
        ServerPlayer target = server.getPlayerList().getPlayer(recipientUuid);
        if (target == null || target.hasDisconnected()) {
            return;
        }
        AtomicLong genRef = PRIVATE_DELIVERY_GEN.computeIfAbsent(recipientUuid, k -> new AtomicLong(0L));
        long gen = clearThinking ? genRef.incrementAndGet() : genRef.get();
        if (clearThinking) {
            PRIVATE_SEQUENCE_PENDING.remove(recipientUuid);
        }

        long nowSec = System.currentTimeMillis() / 1000L;
        DmChatNetwork.pushMessage(
                target,
                new DmChatNetwork.DmEntry(0L, true, hasVoice, nowSec, bubbles.get(0)),
                true,
                proactive);
        if (bubbles.size() == 1) {
            DmChatNetwork.pushStatus(target, !clearThinking);
            return;
        }

        PRIVATE_SEQUENCE_PENDING.put(recipientUuid, gen);
        DmChatNetwork.pushStage(target, DmChatNetwork.STAGE_TYPING, 0);
        long cumulativeMs = 0L;
        for (int i = 1; i < bubbles.size(); i++) {
            final String bubble = bubbles.get(i);
            final boolean isLast = (i == bubbles.size() - 1);
            cumulativeMs += computeAdaptiveDelayMs(bubble, hasVoice);
            STACCATO_SCHEDULER.schedule(() -> {
                if (!server.isRunning() || genRef.get() != gen) {
                    return;
                }
                server.execute(() -> {
                    if (genRef.get() != gen) {
                        return;
                    }
                    ServerPlayer sp = server.getPlayerList().getPlayer(recipientUuid);
                    if (sp == null || sp.hasDisconnected()) {
                        PRIVATE_SEQUENCE_PENDING.remove(recipientUuid, gen);
                        return;
                    }
                    long ts = System.currentTimeMillis() / 1000L;
                    DmChatNetwork.pushMessage(
                            sp,
                            new DmChatNetwork.DmEntry(0L, true, hasVoice, ts, bubble),
                            true,
                            proactive);
                    if (isLast) {
                        PRIVATE_SEQUENCE_PENDING.remove(recipientUuid, gen);
                        DmChatNetwork.pushStage(sp, DmChatNetwork.STAGE_IDLE, 0);
                    } else {
                        DmChatNetwork.pushStage(sp, DmChatNetwork.STAGE_TYPING, 0);
                    }
                });
            }, cumulativeMs, TimeUnit.MILLISECONDS);
        }
    }

    private static void sendPrivateProactiveWithPrelude(
                                                        MinecraftServer server,
                                                        UUID targetUuid,
                                                        String comment,
                                                        boolean hasVoice,
                                                        @Nullable byte[] pcmBytes,
                                                        int sampleRate) {
        ServerPlayer target = server.getPlayerList().getPlayer(targetUuid);
        if (target == null || target.hasDisconnected()) {
            return;
        }
        DmChatNetwork.pushStage(target, DmChatNetwork.STAGE_READING, 600);
        STACCATO_SCHEDULER.schedule(() -> {
            if (!server.isRunning()) {
                return;
            }
            server.execute(() -> {
                ServerPlayer sp = server.getPlayerList().getPlayer(targetUuid);
                if (sp == null || sp.hasDisconnected()) {
                    return;
                }
                sendPrivate(server, targetUuid, comment, true, hasVoice, true);
                if (pcmBytes != null) {
                    VoiceNetwork.sendPcmToPlayer(sp, pcmBytes, sampleRate);
                }
            });
        }, 950L, TimeUnit.MILLISECONDS);
    }

    static void cancelPendingPrivateDelivery(@Nullable UUID recipientUuid) {
        if (recipientUuid == null) {
            return;
        }
        PRIVATE_DELIVERY_GEN.computeIfAbsent(recipientUuid, k -> new AtomicLong(0L)).incrementAndGet();
        PRIVATE_SEQUENCE_PENDING.remove(recipientUuid);
    }

    public record DmHistoryPage(List<DmChatNetwork.DmEntry> entries, boolean hasMore, long oldestId) {}

    public static void fetchDmHistoryAsync(
                                           MinecraftServer server,
                                           ServerPlayer player,
                                           int limit,
                                           long beforeId,
                                           Consumer<@Nullable DmHistoryPage> onResult) {
        if (server == null || player == null) {
            onResult.accept(null);
            return;
        }
        fetchDmHistoryPayload(server, player.getGameProfile().getName(), limit, beforeId, onResult);
    }

    static void fetchDmHistoryPayload(
                                      MinecraftServer server,
                                      String playerName,
                                      int limit,
                                      long beforeId,
                                      Consumer<@Nullable DmHistoryPage> onResult) {
        if (!isObserverEnabled() || server == null || playerName == null || playerName.isBlank()) {
            onResult.accept(new DmHistoryPage(List.of(), false, 0L));
            return;
        }
        int clamped = Math.max(1, Math.min(limit, 200));
        String encodedPlayer = URLEncoder.encode(playerName.trim(), StandardCharsets.UTF_8);
        StringBuilder path = new StringBuilder("/boga/dm/history?player=")
                .append(encodedPlayer)
                .append("&limit=")
                .append(clamped);
        if (beforeId > 0L) {
            path.append("&before_id=").append(beforeId);
        }
        callJsonEndpointAsync(server, "GET", path.toString(), null, json -> {
            if (json == null) {
                onResult.accept(new DmHistoryPage(List.of(), false, 0L));
                return;
            }
            boolean hasMore = json.has("has_more") && !json.get("has_more").isJsonNull() &&
                    json.get("has_more").getAsBoolean();
            long oldestId = json.has("oldest_id") && !json.get("oldest_id").isJsonNull() ?
                    json.get("oldest_id").getAsLong() : 0L;
            List<DmChatNetwork.DmEntry> list = new ArrayList<>();
            if (json.has("messages") && json.get("messages").isJsonArray()) {
                for (JsonElement el : json.getAsJsonArray("messages")) {
                    if (!el.isJsonObject()) {
                        continue;
                    }
                    JsonObject obj = el.getAsJsonObject();
                    long id = obj.has("id") && !obj.get("id").isJsonNull() ? obj.get("id").getAsLong() : 0L;
                    String role = extractNullableString(obj, "role");
                    boolean fromBogA = "assistant".equalsIgnoreCase(role);
                    boolean voice = obj.has("voice") && !obj.get("voice").isJsonNull() &&
                            obj.get("voice").getAsBoolean();
                    long ts = obj.has("ts") && !obj.get("ts").isJsonNull() ?
                            (long) obj.get("ts").getAsDouble() : 0L;
                    String text = extractNullableString(obj, "text");
                    if (text != null && !text.isBlank()) {
                        list.add(new DmChatNetwork.DmEntry(id, fromBogA, voice, ts, text));
                    }
                }
            }
            onResult.accept(new DmHistoryPage(list, hasMore, oldestId));
        });
    }

    private static void broadcast(MinecraftServer server, String comment) {
        broadcast(server, comment, false);
    }

    private static void broadcast(MinecraftServer server, String comment, boolean hasVoice) {
        String prefix = effectiveChatPrefix();
        // Модель иногда сама начинает с «Бог А» / «[Бог А]» / «<Бог А>» — убираем дубль
        String text = stripLeadingPrefix(comment.trim(), prefix);
        List<String> lines = splitStaccatoLines(text);
        if (lines.isEmpty()) {
            return;
        }
        final String finalPrefix = prefix;
        final long gen = PUBLIC_DELIVERY_GEN.incrementAndGet();
        broadcastExternal(server, lines.get(0), finalPrefix);
        long cumulativeMs = 0L;
        for (int i = 1; i < lines.size(); i++) {
            final String line = lines.get(i);
            cumulativeMs += computeAdaptiveDelayMs(line, hasVoice);
            STACCATO_SCHEDULER.schedule(
                    () -> {
                        if (server.isRunning() && PUBLIC_DELIVERY_GEN.get() == gen) {
                            server.execute(() -> {
                                if (PUBLIC_DELIVERY_GEN.get() == gen) {
                                    broadcastExternal(server, line, finalPrefix);
                                }
                            });
                        }
                    },
                    cumulativeMs,
                    TimeUnit.MILLISECONDS);
        }
    }

    static List<String> splitPrivateBubbles(String text) {
        List<String> out = new ArrayList<>();
        if (text == null || text.isBlank()) {
            return out;
        }
        List<String> units = new ArrayList<>();
        for (String rawLine : text.split("\\R", -1)) {
            String trimmed = rawLine.trim();
            if (trimmed.isEmpty()) {
                if (!units.isEmpty() && units.get(units.size() - 1) != null) {
                    units.add(null);
                }
                continue;
            }
            if (trimmed.length() > PRIVATE_LONG_LINE_THRESHOLD) {
                if (!units.isEmpty() && units.get(units.size() - 1) != null) {
                    units.add(null);
                }
                for (String part : splitLongSentence(trimmed, 110)) {
                    units.add(part);
                    units.add(null);
                }
            } else {
                units.add(trimmed);
            }
        }

        StringBuilder cur = new StringBuilder();
        int curLines = 0;
        for (String unit : units) {
            if (unit == null) {
                if (cur.length() > 0 && out.size() < MAX_PRIVATE_BUBBLES - 1) {
                    out.add(cur.toString());
                    cur.setLength(0);
                    curLines = 0;
                }
                continue;
            }
            if (cur.length() == 0) {
                cur.append(unit);
                curLines = 1;
            } else if (out.size() >= MAX_PRIVATE_BUBBLES - 1) {
                cur.append('\n').append(unit);
                curLines++;
            } else if ((curLines < 3 && cur.length() < 18 && cur.length() + 1 + unit.length() <= 55) ||
                    (curLines < 2 && cur.length() + 1 + unit.length() <= 68)) {
                        cur.append('\n').append(unit);
                        curLines++;
                    } else {
                        out.add(cur.toString());
                        cur.setLength(0);
                        cur.append(unit);
                        curLines = 1;
                    }
        }
        if (cur.length() > 0) {
            out.add(cur.toString());
        }
        return out;
    }

    private static List<String> splitLongSentence(String line, int softMax) {
        List<String> parts = new ArrayList<>();
        String remaining = line.trim();
        while (remaining.length() > softMax) {
            int splitAt = findClauseSplit(remaining, softMax);
            String head = remaining.substring(0, splitAt).trim();
            if (!head.isEmpty()) {
                parts.add(head);
            }
            remaining = remaining.substring(splitAt).trim();
        }
        if (!remaining.isEmpty()) {
            parts.add(remaining);
        }
        return parts;
    }

    private static int findClauseSplit(String s, int softMax) {
        int searchLimit = Math.min(s.length(), softMax + 15);
        int minBreak = Math.max(24, softMax / 2);
        for (int i = searchLimit - 1; i >= minBreak; i--) {
            char c = s.charAt(i);
            if ((c == '.' || c == '!' || c == '?') && i + 1 < s.length() && Character.isWhitespace(s.charAt(i + 1))) {
                return i + 1;
            }
        }
        for (int i = searchLimit - 1; i >= minBreak; i--) {
            char c = s.charAt(i);
            if ((c == ',' || c == ';' || c == ':') && i + 1 < s.length() && Character.isWhitespace(s.charAt(i + 1))) {
                return i + 1;
            }
        }
        int space = s.lastIndexOf(' ', Math.min(s.length() - 1, softMax));
        return space >= minBreak ? space : Math.min(s.length(), softMax);
    }

    static long computeAdaptiveDelayMs(String chunk, boolean hasVoice) {
        return computeAdaptiveDelayMs(chunk, hasVoice, ThreadLocalRandom.current().nextDouble());
    }

    static long computeAdaptiveDelayMs(String chunk, boolean hasVoice, double jitterUnit) {
        int len = chunk == null ? 0 : chunk.trim().length();
        double clampedJitter = Math.max(0.0, Math.min(1.0, jitterUnit));
        double factor = 1.0 + (clampedJitter * 2.0 - 1.0) * 0.15;
        if (hasVoice) {
            long raw = Math.round((200.0 + 18.0 * len) * factor);
            return Math.max(250L, Math.min(600L, raw));
        }
        long raw = Math.round((350.0 + 38.0 * len) * factor);
        return Math.max(650L, Math.min(2400L, raw));
    }

    static List<String> splitStaccatoLines(String text) {
        List<String> out = new ArrayList<>();
        if (text == null || text.isBlank()) {
            return out;
        }
        for (String rawLine : text.split("\\R")) {
            String trimmed = rawLine.trim();
            if (!trimmed.isEmpty()) {
                if (out.size() < MAX_STACCATO_LINES) {
                    out.add(trimmed);
                } else {
                    int lastIdx = MAX_STACCATO_LINES - 1;
                    out.set(lastIdx, out.get(lastIdx) + " " + trimmed);
                }
            }
        }
        return out;
    }

    /** Публичный broadcast для inbound HTTP / внешних агентов. Вызывать на Server thread. */
    public static void broadcastExternal(MinecraftServer server, String text, String prefix) {
        if (prefix == null || prefix.isBlank()) {
            prefix = "Claude";
        }
        String clean = text == null ? "" : text.trim();
        if (clean.isEmpty()) {
            return;
        }
        Component message = Component.literal("<" + prefix + "> " + clean);
        List<ServerPlayer> players = server.getPlayerList().getPlayers();
        for (ServerPlayer p : players) {
            p.sendSystemMessage(message);
        }
        SkufAddon.LOGGER.info("[Observer] external chat <{}>: {}", prefix, clean);
    }

    /**
     * Событие чата от внешнего агента (Claude): уходит в Python как обычный chat,
     * ответ Бог А вернётся через обычный broadcast.
     * playerName — nick in the event (e.g. Claude), carrier — any online ServerPlayer.
     */
    public static void sendExternalChatEvent(
                                             MinecraftServer server,
                                             ServerPlayer carrier,
                                             String playerName,
                                             JsonObject payload) {
        if (!isObserverEnabled()) {
            return;
        }
        String baseUrl = effectiveBaseUrl();
        String apiKey = ObserverConfig.API_KEY.get();

        JsonArray online = new JsonArray();
        for (ServerPlayer p : server.getPlayerList().getPlayers()) {
            online.add(p.getGameProfile().getName());
        }

        JsonObject event = new JsonObject();
        event.addProperty("event_id", UUID.randomUUID().toString());
        event.addProperty("timestamp", System.currentTimeMillis() / 1000.0);
        event.addProperty("player", playerName != null && !playerName.isBlank() ? playerName : "Claude");
        event.addProperty("type", "chat");
        event.add("payload", payload != null ? payload : new JsonObject());
        event.addProperty("dimension", carrier.level().dimension().location().toString());
        event.add("pos", posArray(carrier.getBlockX(), carrier.getBlockY(), carrier.getBlockZ()));

        JsonArray events = new JsonArray();
        events.add(event);

        JsonObject body = new JsonObject();
        body.add("events", events);
        body.add("online_players", online);

        String json = body.toString();
        byte[] jsonBytes = json.getBytes(StandardCharsets.UTF_8);

        CHAT_WORKER.execute(() -> {
            try {
                int timeoutSec = ObserverConfig.REQUEST_TIMEOUT_SECONDS.get();
                HttpRequest.Builder req = HttpRequest.newBuilder()
                        .uri(URI.create(trimSlash(baseUrl) + "/events"))
                        .timeout(Duration.ofSeconds(timeoutSec))
                        .header("Content-Type", "application/json; charset=utf-8")
                        .POST(HttpRequest.BodyPublishers.ofByteArray(jsonBytes));
                if (apiKey != null && !apiKey.isBlank()) {
                    req.header("Authorization", "Bearer " + apiKey);
                }
                HttpResponse<String> response = HTTP.send(req.build(), HttpResponse.BodyHandlers.ofString());
                if (response.statusCode() < 200 || response.statusCode() >= 300) {
                    SkufAddon.LOGGER.warn(
                            "[Observer] external chat Python HTTP {}: {}",
                            response.statusCode(),
                            response.body());
                    return;
                }
                announceEventsResponse(server, response.body(), false);
            } catch (Exception e) {
                SkufAddon.LOGGER.warn("[Observer] external chat failed: {}", e.toString());
            }
        });
    }

    /**
     * Отправить оффлайн-оценку последней реплики Бога А (/boga rate good|bad [rewrite]).
     */
    public static void sendFeedbackAsync(
                                         MinecraftServer server,
                                         String rating,
                                         @Nullable String idealRewrite,
                                         String ratedBy,
                                         Consumer<String> onResult) {
        if (!isObserverEnabled() || server == null) {
            onResult.accept("[Бог А] Observer выключен в конфиге.");
            return;
        }
        JsonObject body = new JsonObject();
        body.addProperty("rating", rating);
        body.addProperty("reply_id", "latest");
        if (ratedBy != null && !ratedBy.isBlank()) {
            body.addProperty("rated_by", ratedBy);
        }
        if (idealRewrite != null && !idealRewrite.isBlank()) {
            body.addProperty("ideal_rewrite", idealRewrite.trim());
        }
        callJsonEndpointAsync(server, "POST", "/feedback", body, resp -> {
            if (resp == null) {
                onResult.accept("[Бог А] Не удалось достучаться до observer-service.");
                return;
            }
            if (!resp.has("ok") || !resp.get("ok").getAsBoolean()) {
                String err = resp.has("detail") ? resp.get("detail").getAsString() : resp.toString();
                onResult.accept("[Бог А] Оценка не принята: " + err);
                return;
            }
            String rid = resp.has("reply_id") ? resp.get("reply_id").getAsString() : "?";
            onResult.accept("[Бог А] Оценка '" + rating + "' сохранена (reply_id=" + rid + ").");
        });
    }

    /**
     * Запросить сводку настроения, памяти T1/T2 и досье игроков (/boga status).
     */
    public static void fetchBogaStatusAsync(MinecraftServer server, Consumer<String> onResult) {
        if (!isObserverEnabled() || server == null) {
            onResult.accept("[Бог А] Observer выключен в конфиге.");
            return;
        }
        callJsonEndpointAsync(server, "GET", "/boga/status", null, resp -> {
            if (resp == null) {
                onResult.accept("[Бог А] observer-service недоступен.");
                return;
            }
            String moodLabel = resp.has("mood") && resp.get("mood").isJsonObject() &&
                    resp.getAsJsonObject("mood").has("label") ?
                            resp.getAsJsonObject("mood").get("label").getAsString() : "?";
            int t1 = resp.has("t1_count") ? resp.get("t1_count").getAsInt() : 0;
            int t2 = resp.has("t2_count") ? resp.get("t2_count").getAsInt() : 0;
            boolean dream = resp.has("dream_enabled") && resp.get("dream_enabled").getAsBoolean();
            StringBuilder sb = new StringBuilder();
            sb.append("[Бог А] Режим: ").append(moodLabel)
                    .append(" | Память T1=").append(t1).append(" T2=").append(t2)
                    .append(" | Dream=").append(dream ? "on" : "off");
            if (resp.has("dossiers") && resp.get("dossiers").isJsonArray()) {
                JsonArray arr = resp.getAsJsonArray("dossiers");
                if (!arr.isEmpty()) {
                    sb.append("\nДосье:");
                    for (int i = 0; i < Math.min(arr.size(), 4); i++) {
                        JsonObject d = arr.get(i).getAsJsonObject();
                        sb.append("\n - ").append(d.get("name").getAsString())
                                .append(": смертей=").append(d.get("deaths").getAsInt())
                                .append(", рапортов=").append(d.get("reports_received").getAsInt())
                                .append(", кабелей=").append(d.get("cables_melted").getAsInt());
                    }
                }
            }
            onResult.accept(sb.toString());
        });
    }

    public static void fetchProactiveStatusAsync(
                                                 MinecraftServer server,
                                                 String playerMode,
                                                 Consumer<String> onResult) {
        if (!isObserverEnabled() || server == null) {
            onResult.accept("[Бог А] Observer выключен в конфиге.");
            return;
        }
        callJsonEndpointAsync(server, "GET", "/boga/status", null, resp -> {
            if (resp == null || !resp.has("proactive") || !resp.get("proactive").isJsonObject()) {
                onResult.accept("[Бог А] Проактивные ЛС: режим=" + playerMode + " (бэкенд недоступен)");
                return;
            }
            JsonObject p = resp.getAsJsonObject("proactive");
            int sent = p.has("total_sent") ? p.get("total_sent").getAsInt() : 0;
            int blocked = p.has("total_blocked") ? p.get("total_blocked").getAsInt() : 0;
            int silenceMin = p.has("min_silence_sec") ? Math.round(p.get("min_silence_sec").getAsFloat() / 60f) : 6;
            int minInt = p.has("min_proactive_interval_sec") ?
                    Math.round(p.get("min_proactive_interval_sec").getAsFloat() / 60f) : 10;
            int ceilMin = p.has("max_ceiling_sec") ? Math.round(p.get("max_ceiling_sec").getAsFloat() / 60f) : 25;
            onResult.accept("[Бог А] Проактивные ЛС: твой режим=" + playerMode +
                    " | отправлено=" + sent + ", отсечено=" + blocked +
                    " | окно=" + minInt + "-" + ceilMin + "м (тишина >=" + silenceMin + "м)");
        });
    }

    /**
     * Ручной запуск цикла DreamEngine (/boga dream).
     */
    public static void triggerDreamAsync(MinecraftServer server, boolean dryRun, Consumer<String> onResult) {
        if (!isObserverEnabled() || server == null) {
            onResult.accept("[Бог А] Observer выключен в конфиге.");
            return;
        }
        JsonObject body = new JsonObject();
        body.addProperty("dry_run", dryRun);
        callJsonEndpointAsync(server, "POST", "/boga/dream", body, resp -> {
            if (resp == null) {
                onResult.accept("[Бог А] observer-service недоступен.");
                return;
            }
            if (!resp.has("ok") || !resp.get("ok").getAsBoolean()) {
                String err = resp.has("error") ? resp.get("error").getAsString() : resp.toString();
                onResult.accept("[Бог А] Dream ошибка: " + err);
                return;
            }
            int promoted = countJsonArrayOrInt(resp, "promoted");
            int invalidated = resp.has("invalidated") ?
                    countJsonArrayOrInt(resp, "invalidated") :
                    countJsonArrayOrInt(resp, "archived");
            String dreamId = resp.has("dream_id") && !resp.get("dream_id").isJsonNull() ?
                    resp.get("dream_id").getAsString() : "";
            String suffix = dreamId.isEmpty() ? "" : " [" + dreamId + "]";
            onResult.accept("[Бог А] Dream завершён" + suffix + ": в T1=" + promoted + ", устарело=" + invalidated);
        });
    }

    private static int countJsonArrayOrInt(JsonObject obj, String key) {
        if (!obj.has(key) || obj.get(key).isJsonNull()) {
            return 0;
        }
        var el = obj.get(key);
        if (el.isJsonArray()) {
            return el.getAsJsonArray().size();
        }
        if (el.isJsonPrimitive() && el.getAsJsonPrimitive().isNumber()) {
            return el.getAsInt();
        }
        return 0;
    }

    /**
     * Ручное переключение каноничного режима Бога А (/boga mood ugar|pot|no_sweat|pohui).
     */
    public static void setMoodAsync(MinecraftServer server, String moodCode, Consumer<String> onResult) {
        if (!isObserverEnabled() || server == null) {
            onResult.accept("[Бог А] Observer выключен в конфиге.");
            return;
        }
        JsonObject body = new JsonObject();
        body.addProperty("mood", moodCode);
        callJsonEndpointAsync(server, "POST", "/boga/mood", body, resp -> {
            if (resp == null) {
                onResult.accept("[Бог А] observer-service недоступен.");
                return;
            }
            if (!resp.has("ok") || !resp.get("ok").getAsBoolean()) {
                String err = resp.has("detail") ? resp.get("detail").getAsString() : resp.toString();
                onResult.accept("[Бог А] Режим не переключён: " + err);
                return;
            }
            String label = resp.has("mood") && resp.get("mood").isJsonObject() &&
                    resp.getAsJsonObject("mood").has("label") ?
                            resp.getAsJsonObject("mood").get("label").getAsString() : moodCode;
            onResult.accept("[Бог А] Режим переключён: " + label);
        });
    }

    /**
     * Переключить голос Бога А (/boga voice on|off).
     */
    public static void setVoiceEnabledAsync(MinecraftServer server, boolean enabled, Consumer<String> onResult) {
        VoiceNetwork.setRuntimeVoiceEnabled(enabled);
        if (!isObserverEnabled() || server == null) {
            onResult.accept("[Бог А] Локально голос " + (enabled ? "включён" : "выключен") + " (Observer выключен).");
            return;
        }
        JsonObject body = new JsonObject();
        body.addProperty("enabled", enabled);
        callJsonEndpointAsync(server, "POST", "/boga/voice", body, resp -> {
            if (resp == null || !resp.has("ok") || !resp.get("ok").getAsBoolean()) {
                onResult.accept("[Бог А] Клиентский голос " + (enabled ? "включён" : "выключен") +
                        " (observer-service не ответил).");
                return;
            }
            boolean active = resp.has("voice") && resp.get("voice").isJsonObject() &&
                    resp.getAsJsonObject("voice").has("active") &&
                    resp.getAsJsonObject("voice").get("active").getAsBoolean();
            onResult.accept("[Бог А] Голос: " + (enabled ? (active ? "ВКЛ" : "ВКЛ (нет ключа Gemini)") : "ВЫКЛ"));
        });
    }

    /**
     * Тест живой озвучки Бога А (/boga voice test [текст]).
     */
    public static void triggerVoiceTestAsync(
                                             MinecraftServer server,
                                             @Nullable String text,
                                             Consumer<String> onResult) {
        if (!isObserverEnabled() || server == null) {
            onResult.accept("[Бог А] Observer выключен в конфиге.");
            return;
        }
        JsonObject body = new JsonObject();
        if (text != null && !text.isBlank()) {
            body.addProperty("text", text.trim());
        }
        callJsonEndpointAsync(server, "POST", "/boga/voice/test", body, resp -> {
            if (resp == null) {
                onResult.accept("[Бог А] observer-service недоступен.");
                return;
            }
            if (!resp.has("ok") || !resp.get("ok").getAsBoolean()) {
                String err = extractNullableString(resp, "error");
                if (err == null) {
                    err = extractNullableString(resp, "detail");
                }
                onResult.accept("[Бог А] Тест голоса не прошёл: " + (err != null ? err : resp.toString()));
                return;
            }
            String comment = extractNullableString(resp, "comment");
            int sampleRate = resp.has("audio_sample_rate") && !resp.get("audio_sample_rate").isJsonNull() ?
                    resp.get("audio_sample_rate").getAsInt() : 24_000;
            byte[] pcm = decodeBase64Safely(extractNullableString(resp, "audio_pcm_b64"));
            if (pcm == null) {
                onResult.accept("[Бог А] Тест голоса вернул пустой PCM.");
                return;
            }
            if (comment != null && !comment.isBlank()) {
                broadcast(server, comment);
            }
            int clipId = VoiceNetwork.broadcastPcmForce(server, pcm, sampleRate);
            String model = extractNullableString(resp, "voice_model");
            String voice = extractNullableString(resp, "voice_name");
            double dur = resp.has("duration_s") && !resp.get("duration_s").isJsonNull() ?
                    resp.get("duration_s").getAsDouble() : 0.0;
            onResult.accept(String.format(
                    java.util.Locale.ROOT,
                    "[Бог А] Войс-тест clip=%d (%s/%s, %.2fs, %d байт).",
                    clipId,
                    model != null ? model : "?",
                    voice != null ? voice : "?",
                    dur,
                    pcm.length));
        });
    }

    private static void callJsonEndpointAsync(
                                              MinecraftServer server,
                                              String method,
                                              String path,
                                              @Nullable JsonObject body,
                                              Consumer<@Nullable JsonObject> onJson) {
        String baseUrl = effectiveBaseUrl();
        String apiKey = ObserverConfig.API_KEY.get();
        int timeoutSec = ObserverConfig.REQUEST_TIMEOUT_SECONDS.get();
        byte[] bytes = body != null ? body.toString().getBytes(StandardCharsets.UTF_8) : new byte[0];

        WORKER.execute(() -> {
            JsonObject parsed = null;
            try {
                HttpRequest.Builder req = HttpRequest.newBuilder()
                        .uri(URI.create(trimSlash(baseUrl) + path))
                        .timeout(Duration.ofSeconds(timeoutSec))
                        .header("Content-Type", "application/json; charset=utf-8");
                if ("GET".equalsIgnoreCase(method)) {
                    req.GET();
                } else {
                    req.POST(HttpRequest.BodyPublishers.ofByteArray(bytes));
                }
                if (apiKey != null && !apiKey.isBlank()) {
                    req.header("Authorization", "Bearer " + apiKey);
                }
                HttpResponse<String> response = HTTP.send(req.build(), HttpResponse.BodyHandlers.ofString());
                if (response.body() != null && !response.body().isBlank()) {
                    parsed = JsonParser.parseString(response.body()).getAsJsonObject();
                }
            } catch (Exception e) {
                SkufAddon.LOGGER.warn("[Observer] {} {} failed: {}", method, path, e.toString());
            }
            final JsonObject finalParsed = parsed;
            if (server.isRunning()) {
                server.execute(() -> onJson.accept(finalParsed));
            }
        });
    }

    /** Срезает ведущий префикс вида «Бог А», «[Бог А]», «<Бог А>», «Бог А:». */
    private static String stripLeadingPrefix(String comment, String prefix) {
        String t = comment;
        String[] variants = {
                "<" + prefix + ">",
                "[" + prefix + "]",
                prefix
        };
        for (String variant : variants) {
            if (t.startsWith(variant)) {
                t = t.substring(variant.length()).trim();
                break;
            }
        }
        if (t.startsWith(":") || t.startsWith("—") || t.startsWith("-")) {
            t = t.substring(1).trim();
        }
        return t;
    }

    /** Извлечь 0..N world_action объектов без дублей (приоритет world_actions[] над одиночным world_action). */
    public static List<JsonObject> extractWorldActions(@Nullable JsonObject parsedBody) {
        if (parsedBody == null) {
            return List.of();
        }
        if (parsedBody.has("world_actions") && parsedBody.get("world_actions").isJsonArray()) {
            JsonArray arr = parsedBody.getAsJsonArray("world_actions");
            List<JsonObject> out = new ArrayList<>();
            for (JsonElement el : arr) {
                if (el != null && el.isJsonObject()) {
                    out.add(el.getAsJsonObject());
                }
            }
            if (!out.isEmpty()) {
                return out;
            }
        }
        if (parsedBody.has("world_action") && parsedBody.get("world_action").isJsonObject()) {
            return List.of(parsedBody.getAsJsonObject("world_action"));
        }
        return List.of();
    }

    /** Выполняет world_action / world_actions[] и secondary_dm из JSON-ответа (events, voice stream, voice call). */
    public static void executeWorldActionEnvelope(MinecraftServer server, @Nullable JsonObject parsedBody) {
        if (server == null || parsedBody == null) {
            return;
        }
        List<JsonObject> worldActions = extractWorldActions(parsedBody);
        JsonObject secondaryDm = (parsedBody.has("secondary_dm") && parsedBody.get("secondary_dm").isJsonObject()) ?
                parsedBody.getAsJsonObject("secondary_dm") : null;
        if (worldActions.isEmpty() && secondaryDm == null) {
            return;
        }
        final List<JsonObject> finalActions = worldActions;
        final JsonObject finalSecDm = secondaryDm;
        server.execute(() -> {
            for (JsonObject act : finalActions) {
                SkyExecutor.execute(server, act, false);
            }
            if (finalSecDm != null) {
                String sRecip = extractNullableString(finalSecDm, "recipient");
                String sText = extractNullableString(finalSecDm, "text");
                if (sRecip != null && !sRecip.isBlank() && sText != null && !sText.isBlank()) {
                    ServerPlayer reqSp = server.getPlayerList().getPlayerByName(sRecip.trim());
                    if (reqSp != null) {
                        sendPrivate(server, reqSp.getUUID(), sText, true, false, true);
                    }
                }
            }
        });
    }

    private static void announceEventsResponse(
                                               MinecraftServer server,
                                               String responseBody,
                                               boolean logEmpty,
                                               @Nullable UUID privateRecipientUuid) {
        JsonObject parsedBody = JsonParser.parseString(responseBody).getAsJsonObject();
        if (parsedBody.has("has_pending_orders") && !parsedBody.get("has_pending_orders").isJsonNull()) {
            pendingWorldOrdersFlag = parsedBody.get("has_pending_orders").getAsBoolean();
        }
        executeWorldActionEnvelope(server, parsedBody);
        String comment = extractNullableString(parsedBody, "comment");
        if (comment == null || comment.isBlank()) {
            if (logEmpty) {
                SkufAddon.LOGGER.info("[Observer] Python returned no comment (null)");
            }
            return;
        }
        String audioB64 = extractNullableString(parsedBody, "audio_pcm_b64");
        int sampleRate = parsedBody.has("audio_sample_rate") && !parsedBody.get("audio_sample_rate").isJsonNull() ?
                parsedBody.get("audio_sample_rate").getAsInt() : 24_000;
        byte[] pcmBytes = decodeBase64Safely(audioB64);
        boolean isPrivate = privateRecipientUuid != null ||
                (parsedBody.has("private") && !parsedBody.get("private").isJsonNull() &&
                        parsedBody.get("private").getAsBoolean());
        boolean isProactive = parsedBody.has("proactive") && !parsedBody.get("proactive").isJsonNull() &&
                parsedBody.get("proactive").getAsBoolean();
        String respRecipient = extractNullableString(parsedBody, "recipient");
        final String text = comment;
        long audioDurationMs = pcmBytes != null ? VoicePcmCodec.estimateDurationMs(pcmBytes.length, sampleRate) : 0L;
        long preludeMs = (isPrivate && isProactive && privateRecipientUuid == null) ? 950L : 0L;
        scheduleSynchronizedSpeechTurn(server, audioDurationMs, preludeMs, () -> {
            if (isPrivate) {
                UUID targetUuid = privateRecipientUuid;
                if (targetUuid == null && respRecipient != null && !respRecipient.isBlank()) {
                    ServerPlayer byName = server.getPlayerList().getPlayerByName(respRecipient);
                    if (byName != null) {
                        targetUuid = byName.getUUID();
                    }
                }
                if (targetUuid == null) {
                    return; // Адресат оффлайн — никогда не сливаем ЛС в общий чат
                }
                if (isProactive && privateRecipientUuid == null) {
                    sendPrivateProactiveWithPrelude(server, targetUuid, text, pcmBytes != null, pcmBytes, sampleRate);
                    return;
                }
                sendPrivate(server, targetUuid, text, true, pcmBytes != null, isProactive);
                ServerPlayer target = server.getPlayerList().getPlayer(targetUuid);
                if (pcmBytes != null && target != null) {
                    VoiceNetwork.sendPcmToPlayer(target, pcmBytes, sampleRate);
                }
                return;
            }
            broadcast(server, text, pcmBytes != null);
            if (pcmBytes != null) {
                VoiceNetwork.broadcastPcm(server, pcmBytes, sampleRate);
            }
        });
    }

    private static void announceEventsResponse(MinecraftServer server, String responseBody, boolean logEmpty) {
        announceEventsResponse(server, responseBody, logEmpty, null);
    }

    @Nullable
    private static String extractNullableString(JsonObject obj, String key) {
        if (obj == null || !obj.has(key) || obj.get(key).isJsonNull()) {
            return null;
        }
        return obj.get(key).getAsString();
    }

    @Nullable
    private static byte[] decodeBase64Safely(@Nullable String b64) {
        if (b64 == null || b64.isBlank()) {
            return null;
        }
        try {
            byte[] decoded = Base64.getDecoder().decode(b64.trim());
            return decoded.length >= 2 ? decoded : null;
        } catch (IllegalArgumentException e) {
            SkufAddon.LOGGER.warn("[Observer] Invalid audio_pcm_b64: {}", e.getMessage());
            return null;
        }
    }

    private static JsonArray posArray(int x, int y, int z) {
        JsonArray pos = new JsonArray();
        pos.add(x);
        pos.add(y);
        pos.add(z);
        return pos;
    }

    private static String trimSlash(String url) {
        if (url.endsWith("/")) {
            return url.substring(0, url.length() - 1);
        }
        return url;
    }
}
