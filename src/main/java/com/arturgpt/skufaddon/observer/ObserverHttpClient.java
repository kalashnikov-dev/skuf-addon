package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.core.BlockPos;
import net.minecraft.network.chat.Component;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerPlayer;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import org.jetbrains.annotations.Nullable;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

/**
 * Тонкий HTTP-клиент: мод → Python sidecar.
 *
 * Важно: запросы идут в ФОНОВОМ потоке.
 * Поток сервера Minecraft (Server thread) нельзя блокировать на сеть —
 * иначе весь мир «замрёт» на время ответа Python/Azure.
 */
public final class ObserverHttpClient {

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

    private static final long STACCATO_LINE_DELAY_MS = 350L;
    private static final int MAX_STACCATO_LINES = 6;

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
        if (!ObserverConfig.ENABLED.get() || server == null || player == null) {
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

        postEventsAsync(server, CHAT_WORKER, events, online, "chat");
    }

    /**
     * Отправить игровое событие с 2.5-секундным батчингом и per-category кулдауном.
     * Допускает {@code player == null} (например, взрыв машины вдали от игроков).
     */
    public static void sendWorldEvent(
                                      MinecraftServer server,
                                      @Nullable ServerPlayer player,
                                      String type,
                                      JsonObject payload,
                                      EventPriority priority,
                                      @Nullable BlockPos pos,
                                      @Nullable String dimension) {
        if (!ObserverConfig.ENABLED.get() || server == null) {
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
        postEventsAsync(server, WORKER, events, online, "batch(" + events.size() + ")");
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
                                        String tag) {
        String baseUrl = ObserverConfig.BASE_URL.get();
        String apiKey = ObserverConfig.API_KEY.get();

        JsonObject body = new JsonObject();
        body.add("events", events);
        body.add("online_players", online);

        byte[] jsonBytes = body.toString().getBytes(StandardCharsets.UTF_8);

        executor.execute(() -> {
            try {
                int timeoutSec = ObserverConfig.REQUEST_TIMEOUT_SECONDS.get();
                SkufAddon.LOGGER.info(
                        "[Observer] POST {}/events [{}] ({} bytes, timeout {}s)",
                        trimSlash(baseUrl),
                        tag,
                        jsonBytes.length,
                        timeoutSec);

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
                            "[Observer] Python returned HTTP {}: {}",
                            response.statusCode(),
                            response.body());
                    return;
                }

                String comment = parseComment(response.body());
                if (comment == null || comment.isBlank()) {
                    SkufAddon.LOGGER.info("[Observer] Python returned no comment (null)");
                    return;
                }

                // Чат можно трогать только на Server thread
                final String text = comment;
                server.execute(() -> broadcast(server, text));
            } catch (Exception e) {
                // Fail-open: игра живёт, даже если Python выключен
                SkufAddon.LOGGER.warn("[Observer] Failed to reach Python sidecar: {}", e.toString());
            }
        });
    }

    private static void broadcast(MinecraftServer server, String comment) {
        String prefix = ObserverConfig.CHAT_PREFIX.get();
        if (prefix == null || prefix.isBlank()) {
            prefix = "Бог А";
        }
        // Модель иногда сама начинает с «Бог А» / «[Бог А]» / «<Бог А>» — убираем дубль
        String text = stripLeadingPrefix(comment.trim(), prefix);
        List<String> lines = splitStaccatoLines(text);
        if (lines.isEmpty()) {
            return;
        }
        final String finalPrefix = prefix;
        broadcastExternal(server, lines.get(0), finalPrefix);
        for (int i = 1; i < lines.size(); i++) {
            final String line = lines.get(i);
            final long delayMs = STACCATO_LINE_DELAY_MS * i;
            STACCATO_SCHEDULER.schedule(
                    () -> {
                        if (server.isRunning()) {
                            server.execute(() -> broadcastExternal(server, line, finalPrefix));
                        }
                    },
                    delayMs,
                    TimeUnit.MILLISECONDS);
        }
    }

    private static List<String> splitStaccatoLines(String text) {
        List<String> out = new ArrayList<>();
        if (text == null || text.isBlank()) {
            return out;
        }
        for (String rawLine : text.split("\\R")) {
            String trimmed = rawLine.trim();
            if (!trimmed.isEmpty()) {
                out.add(trimmed);
                if (out.size() >= MAX_STACCATO_LINES) {
                    break;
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
        if (!ObserverConfig.ENABLED.get()) {
            return;
        }
        String baseUrl = ObserverConfig.BASE_URL.get();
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
                String comment = parseComment(response.body());
                if (comment == null || comment.isBlank()) {
                    return;
                }
                final String text = comment;
                server.execute(() -> broadcast(server, text));
            } catch (Exception e) {
                SkufAddon.LOGGER.warn("[Observer] external chat failed: {}", e.toString());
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

    private static String parseComment(String body) {
        JsonObject obj = JsonParser.parseString(body).getAsJsonObject();
        if (!obj.has("comment") || obj.get("comment").isJsonNull()) {
            return null;
        }
        return obj.get("comment").getAsString();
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
