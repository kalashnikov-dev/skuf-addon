package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.network.chat.Component;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerPlayer;
import net.minecraftforge.common.util.FakePlayer;

import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.BiConsumer;
import java.util.function.Consumer;
import java.util.regex.Pattern;

import javax.annotation.Nullable;

/**
 * Серверный ассемблер и контроллер Vision («Зрение» Бога А).
 *
 * Отвечает за:
 * - Детектор фраз-просьб посмотреть на экран в чате (isVisionTrigger);
 * - S2C-запросы кадра с автоматическим фоллбэком в обычный чат (4с);
 * - Сборку чанков (<= 24 КБ каждый, <= 180 КБ всего), проверку JPEG-сигнатуры и per-player кулдаун (20с);
 * - Склейку собранного JPEG с живым серверным looking_at (ObserverGuideContext) перед отправкой в observer-service.
 */
public final class ServerVisionAssembler {

    public static final int MAX_CHUNK_BYTES = 24_576;
    public static final int MAX_TOTAL_BYTES = 180_000;
    public static final int MAX_CHUNKS = 10;
    private static final long UPLOAD_TIMEOUT_MS = 10_000L;
    private static final long DEFAULT_COOLDOWN_MS = 8_000L;
    private static final long CHAT_FALLBACK_TIMEOUT_MS = 4_000L;

    public static final String AUTO_PEEK_PREFIX = "__AUTO_PEEK__:";
    public static final String FORCE_PEEK_PREFIX = "__FORCE_PEEK__:";
    public static final String LIVE_CALL_PREFIX = "__LIVE_CALL__:";
    public static final String DM_VISION_PREFIX = "__DM_VISION__:";
    public static final String HOVER_ASK_CAPTION = "? что это под курсором и как это скрафтить?";

    private static volatile long cooldownMs = DEFAULT_COOLDOWN_MS;
    private static volatile long testAutoPeekCooldownMs = -1L;
    private static volatile long lastAutoPeekMs = 0L;

    private static final Pattern BOGA_ADDRESSED_VISION = Pattern.compile(
            "(?:бог\\s*а|артур)[\\s\\S]{0,64}(?:зацен|посмотр|смотр|глян|оцен|видиш|скрин)" +
                    "|(?:зацен|посмотр|смотр|глян|оцен|видиш|скрин)[\\s\\S]{0,64}(?:бог\\s*а|артур)",
            Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE);

    private static final Pattern DIRECT_LOOK_PHRASE = Pattern.compile(
            "(?:\\b(?:зацени|глянь|посмотри|смотри|оцени)\\s+(?:сюда|сейчас|на\\s+это|куда\\s+я\\s+смотрю|базу|цех|постройк\\w*|дом|машин\\w*|кабел\\w*|че\\s+тут|что\\s+тут|чё\\s+тут|че\\s+построил|что\\s+построил)" +
                    "|\\b(?:куда|на\\s+что)\\s+я\\s+смотрю\\b" +
                    "|\\bчто\\s+(?:сейчас\\s+|именно\\s+)?(?:на\\s+экране|передо?\\s+мной)\\b" +
                    "|^\\s*а\\s+сейчас\\s*\\??\\s*$)",
            Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE);

    private static final Pattern VISUAL_SCENE_WORDS = Pattern.compile(
            "(?:баз[ауые]|постройк\\w*|\\bдом\\b|\\bдом[аеу]\\b|\\bцех\\w*|красив\\w*|выгляж\\w*|выгляд\\w*|скин\\w*" +
                    "|пейзаж\\w*|\\bвид\\b|интерьер\\w*|декор\\w*|дизайн\\w*|архитектур\\w*|скрин\\w*|фотк\\w*" +
                    "|картинк\\w*|экран\\w*\\s+целиком|покаж\\w*\\s+экран|что\\s+на\\s+фоне|какого\\s+цвета)",
            Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE);

    private static final Pattern DATA_SPECIFIC_WORDS = Pattern.compile(
            "(?:слот\\w*|хотбар\\w*|инвентар\\w*|в\\s+руке|в\\s+руках|от\\s+какого\\s+лица|первого\\s+лица" +
                    "|третьего\\s+лица|камер\\w*|почему\\s+[^\\n]{0,36}(?:не\\s+работ|встал|стоит|молчит)" +
                    "|станок|станк\\w*|машин\\w*|сундук\\w*|\\bхп\\b|здоровь\\w*|эффект\\w*|биом\\w*|координат\\w*" +
                    "|сколько\\s+(?:у\\s+меня|тут|вокруг|здесь|рядом)|\\bjei\\b|\\bemi\\b|рецепт\\w*|крафт\\w*" +
                    "|что\\s+(?:у\\s+меня|лежит|там|здесь|тут|в\\s+(?:\\S+\\s+)?слот)|че\\s+лежит|чё\\s+лежит)",
            Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE);

    private static final Pattern CLIENT_TELEMETRY_HINT = Pattern.compile(
            "(?:от\\s+какого\\s+лица|первого\\s+лица|третьего\\s+лица|камер\\w*|слот\\w*|хотбар\\w*|инвентар\\w*" +
                    "|экран\\w*|\\bгуи\\b|\\bgui\\b|\\bjei\\b|\\bemi\\b|мышк\\w*|курсор\\w*|крафт\\w*|рецепт\\w*" +
                    "|станок|станк\\w*|машин\\w*|сундук\\w*|\\bхп\\b|здоровь\\w*|эффект\\w*)",
            Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE);

    public enum VisionMode {
        DATA_ONLY,
        SCREENSHOT_AND_DATA
    }

    private record PendingGuiRequest(UUID playerId, Consumer<JsonObject> callback, ScheduledFuture<?> timeoutTask) {}

    private record CachedClientGui(JsonObject json, long tsMs) {}

    private static final Map<Integer, PendingGuiRequest> PENDING_GUI_REQUESTS = new ConcurrentHashMap<>();
    private static final Map<UUID, CachedClientGui> LAST_CLIENT_GUI = new ConcurrentHashMap<>();

    private static final ScheduledExecutorService FALLBACK_TIMER = Executors.newSingleThreadScheduledExecutor(r -> {
        Thread t = new Thread(r, "skuf-vision-timer");
        t.setDaemon(true);
        return t;
    });

    private static final AtomicInteger NEXT_REQUEST_ID = new AtomicInteger(1);
    private static final Map<Integer, PendingRequest> PENDING_REQUESTS = new ConcurrentHashMap<>();
    private static final Map<Integer, BiConsumer<byte[], JsonObject>> LIVE_CALL_CALLBACKS = new ConcurrentHashMap<>();
    private static final Map<UUID, PendingUpload> UPLOADS = new ConcurrentHashMap<>();
    private static final Map<UUID, Long> LAST_VISION_MS = new ConcurrentHashMap<>();

    public record PeekDirective(boolean autoPeek, boolean forcePeek, String reason) {}

    public enum Status {
        INCOMPLETE,
        COMPLETE,
        REJECTED
    }

    public record AssemblyResult(
                                 Status status,
                                 @Nullable byte[] jpegBytes,
                                 String caption,
                                 int requestId,
                                 @Nullable String rejectReason) {}

    private record PendingRequest(UUID playerId, String message, ScheduledFuture<?> fallbackTask) {}

    private static final class PendingUpload {

        final int requestId;
        final int total;
        final byte[][] chunks;
        final String caption;
        final long startedAtMs;
        int receivedCount;
        int totalBytes;

        PendingUpload(int requestId, int total, String caption, long startedAtMs) {
            this.requestId = requestId;
            this.total = total;
            this.chunks = new byte[total][];
            this.caption = caption;
            this.startedAtMs = startedAtMs;
        }
    }

    private ServerVisionAssembler() {}

    static void setCooldownMsForTest(long ms) {
        cooldownMs = Math.max(0L, ms);
    }

    static void setAutoPeekCooldownMsForTest(long ms) {
        testAutoPeekCooldownMs = ms;
    }

    static void resetForTest() {
        clearAll();
        cooldownMs = DEFAULT_COOLDOWN_MS;
        testAutoPeekCooldownMs = -1L;
        lastAutoPeekMs = 0L;
    }

    public static boolean isAutoPeekGloballyEnabled() {
        return ObserverConfig.AUTO_PEEK_ENABLED.get();
    }

    public static boolean canAutoPeekPlayer(@Nullable ServerPlayer player) {
        if (player == null || !ObserverConfig.AUTO_PEEK_ENABLED.get() || player.isDeadOrDying()) {
            return false;
        }
        UUID id = player.getUUID();
        if (VoiceCallManager.isPlayerInActiveCall(id) || DmChatNetwork.isDmScreenOpen(id)) {
            return false;
        }
        if (player.containerMenu != null && player.containerMenu != player.inventoryMenu) {
            return false;
        }
        return DmChatNetwork.PROACTIVE_ON.equals(DmChatNetwork.getProactiveMode(id));
    }

    public static boolean isDmVisionCaption(@Nullable String caption) {
        return caption != null && caption.startsWith(DM_VISION_PREFIX);
    }

    public static String stripDmVisionPrefix(@Nullable String caption) {
        if (!isDmVisionCaption(caption)) {
            return caption != null ? caption.trim() : "";
        }
        return caption.substring(DM_VISION_PREFIX.length()).trim();
    }

    @Nullable
    public static PeekDirective parsePeekCaption(@Nullable String caption) {
        if (caption == null) {
            return null;
        }
        if (caption.startsWith(FORCE_PEEK_PREFIX)) {
            return new PeekDirective(true, true, caption.substring(FORCE_PEEK_PREFIX.length()).trim());
        }
        if (caption.startsWith(AUTO_PEEK_PREFIX)) {
            return new PeekDirective(true, false, caption.substring(AUTO_PEEK_PREFIX.length()).trim());
        }
        return null;
    }

    private static long effectiveAutoPeekCooldownMs() {
        if (testAutoPeekCooldownMs >= 0L) {
            return testAutoPeekCooldownMs;
        }
        return ObserverConfig.AUTO_PEEK_COOLDOWN_MINUTES.get() * 60_000L;
    }

    public static void clearAll() {
        for (PendingRequest req : PENDING_REQUESTS.values()) {
            if (req.fallbackTask() != null) {
                req.fallbackTask().cancel(false);
            }
        }
        PENDING_REQUESTS.clear();
        for (PendingGuiRequest guiReq : PENDING_GUI_REQUESTS.values()) {
            if (guiReq.timeoutTask() != null) {
                guiReq.timeoutTask().cancel(false);
            }
        }
        PENDING_GUI_REQUESTS.clear();
        LAST_CLIENT_GUI.clear();
        LIVE_CALL_CALLBACKS.clear();
        UPLOADS.clear();
        LAST_VISION_MS.clear();
    }

    public static void onPlayerLogout(UUID playerId) {
        if (playerId == null) {
            return;
        }
        UPLOADS.remove(playerId);
        LAST_CLIENT_GUI.remove(playerId);
        PENDING_REQUESTS.entrySet().removeIf(entry -> {
            if (playerId.equals(entry.getValue().playerId())) {
                ScheduledFuture<?> task = entry.getValue().fallbackTask();
                if (task != null) {
                    task.cancel(false);
                }
                LIVE_CALL_CALLBACKS.remove(entry.getKey());
                return true;
            }
            return false;
        });
        PENDING_GUI_REQUESTS.entrySet().removeIf(entry -> {
            if (playerId.equals(entry.getValue().playerId())) {
                ScheduledFuture<?> task = entry.getValue().timeoutTask();
                if (task != null) {
                    task.cancel(false);
                }
                return true;
            }
            return false;
        });
    }

    /** Определяет, нужен ли реальный JPEG-скрин или достаточно свежих данных (Smart-Skip). */
    public static VisionMode decideVisionMode(
                                              @Nullable String message,
                                              @Nullable JsonObject clientGui,
                                              boolean explicitManual) {
        if (explicitManual) {
            return VisionMode.SCREENSHOT_AND_DATA;
        }
        boolean screenOpen = clientGui != null && clientGui.has("screen_open") &&
                clientGui.get("screen_open").getAsBoolean();
        boolean knownGui = clientGui != null && clientGui.has("known_gui") &&
                clientGui.get("known_gui").getAsBoolean();
        if (screenOpen && !knownGui) {
            return VisionMode.SCREENSHOT_AND_DATA;
        }
        if (isRecipeViewerScreenOpen(clientGui)) {
            return VisionMode.SCREENSHOT_AND_DATA;
        }
        String text = message != null ? message.trim() : "";
        if (VISUAL_SCENE_WORDS.matcher(text).find()) {
            return VisionMode.SCREENSHOT_AND_DATA;
        }
        if (DATA_SPECIFIC_WORDS.matcher(text).find()) {
            return VisionMode.DATA_ONLY;
        }
        if (screenOpen) {
            return VisionMode.DATA_ONLY;
        }
        return VisionMode.SCREENSHOT_AND_DATA;
    }

    /** Нужно ли дёргать лёгкий клиентский мини-снимок (0 мс на обычной болтовне). */
    private static boolean isRecipeViewerScreenOpen(@Nullable JsonObject clientGui) {
        if (clientGui == null) {
            return false;
        }
        return isViewerKeyRecipeOpen(clientGui, "jei") || isViewerKeyRecipeOpen(clientGui, "emi");
    }

    private static boolean isViewerKeyRecipeOpen(JsonObject clientGui, String key) {
        if (!clientGui.has(key) || !clientGui.get(key).isJsonObject()) {
            return false;
        }
        JsonObject viewer = clientGui.getAsJsonObject(key);
        return viewer.has("recipe_screen_open") && viewer.get("recipe_screen_open").isJsonPrimitive() &&
                viewer.get("recipe_screen_open").getAsBoolean();
    }

    public static boolean shouldRequestClientGuiTelemetry(@Nullable String message, boolean hasOpenContainer) {
        if (hasOpenContainer) {
            return true;
        }
        if (message == null || message.isBlank()) {
            return false;
        }
        return isVisionTrigger(message) ||
                ObserverGuideContext.isGuideQuery(message) ||
                CLIENT_TELEMETRY_HINT.matcher(message).find();
    }

    public static void mergeClientGui(JsonObject snapshot, @Nullable JsonObject clientGui) {
        if (snapshot != null && clientGui != null && !clientGui.entrySet().isEmpty()) {
            snapshot.add("client_gui", clientGui);
        }
    }

    @Nullable
    public static JsonObject getRecentClientGui(@Nullable UUID playerId) {
        if (playerId == null) {
            return null;
        }
        CachedClientGui cached = LAST_CLIENT_GUI.get(playerId);
        if (cached == null || (System.currentTimeMillis() - cached.tsMs()) > 3_500L) {
            return null;
        }
        return cached.json();
    }

    public static void requestClientGuiTelemetry(
                                                 @Nullable ServerPlayer player,
                                                 long timeoutMs,
                                                 Consumer<JsonObject> onComplete) {
        if (onComplete == null) {
            return;
        }
        if (player == null || player.getServer() == null || !player.getServer().isRunning() ||
                player.connection == null || player instanceof FakePlayer) {
            onComplete.accept(new JsonObject());
            return;
        }
        int reqId = NEXT_REQUEST_ID.getAndIncrement();
        if (reqId <= 0) {
            NEXT_REQUEST_ID.set(1);
            reqId = NEXT_REQUEST_ID.getAndIncrement();
        }
        final int finalReqId = reqId;
        MinecraftServer server = player.getServer();
        long waitMs = Math.max(50L, timeoutMs);
        ScheduledFuture<?> timeoutTask = FALLBACK_TIMER.schedule(() -> {
            PendingGuiRequest expired = PENDING_GUI_REQUESTS.remove(finalReqId);
            if (expired == null) {
                return;
            }
            if (server.isRunning()) {
                server.execute(() -> expired.callback().accept(new JsonObject()));
            }
        }, waitMs, TimeUnit.MILLISECONDS);
        PENDING_GUI_REQUESTS.put(finalReqId, new PendingGuiRequest(player.getUUID(), onComplete, timeoutTask));
        VisionNetwork.sendGuiTelemetryRequest(player, finalReqId);
    }

    public static void handleClientGuiTelemetryResponse(
                                                        @Nullable ServerPlayer player,
                                                        int requestId,
                                                        @Nullable String rawJson) {
        if (player == null) {
            return;
        }
        JsonObject parsed = new JsonObject();
        if (rawJson != null && !rawJson.isBlank()) {
            try {
                JsonElement el = JsonParser.parseString(rawJson);
                if (el != null && el.isJsonObject()) {
                    parsed = el.getAsJsonObject();
                }
            } catch (Throwable ignored) {}
        }
        if (!parsed.entrySet().isEmpty()) {
            LAST_CLIENT_GUI.put(player.getUUID(), new CachedClientGui(parsed, System.currentTimeMillis()));
        }
        if (requestId > 0) {
            PendingGuiRequest pending = PENDING_GUI_REQUESTS.remove(requestId);
            if (pending != null) {
                if (pending.timeoutTask() != null) {
                    pending.timeoutTask().cancel(false);
                }
                pending.callback().accept(parsed);
            }
        }
    }

    /** Явный запрос посмотреть экран/базу, не срабатывает на обычный чат («бог а привет», «посмотри в вики»). */
    public static boolean isVisionTrigger(@Nullable String message) {
        if (message == null || message.isBlank()) {
            return false;
        }
        String trimmed = message.trim();
        return BOGA_ADDRESSED_VISION.matcher(trimmed).find() ||
                DIRECT_LOOK_PHRASE.matcher(trimmed).find();
    }

    /** Запрос кадра по триггеру из чата с Smart-Skip (если достаточно данных) и фоллбэком при таймауте. */
    public static String buildChatVisionCaption(@Nullable String message, boolean isPrivate) {
        String clean = stripDmVisionPrefix(message);
        return isPrivate ? DM_VISION_PREFIX + clean : clean;
    }

    public static void requestFromChat(ServerPlayer player, String message) {
        requestFromChat(player, message, false);
    }

    public static void requestFromChat(ServerPlayer player, String message, boolean isPrivate) {
        if (player == null || player.getServer() == null) {
            return;
        }
        if (!ObserverConfig.ENABLED.get()) {
            return;
        }
        final String cleanMessage = stripDmVisionPrefix(message);
        requestClientGuiTelemetry(player, 300L, clientGui -> {
            if (player.hasDisconnected() || player.getServer() == null || !player.getServer().isRunning()) {
                return;
            }
            if (decideVisionMode(cleanMessage, clientGui, false) == VisionMode.DATA_ONLY) {
                SkufAddon.LOGGER.info(
                        "[Observer/Vision] Smart-Skip DATA_ONLY (private={}) for {}: '{}'",
                        isPrivate,
                        player.getGameProfile().getName(),
                        cleanMessage);
                JsonObject snapshot = ObserverGuideContext.captureSnapshot(player, cleanMessage, clientGui);
                if (isPrivate) {
                    ObserverHttpClient.sendPrivateChatEvent(player.getServer(), player, cleanMessage, snapshot);
                    return;
                }
                JsonObject payload = new JsonObject();
                payload.addProperty("message", cleanMessage);
                payload.addProperty("smart_skip", true);
                payload.add("guide_snapshot", snapshot);
                ObserverHttpClient.sendEventAndAnnounce(player.getServer(), player, "chat", payload, false, true);
                return;
            }
            dispatchChatScreenshotRequest(player, cleanMessage, isPrivate);
        });
    }

    private static void dispatchChatScreenshotRequest(ServerPlayer player, String message, boolean isPrivate) {
        long now = System.currentTimeMillis();
        Long last = LAST_VISION_MS.get(player.getUUID());
        if (last != null && (now - last) < cooldownMs) {
            sendPlainChatFallback(player.getServer(), player, message, "cooldown", isPrivate);
            return;
        }

        int reqId = NEXT_REQUEST_ID.getAndIncrement();
        if (reqId <= 0) {
            NEXT_REQUEST_ID.set(1);
            reqId = NEXT_REQUEST_ID.getAndIncrement();
        }
        final int finalReqId = reqId;
        final String effectiveCaption = buildChatVisionCaption(message, isPrivate);
        MinecraftServer server = player.getServer();
        UUID pid = player.getUUID();

        ScheduledFuture<?> fallback = FALLBACK_TIMER.schedule(() -> {
            PendingRequest expired = PENDING_REQUESTS.remove(finalReqId);
            if (expired == null || !server.isRunning()) {
                return;
            }
            server.execute(() -> {
                ServerPlayer target = server.getPlayerList().getPlayer(pid);
                if (target != null) {
                    sendPlainChatFallback(server, target, message, "timeout", isPrivate);
                }
            });
        }, CHAT_FALLBACK_TIMEOUT_MS, TimeUnit.MILLISECONDS);

        PENDING_REQUESTS.put(finalReqId, new PendingRequest(pid, effectiveCaption, fallback));
        VisionNetwork.sendCaptureRequest(player, finalReqId, effectiveCaption);
    }

    /** Прямой запрос кадра командой /boga look [комментарий]. */
    public static void requestFromCommand(ServerPlayer player, @Nullable String caption) {
        if (player == null) {
            return;
        }
        if (!ObserverConfig.ENABLED.get()) {
            player.sendSystemMessage(Component.literal("[Бог А] Observer выключен в конфиге."));
            return;
        }
        long now = System.currentTimeMillis();
        Long last = LAST_VISION_MS.get(player.getUUID());
        if (last != null && (now - last) < cooldownMs) {
            long waitSec = Math.max(1L, (cooldownMs - (now - last) + 999L) / 1000L);
            player.sendSystemMessage(Component.literal("[Бог А] Кулдаун зрения: подожди ещё " + waitSec + "с."));
            return;
        }

        int reqId = NEXT_REQUEST_ID.getAndIncrement();
        if (reqId <= 0) {
            NEXT_REQUEST_ID.set(1);
            reqId = NEXT_REQUEST_ID.getAndIncrement();
        }
        String safeCaption = caption != null ? caption.trim() : "";
        PENDING_REQUESTS.put(reqId, new PendingRequest(player.getUUID(), safeCaption, null));
        VisionNetwork.sendCaptureRequest(player, reqId, safeCaption);
        player.sendSystemMessage(Component.literal("[Бог А] Смотрю..."));
    }

    /** Тихий авто-запрос скрина игрока (без сообщения [Бог А] Смотрю...). */
    public static boolean requestAutoPeek(@Nullable ServerPlayer player, @Nullable String reason, boolean force) {
        if (player == null || player.getServer() == null || !ObserverConfig.ENABLED.get()) {
            return false;
        }
        UUID pid = player.getUUID();
        if (!force && !canAutoPeekPlayer(player)) {
            return false;
        }
        long now = System.currentTimeMillis();
        if (!force && lastAutoPeekMs > 0L && (now - lastAutoPeekMs) < effectiveAutoPeekCooldownMs()) {
            return false;
        }
        if (UPLOADS.containsKey(pid)) {
            return false;
        }
        int reqId = NEXT_REQUEST_ID.getAndIncrement();
        if (reqId <= 0) {
            NEXT_REQUEST_ID.set(1);
            reqId = NEXT_REQUEST_ID.getAndIncrement();
        }
        String safeReason = (reason != null && !reason.isBlank()) ? reason.trim() : "тишина на базе";
        String sentinel = (force ? FORCE_PEEK_PREFIX : AUTO_PEEK_PREFIX) + safeReason;
        PENDING_REQUESTS.put(reqId, new PendingRequest(pid, sentinel, null));
        lastAutoPeekMs = now;
        VisionNetwork.sendCaptureRequest(player, reqId, sentinel);
        SkufAddon.LOGGER.info(
                "[Observer/Vision] Silent auto-peek dispatched for {} (force={}, reason={})",
                player.getGameProfile().getName(),
                force,
                safeReason);
        return true;
    }

    /** Запрос свежего кадра для активного Live-звонка (/boga call -> look_at_screen). */
    public static void requestForLiveCall(
                                          @Nullable ServerPlayer player,
                                          BiConsumer<byte[], JsonObject> onComplete) {
        if (player == null || player.getServer() == null || !ObserverConfig.ENABLED.get() || onComplete == null) {
            return;
        }
        int reqId = NEXT_REQUEST_ID.getAndIncrement();
        if (reqId <= 0) {
            NEXT_REQUEST_ID.set(1);
            reqId = NEXT_REQUEST_ID.getAndIncrement();
        }
        final int finalReqId = reqId;
        ScheduledFuture<?> timeoutTask = FALLBACK_TIMER.schedule(() -> {
            PENDING_REQUESTS.remove(finalReqId);
            LIVE_CALL_CALLBACKS.remove(finalReqId);
        }, 5_000L, TimeUnit.MILLISECONDS);
        PENDING_REQUESTS.put(finalReqId, new PendingRequest(player.getUUID(), LIVE_CALL_PREFIX, timeoutTask));
        LIVE_CALL_CALLBACKS.put(finalReqId, onComplete);
        VisionNetwork.sendCaptureRequest(player, finalReqId, LIVE_CALL_PREFIX);
    }

    /** Приём чанка от клиента на сервере. */
    public static void handleChunkFromPlayer(
                                             @Nullable ServerPlayer player,
                                             int requestId,
                                             int index,
                                             int total,
                                             byte[] data,
                                             @Nullable String caption) {
        if (player == null || player.getServer() == null || !ObserverConfig.ENABLED.get()) {
            return;
        }
        AssemblyResult res = acceptChunk(player.getUUID(), requestId, index, total, data, caption);
        if (res.status() == Status.REJECTED) {
            SkufAddon.LOGGER.warn(
                    "[Observer/Vision] rejected upload from {}: {}",
                    player.getGameProfile().getName(),
                    res.rejectReason());
            if ("cooldown".equals(res.rejectReason()) && requestId == 0) {
                player.displayClientMessage(Component.literal("[Бог А] Кулдаун зрения — подожди пару секунд."), true);
            }
            return;
        }
        if (res.status() != Status.COMPLETE || res.jpegBytes() == null) {
            return;
        }

        MinecraftServer server = player.getServer();
        String effCaption = res.caption();
        byte[] jpeg = res.jpegBytes();
        JsonObject cachedGui = getRecentClientGui(player.getUUID());
        if (effCaption.startsWith(LIVE_CALL_PREFIX)) {
            BiConsumer<byte[], JsonObject> cb = LIVE_CALL_CALLBACKS.remove(res.requestId());
            if (cb != null) {
                server.execute(() -> {
                    if (!server.isRunning()) {
                        return;
                    }
                    JsonObject snapshot = ObserverGuideContext.captureSnapshot(player, "live_call", cachedGui);
                    cb.accept(jpeg, snapshot);
                });
            }
            return;
        }
        PeekDirective peek = parsePeekCaption(effCaption);
        server.execute(() -> {
            if (!server.isRunning()) {
                return;
            }
            if (isDmVisionCaption(effCaption)) {
                String cleanCap = stripDmVisionPrefix(effCaption);
                long nowSec = System.currentTimeMillis() / 1000L;
                String dmShown = cleanCap.isEmpty() ? "[скрин экрана]" : "[скрин экрана] " + cleanCap;
                DmChatNetwork.pushMessage(
                        player,
                        new DmChatNetwork.DmEntry(0L, false, false, nowSec, dmShown),
                        true);
                JsonObject snapshot = ObserverGuideContext.captureSnapshot(player, cleanCap, cachedGui);
                ObserverHttpClient.sendPrivateVisionEvent(server, player, cleanCap, jpeg, snapshot);
                return;
            }
            if (peek != null) {
                JsonObject snapshot = ObserverGuideContext.captureSnapshot(player, peek.reason(), cachedGui);
                ObserverHttpClient.sendAutoPeekVisionEvent(
                        server,
                        player,
                        peek.reason(),
                        peek.forcePeek(),
                        jpeg,
                        snapshot);
                return;
            }
            JsonObject snapshot = ObserverGuideContext.captureSnapshot(player, effCaption, cachedGui);
            ObserverHttpClient.sendVisionEvent(server, player, effCaption, jpeg, snapshot);
        });
    }

    /** Чистая потокобезопасная сборка и валидация чанков JPEG. */
    public static AssemblyResult acceptChunk(
                                             UUID playerId,
                                             int requestId,
                                             int index,
                                             int total,
                                             @Nullable byte[] data,
                                             @Nullable String caption) {
        if (playerId == null) {
            return new AssemblyResult(Status.REJECTED, null, "", requestId, "null_player");
        }
        if (total < 1 || total > MAX_CHUNKS || index < 0 || index >= total) {
            UPLOADS.remove(playerId);
            return new AssemblyResult(Status.REJECTED, null, "", requestId, "invalid_chunk_bounds");
        }
        if (data == null || data.length == 0 || data.length > MAX_CHUNK_BYTES) {
            UPLOADS.remove(playerId);
            return new AssemblyResult(Status.REJECTED, null, "", requestId, "invalid_chunk_size");
        }

        long now = System.currentTimeMillis();
        synchronized (UPLOADS) {
            PendingUpload cur = UPLOADS.get(playerId);
            if (cur == null || cur.requestId != requestId || cur.total != total ||
                    (now - cur.startedAtMs) > UPLOAD_TIMEOUT_MS) {
                cur = new PendingUpload(requestId, total, caption != null ? caption.trim() : "", now);
                UPLOADS.put(playerId, cur);
            }

            if (cur.chunks[index] == null) {
                if (cur.totalBytes + data.length > MAX_TOTAL_BYTES) {
                    UPLOADS.remove(playerId);
                    return new AssemblyResult(Status.REJECTED, null, "", requestId, "max_total_exceeded");
                }
                cur.chunks[index] = data.clone();
                cur.receivedCount++;
                cur.totalBytes += data.length;
            }

            if (cur.receivedCount < cur.total) {
                return new AssemblyResult(Status.INCOMPLETE, null, cur.caption, requestId, null);
            }

            UPLOADS.remove(playerId);
            byte[] full = new byte[cur.totalBytes];
            int offset = 0;
            for (byte[] chunk : cur.chunks) {
                if (chunk == null) {
                    return new AssemblyResult(Status.REJECTED, null, "", requestId, "missing_chunk");
                }
                System.arraycopy(chunk, 0, full, offset, chunk.length);
                offset += chunk.length;
            }

            if (!isJpegMagic(full)) {
                return new AssemblyResult(Status.REJECTED, null, "", requestId, "invalid_jpeg_magic");
            }

            String finalCaption = cur.caption;
            if (requestId > 0) {
                PendingRequest req = PENDING_REQUESTS.remove(requestId);
                if (req != null) {
                    if (req.fallbackTask() != null) {
                        req.fallbackTask().cancel(false);
                    }
                    if (finalCaption.isEmpty() && !req.message().isEmpty()) {
                        finalCaption = req.message();
                    }
                }
            }

            boolean forcePeek = finalCaption.startsWith(FORCE_PEEK_PREFIX) ||
                    finalCaption.startsWith(LIVE_CALL_PREFIX);
            Long last = LAST_VISION_MS.get(playerId);
            if (!forcePeek && last != null && (now - last) < cooldownMs) {
                return new AssemblyResult(Status.REJECTED, null, "", requestId, "cooldown");
            }
            LAST_VISION_MS.put(playerId, now);
            return new AssemblyResult(Status.COMPLETE, full, finalCaption, requestId, null);
        }
    }

    private static boolean isJpegMagic(byte[] bytes) {
        return bytes.length >= 3 &&
                bytes[0] == (byte) 0xFF &&
                bytes[1] == (byte) 0xD8 &&
                bytes[2] == (byte) 0xFF;
    }

    private static void sendPlainChatFallback(MinecraftServer server, ServerPlayer player, String raw,
                                              String skipReason, boolean isPrivate) {
        JsonObject telemetry = ObserverGuideContext.captureSceneTelemetry(player);
        if (isPrivate) {
            ObserverHttpClient.sendPrivateChatEvent(server, player, raw, telemetry);
            return;
        }
        JsonObject payload = new JsonObject();
        payload.addProperty("message", raw);
        payload.addProperty("vision_skipped", skipReason);
        payload.add("guide_snapshot", telemetry);
        ObserverHttpClient.sendEventAndAnnounce(server, player, "chat", payload, false, true);
    }
}
