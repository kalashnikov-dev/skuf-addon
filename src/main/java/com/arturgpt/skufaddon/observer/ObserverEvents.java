package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.advancements.Advancement;
import net.minecraft.advancements.DisplayInfo;
import net.minecraft.core.BlockPos;
import net.minecraft.resources.ResourceKey;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.damagesource.DamageSource;
import net.minecraft.world.level.Level;
import net.minecraftforge.common.MinecraftForge;
import net.minecraftforge.event.ServerChatEvent;
import net.minecraftforge.event.TickEvent;
import net.minecraftforge.event.entity.living.LivingDeathEvent;
import net.minecraftforge.event.entity.player.AdvancementEvent;
import net.minecraftforge.event.entity.player.PlayerEvent;
import net.minecraftforge.event.server.ServerStartedEvent;
import net.minecraftforge.event.server.ServerStoppingEvent;
import net.minecraftforge.eventbus.api.SubscribeEvent;
import net.minecraftforge.fml.ModList;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;

import java.util.ArrayDeque;
import java.util.Deque;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import javax.annotation.Nullable;

/**
 * «Уши» наблюдателя.
 *
 * Обычные (join) — не чаще раз в cooldownSeconds (~5 мин).
 * Важные (death, advancement, dimension) — всегда.
 * Чат — каждое сообщение уходит в ИИ; отвечать или молчать решает модель.
 */
public final class ObserverEvents {

    private static final int PULSE_INTERVAL_TICKS = 2400; // 2 минуты
    private static final long AFK_THRESHOLD_MS = 10 * 60_000L;
    private static final long SILENCE_THRESHOLD_MS = 15 * 60_000L;
    private static final long MISHAP_WINDOW_MS = 10 * 60_000L;
    private static final Pattern PRIVATE_DM_PREFIX = Pattern.compile(
            "^\\s*@(?:а|a|бога)\\s+(.+?)\\s*$",
            Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE);

    private record PlayerActivity(BlockPos pos, long lastMovedMs) {}

    private static final Map<UUID, PlayerActivity> PLAYER_ACTIVITY = new HashMap<>();
    private static final Deque<Long> RECENT_MISHAPS = new ArrayDeque<>();
    private static volatile long lastChatActivityMs = System.currentTimeMillis();
    private int pulseTickCounter = 0;

    private ObserverEvents() {}

    public static void init() {
        MinecraftForge.EVENT_BUS.register(new ObserverEvents());
        MinecraftForge.EVENT_BUS.addListener(ObserverCommand::onRegisterCommands);
        if (ModList.get().isLoaded("ftbquests")) {
            FtbQuestsBridge.registerMilestoneListeners();
        }
        SkufAddon.LOGGER.info(
                "Observer events registered " +
                        "(join=ordinary; death/report/tilt=critical; advancement/dimension/quests=notable; chat=always-analyze; /boga + server_pulse)");
    }

    /** Учитывает игровой косяк (смерть / плавка кабеля УТ) для якоря mishap_spree. */
    public static void recordServerMishap() {
        long now = System.currentTimeMillis();
        synchronized (RECENT_MISHAPS) {
            RECENT_MISHAPS.addLast(now);
            pruneMishapsLocked(now);
        }
    }

    private static int pruneAndCountMishaps(long now) {
        synchronized (RECENT_MISHAPS) {
            pruneMishapsLocked(now);
            return RECENT_MISHAPS.size();
        }
    }

    private static void pruneMishapsLocked(long now) {
        while (!RECENT_MISHAPS.isEmpty() && (now - RECENT_MISHAPS.peekFirst()) > MISHAP_WINDOW_MS) {
            RECENT_MISHAPS.removeFirst();
        }
    }

    @SubscribeEvent
    public void onServerStarted(ServerStartedEvent event) {
        ObserverInboundHttp.start(event.getServer());
        lastChatActivityMs = System.currentTimeMillis();
        PLAYER_ACTIVITY.clear();
        synchronized (RECENT_MISHAPS) {
            RECENT_MISHAPS.clear();
        }
        pulseTickCounter = 0;
    }

    @SubscribeEvent
    public void onServerStopping(ServerStoppingEvent event) {
        ObserverInboundHttp.stop();
        ObserverHttpClient.clearPendingOnShutdown();
        VoiceCallManager.shutdown();
        ServerVisionAssembler.clearAll();
        SvcVoiceBridge.shutdown();
        PLAYER_ACTIVITY.clear();
    }

    /**
     * Лёгкий Signal-first пульс раз в 2 минуты (0 нагрузки):
     * шлёт server_pulse только если есть реальный якорь (AFK > 10м, тишина > 15м, серия косяков >= 2).
     */
    @SubscribeEvent
    public void onServerTick(TickEvent.ServerTickEvent event) {
        if (event.phase != TickEvent.Phase.END || !ObserverConfig.ENABLED.get()) {
            return;
        }
        if (++pulseTickCounter < PULSE_INTERVAL_TICKS) {
            return;
        }
        pulseTickCounter = 0;

        MinecraftServer server = event.getServer();
        if (server == null) {
            return;
        }
        List<ServerPlayer> players = server.getPlayerList().getPlayers();
        if (players.isEmpty()) {
            return;
        }

        long now = System.currentTimeMillis();
        JsonArray anchors = new JsonArray();

        for (ServerPlayer p : players) {
            UUID id = p.getUUID();
            BlockPos pos = p.blockPosition();
            PlayerActivity prev = PLAYER_ACTIVITY.get(id);
            if (prev == null || !prev.pos().equals(pos)) {
                PLAYER_ACTIVITY.put(id, new PlayerActivity(pos, now));
            } else if ((now - prev.lastMovedMs()) >= AFK_THRESHOLD_MS) {
                JsonObject afk = new JsonObject();
                afk.addProperty("kind", "player_afk");
                afk.addProperty("player", p.getGameProfile().getName());
                afk.addProperty("minutes", (now - prev.lastMovedMs()) / 60_000L);
                anchors.add(afk);
            }
        }

        int mishaps = pruneAndCountMishaps(now);
        if (mishaps >= 2) {
            JsonObject spree = new JsonObject();
            spree.addProperty("kind", "mishap_spree");
            spree.addProperty("count", mishaps);
            anchors.add(spree);
        }

        long silenceMs = now - lastChatActivityMs;
        if (silenceMs >= SILENCE_THRESHOLD_MS) {
            JsonObject silent = new JsonObject();
            silent.addProperty("kind", "chat_silence");
            silent.addProperty("minutes", silenceMs / 60_000L);
            anchors.add(silent);
        }

        if (anchors.isEmpty()) {
            return;
        }

        // При долгой тишине сначала пробуем тихий auto-peek у игрока (с opt-out /boga peek off)
        if (silenceMs >= SILENCE_THRESHOLD_MS && players.size() > 0) {
            ServerPlayer peekTarget = null;
            String peekReason = "тишина " + (silenceMs / 60_000L) + " мин";
            for (ServerPlayer p : players) {
                if (!ServerVisionAssembler.isPeekEnabled(p.getUUID())) {
                    continue;
                }
                PlayerActivity act = PLAYER_ACTIVITY.get(p.getUUID());
                if (act != null && (now - act.lastMovedMs()) >= AFK_THRESHOLD_MS) {
                    peekTarget = p;
                    peekReason = "AFK " + ((now - act.lastMovedMs()) / 60_000L) + " мин";
                    break;
                }
                if (peekTarget == null) {
                    peekTarget = p;
                }
            }
            if (peekTarget != null && ServerVisionAssembler.requestAutoPeek(peekTarget, peekReason, false)) {
                return;
            }
        }

        JsonObject payload = new JsonObject();
        payload.add("anchors", anchors);
        ObserverHttpClient.sendWorldEvent(
                server,
                null,
                "server_pulse",
                payload,
                ObserverHttpClient.EventPriority.ORDINARY,
                null,
                null);
    }

    @SubscribeEvent
    public void onPlayerLogin(PlayerEvent.PlayerLoggedInEvent event) {
        if (!ObserverConfig.ENABLED.get()) {
            return;
        }
        if (event.getEntity().level().isClientSide()) {
            return;
        }
        if (!(event.getEntity() instanceof ServerPlayer player)) {
            return;
        }

        String name = player.getGameProfile().getName();
        SkufAddon.LOGGER.info("[Observer] player joined: {}", name);

        ObserverHttpClient.sendEventAndAnnounce(
                player.getServer(),
                player,
                "join",
                new JsonObject(),
                false);
    }

    @SubscribeEvent
    public void onPlayerLogout(PlayerEvent.PlayerLoggedOutEvent event) {
        if (!ObserverConfig.ENABLED.get()) {
            return;
        }
        if (event.getEntity().level().isClientSide()) {
            return;
        }

        UUID uuid = event.getEntity().getUUID();
        VoiceCallManager.onPlayerLogout(uuid);
        ServerVisionAssembler.onPlayerLogout(uuid);
        SvcVoiceBridge.onPlayerLogout(uuid);
        VoiceMicManager.clearPlayer(uuid);
        String name = event.getEntity().getGameProfile().getName();
        SkufAddon.LOGGER.info("[Observer] player left: {}", name);
    }

    @Nullable
    public static String extractPrivateDmMessage(@Nullable String raw) {
        if (raw == null || raw.isBlank()) {
            return null;
        }
        Matcher m = PRIVATE_DM_PREFIX.matcher(raw);
        if (!m.matches()) {
            return null;
        }
        String body = m.group(1).trim();
        return body.isEmpty() ? null : body;
    }

    public static void dispatchPrivateDm(ServerPlayer player, String dmText) {
        String clean = dmText == null ? "" : dmText.trim();
        if (player == null || clean.isEmpty() || player.getServer() == null) {
            return;
        }
        MinecraftServer server = player.getServer();
        ObserverHttpClient.cancelPendingPrivateDelivery(player.getUUID());
        long nowSec = System.currentTimeMillis() / 1000L;
        DmChatNetwork.pushMessage(player, new DmChatNetwork.DmEntry(0L, false, false, nowSec, clean), true);
        DmChatNetwork.pushStage(player, DmChatNetwork.STAGE_READING, DmChatNetwork.computeReadingMs(clean));
        boolean isGuide = ObserverGuideContext.isGuideQuery(clean);
        boolean hasContainer = player.containerMenu != null && player.containerMenu != player.inventoryMenu;
        if (ServerVisionAssembler.shouldRequestClientGuiTelemetry(clean, hasContainer)) {
            ServerVisionAssembler.requestClientGuiTelemetry(player, 300L, clientGui -> {
                if (player.hasDisconnected() || !server.isRunning()) {
                    return;
                }
                JsonObject snap = isGuide ? ObserverGuideContext.captureSnapshot(player, clean) :
                        ObserverGuideContext.captureSceneTelemetry(player);
                ServerVisionAssembler.mergeClientGui(snap, clientGui);
                ObserverHttpClient.sendPrivateChatEvent(server, player, clean, snap);
            });
            return;
        }
        JsonObject guideSnapshot = isGuide ? ObserverGuideContext.captureSnapshot(player, clean) :
                ObserverGuideContext.captureSceneTelemetry(player);
        ObserverHttpClient.sendPrivateChatEvent(server, player, clean, guideSnapshot);
    }

    /**
     * Любое сообщение в чате → ИИ сам решает: ответить или SKIP.
     * Сообщения вида «@а <текст>» перехватываются до общего чата и уходят в ЛС.
     */
    @SubscribeEvent
    public void onServerChat(ServerChatEvent event) {
        if (!ObserverConfig.ENABLED.get()) {
            return;
        }

        String raw = event.getRawText();
        if (raw == null || raw.isBlank()) {
            return;
        }
        // Команды (/gamemode и т.п.) не анализируем
        if (raw.trim().startsWith("/")) {
            return;
        }

        ServerPlayer player = event.getPlayer();
        String dmBody = extractPrivateDmMessage(raw);
        if (dmBody != null && player.getServer() != null) {
            event.setCanceled(true);
            SkufAddon.LOGGER.info(
                    "[Observer] private DM: {} -> '{}'", player.getGameProfile().getName(), dmBody);
            player.getServer().execute(() -> dispatchPrivateDm(player, dmBody));
            return;
        }

        lastChatActivityMs = System.currentTimeMillis();
        PLAYER_ACTIVITY.put(player.getUUID(), new PlayerActivity(player.blockPosition(), lastChatActivityMs));
        SkufAddon.LOGGER.info(
                "[Observer] chat: {} -> '{}'", player.getGameProfile().getName(), raw);

        if (ServerVisionAssembler.isVisionTrigger(raw) && player.getServer() != null) {
            player.getServer().execute(() -> ServerVisionAssembler.requestFromChat(player, raw));
            return;
        }

        if (player.getServer() != null) {
            final MinecraftServer srv = player.getServer();
            final boolean isGuide = ObserverGuideContext.isGuideQuery(raw);
            // ServerChatEvent может выполняться в async chat-потоке, где Level.getBlockEntity() возвращает null.
            // Собираем снимок строго на Server main thread, чтобы читать сундуки, машины и FTB Quests.
            srv.execute(() -> {
                boolean hasContainer = player.containerMenu != null &&
                        player.containerMenu != player.inventoryMenu;
                if (ServerVisionAssembler.shouldRequestClientGuiTelemetry(raw, hasContainer)) {
                    ServerVisionAssembler.requestClientGuiTelemetry(player, 300L, clientGui -> {
                        if (player.hasDisconnected() || !srv.isRunning()) {
                            return;
                        }
                        JsonObject snap = isGuide ? ObserverGuideContext.captureSnapshot(player, raw) :
                                ObserverGuideContext.captureSceneTelemetry(player);
                        ServerVisionAssembler.mergeClientGui(snap, clientGui);
                        JsonObject payload = new JsonObject();
                        payload.addProperty("message", raw);
                        payload.add("guide_snapshot", snap);
                        ObserverHttpClient.sendEventAndAnnounce(srv, player, "chat", payload, false, true);
                    });
                    return;
                }
                JsonObject snap = isGuide ? ObserverGuideContext.captureSnapshot(player, raw) :
                        ObserverGuideContext.captureSceneTelemetry(player);
                JsonObject payload = new JsonObject();
                payload.addProperty("message", raw);
                payload.add("guide_snapshot", snap);
                ObserverHttpClient.sendEventAndAnnounce(srv, player, "chat", payload, false, true);
            });
            return;
        }

        JsonObject payload = new JsonObject();
        payload.addProperty("message", raw);
        ObserverHttpClient.sendEventAndAnnounce(
                player.getServer(),
                player,
                "chat",
                payload,
                false,
                true);
    }

    @SubscribeEvent
    public void onLivingDeath(LivingDeathEvent event) {
        if (!ObserverConfig.ENABLED.get()) {
            return;
        }
        if (event.getEntity().level().isClientSide()) {
            return;
        }
        if (!(event.getEntity() instanceof ServerPlayer player)) {
            return;
        }

        DamageSource source = event.getSource();
        String cause = source.getMsgId();

        JsonObject payload = new JsonObject();
        payload.addProperty("cause", cause);

        SkufAddon.LOGGER.info("[Observer] player died: {} ({})", player.getGameProfile().getName(), cause);
        recordServerMishap();

        ObserverHttpClient.sendWorldEvent(
                player.getServer(),
                player,
                "death",
                payload,
                ObserverHttpClient.EventPriority.CRITICAL,
                player.blockPosition(),
                player.level().dimension().location().toString());
    }

    /**
     * Ачивка (не recipe-unlock) — редкий мемный момент прогресса.
     */
    @SubscribeEvent
    public void onAdvancementEarn(AdvancementEvent.AdvancementEarnEvent event) {
        if (!ObserverConfig.ENABLED.get()) {
            return;
        }
        if (event.getEntity().level().isClientSide()) {
            return;
        }
        if (!(event.getEntity() instanceof ServerPlayer player)) {
            return;
        }

        Advancement advancement = event.getAdvancement();
        ResourceLocation id = advancement.getId();
        DisplayInfo display = advancement.getDisplay();

        // Recipe-book unlock'и спамят и часто без display — пропускаем
        if (display == null || id.getPath().startsWith("recipes/")) {
            return;
        }

        JsonObject payload = new JsonObject();
        payload.addProperty("advancement_id", id.toString());
        payload.addProperty("title", display.getTitle().getString());
        payload.addProperty("frame", display.getFrame().getName());

        SkufAddon.LOGGER.info(
                "[Observer] advancement: {} -> {} ({})",
                player.getGameProfile().getName(),
                id,
                display.getTitle().getString());

        ObserverHttpClient.sendEventAndAnnounce(
                player.getServer(),
                player,
                "advancement",
                payload,
                true);
    }

    /**
     * Смена измерения (Nether / End / кастом) — всегда повод для реплики.
     */
    @SubscribeEvent
    public void onDimensionChange(PlayerEvent.PlayerChangedDimensionEvent event) {
        if (!ObserverConfig.ENABLED.get()) {
            return;
        }
        if (event.getEntity().level().isClientSide()) {
            return;
        }
        if (!(event.getEntity() instanceof ServerPlayer player)) {
            return;
        }

        ResourceKey<Level> from = event.getFrom();
        ResourceKey<Level> to = event.getTo();

        JsonObject payload = new JsonObject();
        payload.addProperty("from", from.location().toString());
        payload.addProperty("to", to.location().toString());

        SkufAddon.LOGGER.info(
                "[Observer] dimension: {} {} -> {}",
                player.getGameProfile().getName(),
                from.location(),
                to.location());

        ObserverHttpClient.sendEventAndAnnounce(
                player.getServer(),
                player,
                "dimension",
                payload,
                true);
    }
}
