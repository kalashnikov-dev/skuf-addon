package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.network.chat.Component;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerPlayer;

import com.google.gson.JsonObject;

import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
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
    private static final long DEFAULT_COOLDOWN_MS = 20_000L;
    private static final long CHAT_FALLBACK_TIMEOUT_MS = 4_000L;

    private static volatile long cooldownMs = DEFAULT_COOLDOWN_MS;

    private static final Pattern BOGA_ADDRESSED_VISION = Pattern.compile(
            "(?:бог\\s*а|артур)[\\s\\S]{0,64}(?:зацен|посмотр|глян|оцен|видиш|скрин)" +
                    "|(?:зацен|посмотр|глян|оцен|видиш|скрин)[\\s\\S]{0,64}(?:бог\\s*а|артур)",
            Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE);

    private static final Pattern DIRECT_LOOK_PHRASE = Pattern.compile(
            "\\b(?:зацени|глянь|посмотри|оцени)\\s+(?:сюда|на\\s+это|базу|цех|постройк\\w*|дом|машин\\w*|кабел\\w*|че\\s+тут|что\\s+тут|чё\\s+тут|че\\s+построил|что\\s+построил)",
            Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE);

    private static final ScheduledExecutorService FALLBACK_TIMER = Executors.newSingleThreadScheduledExecutor(r -> {
        Thread t = new Thread(r, "skuf-vision-timer");
        t.setDaemon(true);
        return t;
    });

    private static final AtomicInteger NEXT_REQUEST_ID = new AtomicInteger(1);
    private static final Map<Integer, PendingRequest> PENDING_REQUESTS = new ConcurrentHashMap<>();
    private static final Map<UUID, PendingUpload> UPLOADS = new ConcurrentHashMap<>();
    private static final Map<UUID, Long> LAST_VISION_MS = new ConcurrentHashMap<>();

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

    static void resetForTest() {
        clearAll();
        cooldownMs = DEFAULT_COOLDOWN_MS;
    }

    public static void clearAll() {
        for (PendingRequest req : PENDING_REQUESTS.values()) {
            if (req.fallbackTask() != null) {
                req.fallbackTask().cancel(false);
            }
        }
        PENDING_REQUESTS.clear();
        UPLOADS.clear();
        LAST_VISION_MS.clear();
    }

    public static void onPlayerLogout(UUID playerId) {
        if (playerId == null) {
            return;
        }
        UPLOADS.remove(playerId);
        PENDING_REQUESTS.entrySet().removeIf(entry -> {
            if (playerId.equals(entry.getValue().playerId())) {
                ScheduledFuture<?> task = entry.getValue().fallbackTask();
                if (task != null) {
                    task.cancel(false);
                }
                return true;
            }
            return false;
        });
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

    /** Запрос кадра по триггеру из чата с автоматическим фоллбэком в обычный чат при таймауте клиента. */
    public static void requestFromChat(ServerPlayer player, String message) {
        if (player == null || player.getServer() == null) {
            return;
        }
        if (!ObserverConfig.ENABLED.get()) {
            return;
        }
        long now = System.currentTimeMillis();
        Long last = LAST_VISION_MS.get(player.getUUID());
        if (last != null && (now - last) < cooldownMs) {
            sendPlainChatFallback(player.getServer(), player, message);
            return;
        }

        int reqId = NEXT_REQUEST_ID.getAndIncrement();
        if (reqId <= 0) {
            NEXT_REQUEST_ID.set(1);
            reqId = NEXT_REQUEST_ID.getAndIncrement();
        }
        final int finalReqId = reqId;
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
                    sendPlainChatFallback(server, target, message);
                }
            });
        }, CHAT_FALLBACK_TIMEOUT_MS, TimeUnit.MILLISECONDS);

        PENDING_REQUESTS.put(finalReqId, new PendingRequest(pid, message, fallback));
        VisionNetwork.sendCaptureRequest(player, finalReqId, message);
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
        server.execute(() -> {
            if (!server.isRunning()) {
                return;
            }
            JsonObject snapshot = ObserverGuideContext.captureSnapshot(player, effCaption);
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

            Long last = LAST_VISION_MS.get(playerId);
            if (last != null && (now - last) < cooldownMs) {
                return new AssemblyResult(Status.REJECTED, null, "", requestId, "cooldown");
            }
            LAST_VISION_MS.put(playerId, now);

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
            return new AssemblyResult(Status.COMPLETE, full, finalCaption, requestId, null);
        }
    }

    private static boolean isJpegMagic(byte[] bytes) {
        return bytes.length >= 3 &&
                bytes[0] == (byte) 0xFF &&
                bytes[1] == (byte) 0xD8 &&
                bytes[2] == (byte) 0xFF;
    }

    private static void sendPlainChatFallback(MinecraftServer server, ServerPlayer player, String raw) {
        JsonObject payload = new JsonObject();
        payload.addProperty("message", raw);
        ObserverHttpClient.sendEventAndAnnounce(server, player, "chat", payload, false, true);
    }
}
