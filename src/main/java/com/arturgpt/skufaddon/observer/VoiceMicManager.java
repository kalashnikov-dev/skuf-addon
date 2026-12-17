package com.arturgpt.skufaddon.observer;

import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

import javax.annotation.Nullable;

/**
 * Per-player microphone capture mode (wake / always / off) and echo-suppression gate
 * preventing Bog A's speaker output from triggering self-replies.
 */
public final class VoiceMicManager {

    public static final long ECHO_GRACE_MS = 1_000L;

    public enum MicMode {

        WAKE("wake"),
        ALWAYS("always"),
        OFF("off");

        private final String code;

        MicMode(String code) {
            this.code = code;
        }

        public String code() {
            return code;
        }

        @Nullable
        public static MicMode fromCode(@Nullable String raw) {
            if (raw == null) {
                return null;
            }
            String norm = raw.trim().toLowerCase();
            for (MicMode m : values()) {
                if (m.code.equals(norm)) {
                    return m;
                }
            }
            return null;
        }
    }

    private static final Map<UUID, MicMode> PLAYER_MODES = new ConcurrentHashMap<>();
    private static final Map<UUID, Long> ECHO_MUTE_UNTIL = new ConcurrentHashMap<>();
    private static final Map<UUID, Boolean> ECHO_GATE_ENABLED = new ConcurrentHashMap<>();

    private VoiceMicManager() {}

    public static MicMode getMode(UUID playerUuid) {
        if (playerUuid == null) {
            return MicMode.WAKE;
        }
        return PLAYER_MODES.getOrDefault(playerUuid, MicMode.WAKE);
    }

    public static void setMode(UUID playerUuid, MicMode mode) {
        if (playerUuid == null || mode == null) {
            return;
        }
        PLAYER_MODES.put(playerUuid, mode);
    }

    public static boolean isEchoGateEnabled(@Nullable UUID playerUuid) {
        if (playerUuid == null) {
            return false;
        }
        return Boolean.TRUE.equals(ECHO_GATE_ENABLED.get(playerUuid));
    }

    public static void setEchoGateEnabled(@Nullable UUID playerUuid, boolean enabled) {
        if (playerUuid == null) {
            return;
        }
        ECHO_GATE_ENABLED.put(playerUuid, enabled);
        if (!enabled) {
            ECHO_MUTE_UNTIL.remove(playerUuid);
        }
    }

    public static void muteEchoFor(UUID playerUuid, long playbackDurationMs) {
        muteEchoFor(playerUuid, playbackDurationMs, System.currentTimeMillis());
    }

    static void muteEchoFor(UUID playerUuid, long playbackDurationMs, long nowMs) {
        if (playerUuid == null || playbackDurationMs <= 0L) {
            return;
        }
        long until = nowMs + playbackDurationMs + ECHO_GRACE_MS;
        ECHO_MUTE_UNTIL.merge(playerUuid, until, Math::max);
    }

    public static boolean isEchoMuted(UUID playerUuid, long nowMs) {
        if (playerUuid == null || !isEchoGateEnabled(playerUuid)) {
            return false;
        }
        Long until = ECHO_MUTE_UNTIL.get(playerUuid);
        if (until == null) {
            return false;
        }
        if (nowMs >= until) {
            ECHO_MUTE_UNTIL.remove(playerUuid, until);
            return false;
        }
        return true;
    }

    public static void clearPlayer(UUID playerUuid) {
        if (playerUuid == null) {
            return;
        }
        PLAYER_MODES.remove(playerUuid);
        ECHO_MUTE_UNTIL.remove(playerUuid);
        ECHO_GATE_ENABLED.remove(playerUuid);
    }

    static void resetForTest() {
        PLAYER_MODES.clear();
        ECHO_MUTE_UNTIL.clear();
        ECHO_GATE_ENABLED.clear();
    }
}
