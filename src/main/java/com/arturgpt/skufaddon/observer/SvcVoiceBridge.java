package com.arturgpt.skufaddon.observer;

import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerPlayer;
import net.minecraftforge.fml.ModList;

import java.util.Collections;
import java.util.Set;
import java.util.UUID;

import javax.annotation.Nullable;

/**
 * Soft-optional facade for Simple Voice Chat (ZERO {@code de.maxhenkel.voicechat.*} imports).
 * Falls back cleanly to our OpenAL channel whenever the {@code voicechat} mod is absent.
 */
public final class SvcVoiceBridge {

    public interface StreamHandle {

        void pushPcm(byte[] pcmBytes, int sampleRate);

        void finish();

        void abort();

        default void flushForBargeIn() {}

        default void markTurnBoundary(String label) {}

        Set<UUID> deliveredPlayers();
    }

    private static final String SVC_MOD_ID = "voicechat";

    private SvcVoiceBridge() {}

    public static boolean isSvcLoaded() {
        return ModList.get().isLoaded(SVC_MOD_ID);
    }

    public static boolean isSvcActive() {
        if (!isSvcLoaded()) {
            return false;
        }
        return com.arturgpt.skufaddon.observer.svc.SvcVoiceBridgeImpl.isActive();
    }

    /** Plays PCM audio through SVC StaticAudioChannel to all SVC-connected players; returns delivered UUIDs. */
    public static Set<UUID> playToAll(MinecraftServer server, byte[] pcmBytes, int sampleRate) {
        if (!isSvcLoaded()) {
            return Collections.emptySet();
        }
        return com.arturgpt.skufaddon.observer.svc.SvcVoiceBridgeImpl.playToAll(server, pcmBytes, sampleRate);
    }

    /** Plays PCM audio through SVC StaticAudioChannel to one player; returns true if delivered via SVC. */
    public static boolean playToPlayer(ServerPlayer player, byte[] pcmBytes, int sampleRate) {
        if (!isSvcLoaded()) {
            return false;
        }
        return com.arturgpt.skufaddon.observer.svc.SvcVoiceBridgeImpl.playToPlayer(player, pcmBytes, sampleRate);
    }

    @Nullable
    public static StreamHandle openBroadcastStream(MinecraftServer server) {
        if (!isSvcLoaded() || server == null) {
            return null;
        }
        return com.arturgpt.skufaddon.observer.svc.SvcVoiceBridgeImpl.openBroadcastStream(server);
    }

    @Nullable
    public static StreamHandle openPrivateStream(ServerPlayer target) {
        if (!isSvcLoaded() || target == null) {
            return null;
        }
        return com.arturgpt.skufaddon.observer.svc.SvcVoiceBridgeImpl.openPrivateStream(target);
    }

    /** Opens a long-lived call stream (no idle auto-close and no echo mute so native barge-in works). */
    @Nullable
    public static StreamHandle openCallStream(MinecraftServer server, @Nullable ServerPlayer privateTarget) {
        if (!isSvcLoaded() || server == null) {
            return null;
        }
        return com.arturgpt.skufaddon.observer.svc.SvcVoiceBridgeImpl.openCallStream(server, privateTarget);
    }

    public static void onPlayerLogout(UUID playerUuid) {
        if (!isSvcLoaded() || playerUuid == null) {
            return;
        }
        com.arturgpt.skufaddon.observer.svc.SvcVoiceBridgeImpl.onPlayerLogout(playerUuid);
    }

    public static void shutdown() {
        if (!isSvcLoaded()) {
            return;
        }
        com.arturgpt.skufaddon.observer.svc.SvcVoiceBridgeImpl.shutdown();
    }
}
