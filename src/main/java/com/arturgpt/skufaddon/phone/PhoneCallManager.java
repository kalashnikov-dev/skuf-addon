package com.arturgpt.skufaddon.phone;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.common.data.SkufItems;
import com.arturgpt.skufaddon.common.data.SkufSounds;
import com.arturgpt.skufaddon.observer.ObserverConfig;
import com.arturgpt.skufaddon.observer.SvcVoiceBridge;
import com.arturgpt.skufaddon.observer.VoiceCallManager;
import com.arturgpt.skufaddon.observer.VoicePcmCodec;

import net.minecraft.ChatFormatting;
import net.minecraft.network.chat.Component;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.sounds.SoundEvent;
import net.minecraft.sounds.SoundSource;
import net.minecraft.world.item.ItemStack;
import net.minecraftforge.common.MinecraftForge;
import net.minecraftforge.event.TickEvent;
import net.minecraftforge.event.entity.living.LivingDeathEvent;
import net.minecraftforge.event.entity.player.PlayerEvent;
import net.minecraftforge.event.server.ServerStoppingEvent;

import java.io.ByteArrayOutputStream;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

import javax.annotation.Nullable;

/**
 * Server-authoritative manager for iPhone 13 P2P voice calls, single-line invariant with Bog A,
 * voice-report recording, pocket continuity, and synced visual states.
 */
public final class PhoneCallManager {

    public static final byte STATE_IDLE = 0;
    public static final byte STATE_RINGING = 1;
    public static final byte STATE_IN_CALL = 2;
    public static final byte STATE_RECORDING = 3;

    static final long RING_TIMEOUT_MS = 30_000L;
    private static final long RINGTONE_INTERVAL_MS = 2_200L;
    private static final long DIALTONE_INTERVAL_MS = 3_000L;
    private static final int MAX_REPORT_PCM16K_BYTES = 16_000 * 2 * 15;

    static final class CallSession {

        final UUID callerId;
        final String callerName;
        final UUID calleeId;
        final String calleeName;
        final long createdAtMs;
        volatile boolean active;
        volatile boolean callerSpeakerphone;
        volatile boolean calleeSpeakerphone;
        volatile long answeredAtMs;
        volatile long lastRingMs;
        volatile long lastDialMs;
        final PhoneAudioFilter callerToCalleeFilter = new PhoneAudioFilter();
        final PhoneAudioFilter calleeToCallerFilter = new PhoneAudioFilter();
        @Nullable
        volatile SvcVoiceBridge.PhoneAudioChannel callerOut;
        @Nullable
        volatile SvcVoiceBridge.PhoneAudioChannel calleeOut;

        CallSession(UUID callerId, String callerName, UUID calleeId, String calleeName, long nowMs) {
            this.callerId = callerId;
            this.callerName = callerName;
            this.calleeId = calleeId;
            this.calleeName = calleeName;
            this.createdAtMs = nowMs;
        }

        UUID peerOf(UUID playerId) {
            return callerId.equals(playerId) ? calleeId : callerId;
        }

        String peerNameOf(UUID playerId) {
            return callerId.equals(playerId) ? calleeName : callerName;
        }

        boolean isCaller(UUID playerId) {
            return callerId.equals(playerId);
        }

        boolean isSpeakerphone(UUID playerId) {
            return callerId.equals(playerId) ? callerSpeakerphone : calleeSpeakerphone;
        }

        void toggleSpeakerphone(UUID playerId) {
            if (callerId.equals(playerId)) {
                callerSpeakerphone = !callerSpeakerphone;
            } else {
                calleeSpeakerphone = !calleeSpeakerphone;
            }
        }

        void closeChannels() {
            if (callerOut != null) {
                callerOut.close();
                callerOut = null;
            }
            if (calleeOut != null) {
                calleeOut.close();
                calleeOut = null;
            }
        }
    }

    private static final class RecordingSession {

        final UUID playerId;
        final long startedAtMs;
        final ByteArrayOutputStream pcm16k = new ByteArrayOutputStream(32_000);

        RecordingSession(UUID playerId, long startedAtMs) {
            this.playerId = playerId;
            this.startedAtMs = startedAtMs;
        }
    }

    private static final Object LOCK = new Object();
    private static final Map<UUID, CallSession> CALL_BY_PLAYER = new ConcurrentHashMap<>();
    private static final Map<UUID, RecordingSession> RECORDINGS = new ConcurrentHashMap<>();
    private static final Map<UUID, Byte> LAST_VISUAL_STATE = new ConcurrentHashMap<>();
    private static boolean initialized = false;
    private static int tickCounter = 0;

    private PhoneCallManager() {}

    public static synchronized void init() {
        if (initialized) {
            return;
        }
        initialized = true;
        SvcVoiceBridge.setMicInterceptor(PhoneCallManager::onMicFrame);
        MinecraftForge.EVENT_BUS.addListener(PhoneCallManager::onServerTick);
        MinecraftForge.EVENT_BUS.addListener(PhoneCallManager::onPlayerLogout);
        MinecraftForge.EVENT_BUS.addListener(PhoneCallManager::onPlayerDeath);
        MinecraftForge.EVENT_BUS.addListener(PhoneCallManager::onServerStopping);
        SkufAddon.LOGGER.info("[Phone] PhoneCallManager initialized");
    }

    public static boolean hasPhoneInInventory(ServerPlayer player) {
        if (player == null) {
            return false;
        }
        var phoneItem = SkufItems.IPHONE_13.get();
        if (player.getOffhandItem().is(phoneItem)) {
            return true;
        }
        var inv = player.getInventory();
        for (int i = 0; i < inv.getContainerSize(); i++) {
            ItemStack stack = inv.getItem(i);
            if (!stack.isEmpty() && stack.is(phoneItem)) {
                return true;
            }
        }
        return false;
    }

    public static byte getVisualState(UUID playerId) {
        if (playerId == null) {
            return STATE_IDLE;
        }
        if (RECORDINGS.containsKey(playerId)) {
            return STATE_RECORDING;
        }
        CallSession call = CALL_BY_PLAYER.get(playerId);
        if (call != null) {
            return call.active ? STATE_IN_CALL : STATE_RINGING;
        }
        if (VoiceCallManager.isPlayerInActiveCall(playerId)) {
            return STATE_IN_CALL;
        }
        return STATE_IDLE;
    }

    public static boolean isInP2pCall(UUID playerId) {
        return playerId != null && CALL_BY_PLAYER.containsKey(playerId);
    }

    public static String getDebugStateSummary(UUID playerId) {
        if (playerId == null) {
            return "null";
        }
        byte st = getVisualState(playerId);
        CallSession call = CALL_BY_PLAYER.get(playerId);
        boolean rec = RECORDINGS.containsKey(playerId);
        boolean inP2p = call != null;
        boolean spk = call != null && call.isSpeakerphone(playerId);
        boolean active = call != null && call.active;
        return "state=" + st + ",inP2p=" + inP2p + ",active=" + active + ",speaker=" + spk + ",rec=" + rec;
    }

    public static List<PhoneNetwork.ContactEntry> buildContacts(ServerPlayer requester) {
        MinecraftServer server = requester.getServer();
        if (server == null) {
            return List.of();
        }
        List<PhoneNetwork.ContactEntry> out = new ArrayList<>();
        for (ServerPlayer player : server.getPlayerList().getPlayers()) {
            UUID id = player.getUUID();
            if (id.equals(requester.getUUID())) {
                continue;
            }
            boolean hasPhone = hasPhoneInInventory(player);
            boolean hasSvc = SvcVoiceBridge.isPlayerConnected(id);
            boolean busy = isInP2pCall(id) || VoiceCallManager.isPlayerInActiveCall(id);
            out.add(new PhoneNetwork.ContactEntry(id, player.getGameProfile().getName(), hasPhone, hasSvc, busy));
        }
        return out;
    }

    public static boolean startP2pCall(ServerPlayer caller, UUID targetId) {
        MinecraftServer server = caller.getServer();
        if (server == null || targetId == null || caller.getUUID().equals(targetId)) {
            return false;
        }
        return startP2pCall(server, caller, server.getPlayerList().getPlayer(targetId), System.currentTimeMillis());
    }

    static boolean startP2pCall(MinecraftServer server, ServerPlayer caller, @Nullable ServerPlayer callee,
                                long nowMs) {
        if (caller == null || callee == null || caller.getUUID().equals(callee.getUUID())) {
            if (caller != null) {
                notifyPlayer(caller, Component.translatable("skufaddon.phone.msg.offline")
                        .withStyle(ChatFormatting.YELLOW));
            }
            return false;
        }
        if (!hasPhoneInInventory(caller)) {
            notifyPlayer(caller, Component.translatable("skufaddon.phone.msg.need_phone")
                    .withStyle(ChatFormatting.YELLOW));
            return false;
        }
        if (!hasPhoneInInventory(callee)) {
            notifyPlayer(caller, Component.translatable("skufaddon.phone.msg.no_phone_target",
                    callee.getGameProfile().getName()).withStyle(ChatFormatting.YELLOW));
            return false;
        }

        // Single-line invariant: hang up caller's active Bog A call before starting P2P
        if (VoiceCallManager.isPlayerInActiveCall(caller.getUUID())) {
            VoiceCallManager.hangup(caller, "Переключение на P2P-звонок");
        }
        stopReportRecording(server, caller, false);

        CallSession session;
        synchronized (LOCK) {
            if (CALL_BY_PLAYER.containsKey(caller.getUUID())) {
                hangupInternal(server, caller.getUUID(), "new_call", true);
            }
            if (CALL_BY_PLAYER.containsKey(callee.getUUID())) {
                notifyPlayer(caller, Component.translatable("skufaddon.phone.msg.busy",
                        callee.getGameProfile().getName()).withStyle(ChatFormatting.YELLOW));
                return false;
            }
            session = new CallSession(
                    caller.getUUID(),
                    caller.getGameProfile().getName(),
                    callee.getUUID(),
                    callee.getGameProfile().getName(),
                    nowMs);
            CALL_BY_PLAYER.put(session.callerId, session);
            CALL_BY_PLAYER.put(session.calleeId, session);
        }

        playPhoneSound(caller, SkufSounds.PHONE_DIALTONE.get(), 0.7f);
        playPhoneSound(callee, SkufSounds.PHONE_RINGTONE.get(), 0.9f);
        session.lastDialMs = nowMs;
        session.lastRingMs = nowMs;
        syncCallParties(server, session);
        PhoneNetwork.sendIncomingBanner(callee, session.callerName, true);
        return true;
    }

    public static boolean answerCall(ServerPlayer callee) {
        MinecraftServer server = callee.getServer();
        if (server == null) {
            return false;
        }
        return answerCall(server, callee, System.currentTimeMillis());
    }

    static boolean answerCall(MinecraftServer server, ServerPlayer callee, long nowMs) {
        CallSession session;
        ServerPlayer caller;
        synchronized (LOCK) {
            session = CALL_BY_PLAYER.get(callee.getUUID());
            if (session == null || session.active || session.isCaller(callee.getUUID())) {
                return false;
            }
            if (VoiceCallManager.isPlayerInActiveCall(callee.getUUID())) {
                VoiceCallManager.hangup(callee, "Принят входящий звонок");
            }
            session.active = true;
            session.answeredAtMs = nowMs;
            caller = server.getPlayerList().getPlayer(session.callerId);
            if (caller != null) {
                session.callerOut = SvcVoiceBridge.openPhoneChannel(caller);
            }
            session.calleeOut = SvcVoiceBridge.openPhoneChannel(callee);
        }
        stopReportRecording(server, callee, false);
        PhoneNetwork.sendIncomingBanner(callee, "", false);
        syncCallParties(server, session);
        return true;
    }

    public static boolean hangup(ServerPlayer player, String reason) {
        MinecraftServer server = player.getServer();
        if (server == null) {
            return false;
        }
        boolean bogaHungUp = false;
        if (VoiceCallManager.isPlayerInActiveCall(player.getUUID())) {
            bogaHungUp = VoiceCallManager.hangup(player, reason);
        }
        boolean p2pHungUp = hangupInternal(server, player.getUUID(), reason, true);
        return p2pHungUp || bogaHungUp;
    }

    static boolean hangupInternal(MinecraftServer server, UUID playerId, String reason, boolean playSound) {
        CallSession removed;
        synchronized (LOCK) {
            removed = CALL_BY_PLAYER.get(playerId);
            if (removed == null) {
                return false;
            }
            CALL_BY_PLAYER.remove(removed.callerId);
            CALL_BY_PLAYER.remove(removed.calleeId);
            removed.closeChannels();
        }
        ServerPlayer caller = server.getPlayerList().getPlayer(removed.callerId);
        ServerPlayer callee = server.getPlayerList().getPlayer(removed.calleeId);
        if (caller != null) {
            if (playSound) playPhoneSound(caller, SkufSounds.PHONE_HANGUP.get(), 0.7f);
            PhoneNetwork.sendIncomingBanner(caller, "", false);
            syncPlayerState(server, caller);
        }
        if (callee != null) {
            if (playSound) playPhoneSound(callee, SkufSounds.PHONE_HANGUP.get(), 0.7f);
            PhoneNetwork.sendIncomingBanner(callee, "", false);
            syncPlayerState(server, callee);
        }
        if ("timeout".equals(reason)) {
            if (caller != null) {
                notifyPlayer(caller, Component.translatable("skufaddon.phone.msg.no_answer", removed.calleeName)
                        .withStyle(ChatFormatting.GRAY));
            }
            if (callee != null) {
                notifyPlayer(callee, Component.translatable("skufaddon.phone.msg.missed", removed.callerName)
                        .withStyle(ChatFormatting.GRAY));
            }
        }
        return true;
    }

    public static void toggleSpeakerphone(ServerPlayer player) {
        MinecraftServer server = player.getServer();
        if (server == null) {
            return;
        }
        CallSession session = CALL_BY_PLAYER.get(player.getUUID());
        if (session == null) {
            return;
        }
        session.toggleSpeakerphone(player.getUUID());
        syncPlayerState(server, player);
    }

    public static boolean startBogACall(ServerPlayer caller, boolean broadcastAll) {
        MinecraftServer server = caller.getServer();
        if (server == null) {
            return false;
        }
        hangupInternal(server, caller.getUUID(), "switch_boga", false);
        stopReportRecording(server, caller, false);
        boolean ok = VoiceCallManager.startCall(caller, broadcastAll);
        if (ok) {
            syncPlayerState(server, caller);
        }
        return ok;
    }

    public static void setReportRecording(ServerPlayer player, boolean recording) {
        MinecraftServer server = player.getServer();
        if (server == null) {
            return;
        }
        if (recording) {
            if (!hasPhoneInInventory(player)) {
                return;
            }
            hangupInternal(server, player.getUUID(), "record_report", false);
            RECORDINGS.put(player.getUUID(), new RecordingSession(player.getUUID(), System.currentTimeMillis()));
            playPhoneSound(player, SkufSounds.PHONE_REC_START.get(), 0.7f);
            syncPlayerState(server, player);
        } else {
            stopReportRecording(server, player, true);
        }
    }

    private static void stopReportRecording(MinecraftServer server, ServerPlayer player, boolean submit) {
        RecordingSession rec = RECORDINGS.remove(player.getUUID());
        if (rec == null) {
            return;
        }
        syncPlayerState(server, player);
        if (submit) {
            byte[] pcm = rec.pcm16k.toByteArray();
            if (pcm.length >= 3_200) {
                PhoneReportHttpClient.submitAsync(server, player, pcm);
            } else {
                PhoneNetwork.sendReportPreview(player, null, "", 0, "", true);
            }
        }
    }

    public static boolean onMicFrame(ServerPlayer speaker, @Nullable short[] pcm48k, boolean endOfTransmission) {
        UUID speakerId = speaker.getUUID();
        RecordingSession rec = RECORDINGS.get(speakerId);
        if (rec != null) {
            if (!endOfTransmission && pcm48k != null && pcm48k.length > 0) {
                short[] pcm16k = VoicePcmCodec.downsample48kTo16k(pcm48k);
                synchronized (rec.pcm16k) {
                    if (rec.pcm16k.size() < MAX_REPORT_PCM16K_BYTES) {
                        for (short s : pcm16k) {
                            rec.pcm16k.write(s & 0xFF);
                            rec.pcm16k.write((s >>> 8) & 0xFF);
                        }
                    }
                }
            }
            return true;
        }

        CallSession call = CALL_BY_PLAYER.get(speakerId);
        if (call != null && call.active) {
            if (endOfTransmission || pcm48k == null || pcm48k.length == 0) {
                return true;
            }
            MinecraftServer server = speaker.getServer();
            if (server == null) {
                return true;
            }
            UUID peerId = call.peerOf(speakerId);
            ServerPlayer peer = server.getPlayerList().getPlayer(peerId);
            if (peer == null || peer.hasDisconnected()) {
                return true;
            }
            boolean fromCaller = call.isCaller(speakerId);
            PhoneAudioFilter filter = fromCaller ? call.callerToCalleeFilter : call.calleeToCallerFilter;
            short[] filtered = filter.process(pcm48k);
            SvcVoiceBridge.PhoneAudioChannel out = fromCaller ? call.calleeOut : call.callerOut;
            if (out != null) {
                out.sendPcm48k(filtered, call.isSpeakerphone(peerId), peer);
            }
            return true;
        }
        return false;
    }

    private static void onServerTick(TickEvent.ServerTickEvent event) {
        if (event.phase != TickEvent.Phase.END) {
            return;
        }
        MinecraftServer server = event.getServer();
        tickCounter++;
        if (tickCounter % 10 != 0) {
            return;
        }
        tickAll(server, System.currentTimeMillis());
    }

    static void tickAll(MinecraftServer server, long nowMs) {
        // 1. Check active/ringing P2P calls
        List<CallSession> seen = new ArrayList<>();
        for (CallSession session : CALL_BY_PLAYER.values()) {
            if (!seen.contains(session)) {
                seen.add(session);
            }
        }
        for (CallSession session : seen) {
            ServerPlayer caller = server.getPlayerList().getPlayer(session.callerId);
            ServerPlayer callee = server.getPlayerList().getPlayer(session.calleeId);
            if (caller == null || callee == null || !hasPhoneInInventory(caller) || !hasPhoneInInventory(callee)) {
                hangupInternal(server, session.callerId, "dropped_phone", true);
                continue;
            }
            if (!session.active) {
                if (nowMs - session.createdAtMs >= RING_TIMEOUT_MS) {
                    hangupInternal(server, session.callerId, "timeout", true);
                    continue;
                }
                if (nowMs - session.lastRingMs >= RINGTONE_INTERVAL_MS) {
                    session.lastRingMs = nowMs;
                    playPhoneSound(callee, SkufSounds.PHONE_RINGTONE.get(), 0.9f);
                }
                if (nowMs - session.lastDialMs >= DIALTONE_INTERVAL_MS) {
                    session.lastDialMs = nowMs;
                    playPhoneSound(caller, SkufSounds.PHONE_DIALTONE.get(), 0.6f);
                }
            }
        }

        // 2. Enforce optional requirePhoneForCall during Bog A calls + auto-stop long recordings + sync visual changes
        for (ServerPlayer player : server.getPlayerList().getPlayers()) {
            UUID id = player.getUUID();
            RecordingSession rec = RECORDINGS.get(id);
            if (rec != null && nowMs - rec.startedAtMs >= 15_500L) {
                stopReportRecording(server, player, true);
            }
            if (ObserverConfig.REQUIRE_PHONE_FOR_CALL.get() && VoiceCallManager.isPlayerInActiveCall(id) &&
                    !hasPhoneInInventory(player)) {
                VoiceCallManager.hangup(player, "Нет Айфона 13 в инвентаре");
            }
            byte cur = getVisualState(id);
            Byte prev = LAST_VISUAL_STATE.get(id);
            if (prev == null || prev != cur) {
                LAST_VISUAL_STATE.put(id, cur);
                syncPlayerState(server, player);
            }
        }
    }

    private static void syncCallParties(MinecraftServer server, CallSession session) {
        ServerPlayer caller = server.getPlayerList().getPlayer(session.callerId);
        ServerPlayer callee = server.getPlayerList().getPlayer(session.calleeId);
        if (caller != null) {
            LAST_VISUAL_STATE.put(session.callerId, getVisualState(session.callerId));
            syncPlayerState(server, caller);
        }
        if (callee != null) {
            LAST_VISUAL_STATE.put(session.calleeId, getVisualState(session.calleeId));
            syncPlayerState(server, callee);
        }
    }

    private static void syncPlayerState(MinecraftServer server, ServerPlayer player) {
        UUID id = player.getUUID();
        byte state = getVisualState(id);
        CallSession call = CALL_BY_PLAYER.get(id);
        boolean bogaCall = VoiceCallManager.isPlayerInActiveCall(id);
        String peerName = "";
        boolean incoming = false;
        boolean outgoing = false;
        boolean speaker = false;
        long startedAt = 0L;
        if (call != null) {
            peerName = call.peerNameOf(id);
            incoming = !call.active && !call.isCaller(id);
            outgoing = !call.active && call.isCaller(id);
            speaker = call.isSpeakerphone(id);
            startedAt = call.answeredAtMs;
        } else if (bogaCall) {
            peerName = "Бог А";
            startedAt = System.currentTimeMillis();
        }
        PhoneNetwork.broadcastVisualState(server, id, state);
        PhoneNetwork.sendSelfCallState(player, state, peerName, bogaCall, incoming, outgoing, speaker, startedAt);
    }

    private static void notifyPlayer(ServerPlayer player, Component msg) {
        if (player != null && player.connection != null) {
            player.sendSystemMessage(msg);
        }
    }

    private static void playPhoneSound(ServerPlayer player, SoundEvent sound, float volume) {
        player.serverLevel().playSound(
                null,
                player.getX(),
                player.getY(),
                player.getZ(),
                sound,
                SoundSource.PLAYERS,
                volume,
                1.0f);
    }

    private static void onPlayerLogout(PlayerEvent.PlayerLoggedOutEvent event) {
        if (event.getEntity() instanceof ServerPlayer player && player.getServer() != null) {
            UUID id = player.getUUID();
            RECORDINGS.remove(id);
            LAST_VISUAL_STATE.remove(id);
            hangupInternal(player.getServer(), id, "logout", false);
        }
    }

    private static void onPlayerDeath(LivingDeathEvent event) {
        if (event.getEntity() instanceof ServerPlayer player && player.getServer() != null) {
            UUID id = player.getUUID();
            RECORDINGS.remove(id);
            hangupInternal(player.getServer(), id, "death", true);
        }
    }

    private static void onServerStopping(ServerStoppingEvent event) {
        resetForTest();
    }

    static void resetForTest() {
        synchronized (LOCK) {
            for (CallSession session : CALL_BY_PLAYER.values()) {
                session.closeChannels();
            }
            CALL_BY_PLAYER.clear();
            RECORDINGS.clear();
            LAST_VISUAL_STATE.clear();
        }
    }
}
