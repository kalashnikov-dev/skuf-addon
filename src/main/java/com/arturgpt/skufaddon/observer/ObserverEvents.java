package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.advancements.Advancement;
import net.minecraft.advancements.DisplayInfo;
import net.minecraft.core.BlockPos;
import net.minecraft.resources.ResourceKey;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.stats.Stats;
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

    private static final int PULSE_INTERVAL_TICKS = 1200; // 1 минута (лёгкий скан, решения принимает StorytellerPacer)
    private static final long AFK_THRESHOLD_MS = 10 * 60_000L;
    private static final long LOW_VITALS_HOLD_MS = 60_000L;
    private static final long SILENCE_THRESHOLD_MS = 15 * 60_000L;
    private static final long FOLLOWUP_SILENCE_MS = 6 * 60_000L;
    private static final long MISHAP_WINDOW_MS = 10 * 60_000L;
    private static final Pattern PRIVATE_DM_PREFIX = Pattern.compile(
            "^\\s*@(?:а|a|бога)\\s+(.+?)\\s*$",
            Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE);

    private record PlayerActivity(
                                  BlockPos pos,
                                  long lastMovedMs,
                                  long lowVitalsSinceMs,
                                  boolean wasAfk,
                                  long lastAfkExitMs) {}

    private record MishapRecord(long ts, @Nullable String playerName, String detail) {}

    private static final Map<UUID, PlayerActivity> PLAYER_ACTIVITY = new HashMap<>();
    private static final Deque<MishapRecord> RECENT_MISHAPS = new ArrayDeque<>();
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

    /** Учитывает игровой косяк (смерть / плавка кабеля УТ) для якорей single_mishap / mishap_spree. */
    public static void recordServerMishap() {
        recordServerMishap(null, "смерть или сбой станка");
    }

    public static void recordServerMishap(@Nullable ServerPlayer player, String detail) {
        long now = System.currentTimeMillis();
        String pname = player != null ? player.getGameProfile().getName() : null;
        synchronized (RECENT_MISHAPS) {
            RECENT_MISHAPS.addLast(new MishapRecord(now, pname, detail != null ? detail : ""));
            pruneMishapsLocked(now);
        }
    }

    private static int pruneAndCountMishaps(long now) {
        synchronized (RECENT_MISHAPS) {
            pruneMishapsLocked(now);
            return RECENT_MISHAPS.size();
        }
    }

    @Nullable
    private static MishapRecord findRecentMishapForPlayer(long now, String playerName) {
        if (playerName == null || playerName.isBlank()) {
            return null;
        }
        synchronized (RECENT_MISHAPS) {
            pruneMishapsLocked(now);
            MishapRecord match = null;
            for (MishapRecord rec : RECENT_MISHAPS) {
                if (rec.playerName() != null && rec.playerName().equalsIgnoreCase(playerName)) {
                    match = rec;
                }
            }
            return match;
        }
    }

    private static void pruneMishapsLocked(long now) {
        while (!RECENT_MISHAPS.isEmpty() && (now - RECENT_MISHAPS.peekFirst().ts()) > MISHAP_WINDOW_MS) {
            RECENT_MISHAPS.removeFirst();
        }
    }

    public static boolean isUuidEligibleForProactive(@Nullable UUID playerUuid) {
        if (playerUuid == null) {
            return false;
        }
        if (VoiceCallManager.isPlayerInActiveCall(playerUuid) || DmChatNetwork.isDmScreenOpen(playerUuid)) {
            return false;
        }
        return !DmChatNetwork.PROACTIVE_OFF.equals(DmChatNetwork.getProactiveMode(playerUuid));
    }

    public static boolean isEligibleForProactive(@Nullable ServerPlayer player) {
        if (player == null || player.hasDisconnected() || player.isDeadOrDying()) {
            return false;
        }
        return isUuidEligibleForProactive(player.getUUID());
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
        SkyExecutor.clearAll();
        SvcVoiceBridge.shutdown();
        PLAYER_ACTIVITY.clear();
    }

    /** Собирает компактные живые состояния всех онлайн-игроков для триггеров и заказов SkyExecutor. */
    public static JsonObject captureOnlinePlayerStates(MinecraftServer server) {
        JsonObject states = new JsonObject();
        if (server == null) {
            return states;
        }
        long now = System.currentTimeMillis();
        for (ServerPlayer p : server.getPlayerList().getPlayers()) {
            String name = p.getGameProfile().getName();
            UUID id = p.getUUID();
            PlayerActivity act = PLAYER_ACTIVITY.get(id);
            boolean isAfk = act != null && (now - act.lastMovedMs()) >= AFK_THRESHOLD_MS;
            boolean exitedAfk = act != null && act.lastAfkExitMs() > 0L && (now - act.lastAfkExitMs()) <= 120_000L;
            boolean skyVis = p.level().canSeeSky(p.blockPosition());
            JsonArray machs = ObserverGuideContext.captureNearbyMachineNames(p, 10, 8);

            JsonObject row = new JsonObject();
            row.addProperty("online", true);
            row.addProperty("dead", p.isDeadOrDying());
            row.addProperty("hp", Math.round(p.getHealth() * 10f) / 10f);
            row.addProperty("dimension", p.level().dimension().location().toString());
            p.level().getBiome(p.blockPosition()).unwrapKey().ifPresent(
                    key -> row.addProperty("biome", key.location().toString()));
            row.addProperty("proactive_mode", DmChatNetwork.getProactiveMode(id));
            row.addProperty("in_call", VoiceCallManager.isPlayerInActiveCall(id));
            row.addProperty("afk", isAfk);
            row.addProperty("recently_exited_afk", exitedAfk);
            row.addProperty("in_cave", !skyVis && p.blockPosition().getY() < 56 && machs.size() == 0);
            row.add("nearby_machines", machs);
            states.add(name, row);
        }
        return states;
    }

    /**
     * Лёгкий Signal-first пульс раз в 1 минуту (0 LLM-вызовов вхолостую):
     * собирает серверные + персональные якоря (low_vitals, single_mishap, player_afk, insomnia, memory_followup,
     * mishap_spree, auto_peek) и цепляет лёгкую телеметрию сцены выбранной цели.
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
        SkyExecutor.pruneExpiredWitnesses(server);
        JsonArray anchors = new JsonArray();
        ServerPlayer pulseTarget = null;
        int bestTargetPrio = 99;
        long silenceMs = now - lastChatActivityMs;

        for (ServerPlayer p : players) {
            UUID id = p.getUUID();
            BlockPos pos = p.blockPosition();
            PlayerActivity prev = PLAYER_ACTIVITY.get(id);
            boolean moved = prev == null || !prev.pos().equals(pos);
            long lastMoved = moved ? now : prev.lastMovedMs();
            boolean vitalsDanger = !p.isDeadOrDying() && !p.isCreative() && !p.isSpectator() &&
                    (p.getHealth() <= 7.0f || p.getFoodData().getFoodLevel() <= 4);
            long lowVitalsSince = vitalsDanger ? (prev != null && prev.lowVitalsSinceMs() > 0L ?
                    prev.lowVitalsSinceMs() : now) : 0L;
            boolean nowAfk = (now - lastMoved) >= AFK_THRESHOLD_MS;
            long lastAfkExit = (prev != null && moved && prev.wasAfk()) ? now :
                    (prev != null ? prev.lastAfkExitMs() : 0L);
            PLAYER_ACTIVITY.put(id, new PlayerActivity(pos, lastMoved, lowVitalsSince, nowAfk, lastAfkExit));

            if (!isEligibleForProactive(p)) {
                continue;
            }
            String pname = p.getGameProfile().getName();
            String mode = DmChatNetwork.getProactiveMode(id);
            String distressedMach = ObserverGuideContext.findDistressedNearbyMachine(p, 8);

            if (lowVitalsSince > 0L && (now - lowVitalsSince) >= LOW_VITALS_HOLD_MS) {
                JsonObject lv = new JsonObject();
                lv.addProperty("kind", "low_vitals");
                lv.addProperty("player", pname);
                lv.addProperty("proactive_mode", mode);
                lv.addProperty("hp", Math.round(p.getHealth() * 10.0) / 10.0);
                lv.addProperty("max_hp", Math.round(p.getMaxHealth() * 10.0) / 10.0);
                lv.addProperty("food", p.getFoodData().getFoodLevel());
                if (p.isOnFire()) {
                    lv.addProperty("on_fire", true);
                }
                if (p.isUnderWater()) {
                    lv.addProperty("underwater", true);
                }
                if (distressedMach != null) {
                    lv.addProperty("distressed_machine", distressedMach);
                }
                anchors.add(lv);
                if (bestTargetPrio > 1) {
                    bestTargetPrio = 1;
                    pulseTarget = p;
                }
            }

            MishapRecord singleRec = findRecentMishapForPlayer(now, pname);
            if (singleRec != null || distressedMach != null) {
                JsonObject sm = new JsonObject();
                sm.addProperty("kind", "single_mishap");
                sm.addProperty("player", pname);
                sm.addProperty("proactive_mode", mode);
                sm.addProperty("detail", singleRec != null ? singleRec.detail() : "станок в простое/тильте: " +
                        distressedMach);
                if (distressedMach != null) {
                    sm.addProperty("distressed_machine", distressedMach);
                }
                anchors.add(sm);
                if (bestTargetPrio > 2) {
                    bestTargetPrio = 2;
                    pulseTarget = p;
                }
            }

            if ((now - lastMoved) >= AFK_THRESHOLD_MS) {
                JsonObject afk = new JsonObject();
                afk.addProperty("kind", "player_afk");
                afk.addProperty("player", pname);
                afk.addProperty("proactive_mode", mode);
                afk.addProperty("minutes", (now - lastMoved) / 60_000L);
                if (distressedMach != null) {
                    afk.addProperty("distressed_machine", distressedMach);
                }
                anchors.add(afk);
                if (bestTargetPrio > 3) {
                    bestTargetPrio = 3;
                    pulseTarget = p;
                }
            }

            int ticksNoRest = p.getStats().getValue(Stats.CUSTOM.get(Stats.TIME_SINCE_REST));
            long dayTime = Math.floorMod(p.level().getDayTime(), 24_000L);
            boolean isNight = dayTime >= 13_000L && dayTime < 23_000L;
            if (ticksNoRest >= 72_000 || (isNight && ticksNoRest >= 48_000)) {
                JsonObject ins = new JsonObject();
                ins.addProperty("kind", "insomnia");
                ins.addProperty("player", pname);
                ins.addProperty("proactive_mode", mode);
                ins.addProperty("days", Math.max(1L, ticksNoRest / 24_000L));
                ins.addProperty("time_of_day", isNight ? "night" : "day");
                if (distressedMach != null) {
                    ins.addProperty("distressed_machine", distressedMach);
                }
                anchors.add(ins);
                if (bestTargetPrio > 4) {
                    bestTargetPrio = 4;
                    pulseTarget = p;
                }
            }

            if (silenceMs >= FOLLOWUP_SILENCE_MS) {
                JsonObject mf = new JsonObject();
                mf.addProperty("kind", "memory_followup");
                mf.addProperty("player", pname);
                mf.addProperty("proactive_mode", mode);
                if (distressedMach != null) {
                    mf.addProperty("distressed_machine", distressedMach);
                }
                anchors.add(mf);
                if (bestTargetPrio > 5) {
                    bestTargetPrio = 5;
                    pulseTarget = p;
                }
            }
        }

        int mishaps = pruneAndCountMishaps(now);
        if (mishaps >= 2) {
            JsonObject spree = new JsonObject();
            spree.addProperty("kind", "mishap_spree");
            spree.addProperty("count", mishaps);
            anchors.add(spree);
        }

        if (silenceMs >= SILENCE_THRESHOLD_MS) {
            JsonObject silent = new JsonObject();
            silent.addProperty("kind", "chat_silence");
            silent.addProperty("minutes", silenceMs / 60_000L);
            if (pulseTarget != null) {
                silent.addProperty("player", pulseTarget.getGameProfile().getName());
                silent.addProperty("proactive_mode", DmChatNetwork.getProactiveMode(pulseTarget.getUUID()));
            }
            anchors.add(silent);
        }

        if (anchors.isEmpty() && !ObserverHttpClient.hasPendingWorldOrders()) {
            return;
        }

        // При долгой тишине и отсутствии срочной боли пробуем тихий auto-peek вне открытых GUI (всегда включён)
        if (!anchors.isEmpty() && silenceMs >= SILENCE_THRESHOLD_MS && bestTargetPrio >= 3) {
            ServerPlayer peekTarget = null;
            String peekReason = "тишина " + (silenceMs / 60_000L) + " мин";
            for (ServerPlayer p : players) {
                if (!ServerVisionAssembler.canAutoPeekPlayer(p)) {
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
        payload.add("online_player_states", captureOnlinePlayerStates(server));
        if (pulseTarget != null) {
            payload.addProperty("player", pulseTarget.getGameProfile().getName());
            payload.addProperty("proactive_mode", DmChatNetwork.getProactiveMode(pulseTarget.getUUID()));
            payload.add("guide_snapshot", ObserverGuideContext.captureSceneTelemetry(pulseTarget));
        } else if (!players.isEmpty()) {
            ServerPlayer first = players.get(0);
            payload.addProperty("player", first.getGameProfile().getName());
        }
        ObserverHttpClient.sendProactivePulseEvent(server, pulseTarget, payload, false);
    }

    /** Мгновенный ручной проактивный пульс для /boga proactive test [player]. */
    public static boolean triggerProactiveTest(@Nullable ServerPlayer target, boolean force) {
        if (target == null || target.getServer() == null || !ObserverConfig.ENABLED.get()) {
            return false;
        }
        MinecraftServer server = target.getServer();
        String pname = target.getGameProfile().getName();
        String distressed = ObserverGuideContext.findDistressedNearbyMachine(target, 8);
        JsonObject anchor = new JsonObject();
        if (target.getHealth() <= 7.0f || target.getFoodData().getFoodLevel() <= 4) {
            anchor.addProperty("kind", "low_vitals");
            anchor.addProperty("hp", Math.round(target.getHealth() * 10.0) / 10.0);
            anchor.addProperty("max_hp", Math.round(target.getMaxHealth() * 10.0) / 10.0);
            anchor.addProperty("food", target.getFoodData().getFoodLevel());
        } else if (distressed != null) {
            anchor.addProperty("kind", "single_mishap");
            anchor.addProperty("detail", "рядом станок: " + distressed);
            anchor.addProperty("distressed_machine", distressed);
        } else {
            anchor.addProperty("kind", "memory_followup");
        }
        anchor.addProperty("player", pname);
        anchor.addProperty("proactive_mode", DmChatNetwork.getProactiveMode(target.getUUID()));

        JsonArray anchors = new JsonArray();
        anchors.add(anchor);
        JsonObject fallback = new JsonObject();
        fallback.addProperty("kind", "chat_silence");
        fallback.addProperty("player", pname);
        fallback.addProperty("minutes", 15);
        fallback.addProperty("proactive_mode", DmChatNetwork.getProactiveMode(target.getUUID()));
        anchors.add(fallback);

        JsonObject payload = new JsonObject();
        payload.add("anchors", anchors);
        payload.addProperty("player", pname);
        payload.addProperty("proactive_mode", DmChatNetwork.getProactiveMode(target.getUUID()));
        if (force) {
            payload.addProperty("force_proactive", true);
        }
        payload.add("guide_snapshot", ObserverGuideContext.captureSceneTelemetry(target));
        ObserverHttpClient.sendProactivePulseEvent(server, target, payload, force);
        return true;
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
        DmChatNetwork.clearPlayerState(uuid);
        PLAYER_ACTIVITY.remove(uuid);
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
                JsonObject snap = isGuide ? ObserverGuideContext.captureSnapshot(player, clean, clientGui) :
                        ObserverGuideContext.captureSceneTelemetry(player);
                if (!isGuide) {
                    ServerVisionAssembler.mergeClientGui(snap, clientGui);
                }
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
        PlayerActivity prevChat = PLAYER_ACTIVITY.get(player.getUUID());
        long chatAfkExit = (prevChat != null && prevChat.wasAfk()) ? lastChatActivityMs :
                (prevChat != null ? prevChat.lastAfkExitMs() : 0L);
        PLAYER_ACTIVITY.put(player.getUUID(), new PlayerActivity(player.blockPosition(), lastChatActivityMs, 0L, false,
                chatAfkExit));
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
                        JsonObject snap = isGuide ? ObserverGuideContext.captureSnapshot(player, raw, clientGui) :
                                ObserverGuideContext.captureSceneTelemetry(player);
                        if (!isGuide) {
                            ServerVisionAssembler.mergeClientGui(snap, clientGui);
                        }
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
        recordServerMishap(player, "смерть (" + cause + ")");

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
        if (player.getServer() != null) {
            payload.add("online_player_states", captureOnlinePlayerStates(player.getServer()));
        }

        SkufAddon.LOGGER.info(
                "[Observer] dimension: {} {} -> {}",
                player.getGameProfile().getName(),
                from.location(),
                to.location());

        boolean immediate = ObserverHttpClient.hasPendingWorldOrders();
        ObserverHttpClient.sendEventAndAnnounce(
                player.getServer(),
                player,
                "dimension",
                payload,
                true,
                immediate);
    }
}
