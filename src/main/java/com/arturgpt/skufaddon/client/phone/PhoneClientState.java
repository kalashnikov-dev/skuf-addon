package com.arturgpt.skufaddon.client.phone;

import com.arturgpt.skufaddon.phone.PhoneCallManager;
import com.arturgpt.skufaddon.phone.PhoneNetwork;

import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

import javax.annotation.Nullable;

/**
 * Client-side synced state for iPhone 13 animations, contacts, active call metadata,
 * incoming call banner, and pending 3-second voice report countdown.
 */
public final class PhoneClientState {

    public record PendingReport(
                                @Nullable UUID targetId,
                                String targetName,
                                int reasonMask,
                                String customReason,
                                long expiresAtMs) {}

    private static final Map<UUID, Byte> VISUAL_STATES = new ConcurrentHashMap<>();
    private static volatile List<PhoneNetwork.ContactEntry> contacts = List.of();
    private static volatile byte selfState = PhoneCallManager.STATE_IDLE;
    private static volatile String peerName = "";
    private static volatile boolean bogaCall = false;
    private static volatile boolean incoming = false;
    private static volatile boolean outgoing = false;
    private static volatile boolean speakerphone = false;
    private static volatile long callStartedAtMs = 0L;
    private static volatile String incomingCallerBanner = "";
    private static volatile boolean incomingBannerActive = false;
    @Nullable
    private static volatile PendingReport pendingReport;
    private static volatile float animEarBlend = 0.0f;
    private static volatile float animRecBlend = 0.0f;
    private static volatile long lastAnimFrameNs = 0L;

    private PhoneClientState() {}

    public static void setVisualState(UUID playerId, byte state) {
        if (playerId != null) {
            VISUAL_STATES.put(playerId, state);
        }
    }

    public static byte getVisualState(@Nullable UUID playerId) {
        if (playerId == null) {
            return PhoneCallManager.STATE_IDLE;
        }
        return VISUAL_STATES.getOrDefault(playerId, PhoneCallManager.STATE_IDLE);
    }

    public static void updateContacts(List<PhoneNetwork.ContactEntry> list) {
        contacts = list != null ? List.copyOf(list) : List.of();
    }

    public static List<PhoneNetwork.ContactEntry> contacts() {
        return contacts;
    }

    public static void updateSelfCall(
                                      byte state,
                                      String peer,
                                      boolean isBoga,
                                      boolean isIncoming,
                                      boolean isOutgoing,
                                      boolean isSpeaker,
                                      long startedMs) {
        selfState = state;
        peerName = peer == null ? "" : peer;
        bogaCall = isBoga;
        incoming = isIncoming;
        outgoing = isOutgoing;
        speakerphone = isSpeaker;
        callStartedAtMs = startedMs;
    }

    public static byte selfState() {
        return selfState;
    }

    public static String peerName() {
        return peerName;
    }

    public static boolean isBogACall() {
        return bogaCall;
    }

    public static boolean isIncoming() {
        return incoming;
    }

    public static boolean isOutgoing() {
        return outgoing;
    }

    public static boolean isSpeakerphone() {
        return speakerphone;
    }

    public static long callStartedAtMs() {
        return callStartedAtMs;
    }

    public static void setIncomingBanner(String callerName, boolean active) {
        incomingCallerBanner = callerName == null ? "" : callerName;
        incomingBannerActive = active && !incomingCallerBanner.isEmpty();
    }

    public static boolean hasIncomingBanner() {
        return incomingBannerActive;
    }

    public static String incomingCallerBanner() {
        return incomingCallerBanner;
    }

    public static void setPendingReport(@Nullable PendingReport report) {
        pendingReport = report;
    }

    @Nullable
    public static PendingReport pendingReport() {
        return pendingReport;
    }

    /** Smoothly interpolates first-person pose blends per rendered frame (no tick snapping). */
    public static float[] stepFirstPersonBlends(byte targetState) {
        long nowNs = System.nanoTime();
        float dt = lastAnimFrameNs == 0L ? 0.016f : Math.min(0.1f, (nowNs - lastAnimFrameNs) / 1_000_000_000.0f);
        lastAnimFrameNs = nowNs;
        float speed = Math.min(1.0f, dt * 11.0f);
        float earGoal = targetState == PhoneCallManager.STATE_IN_CALL ? 1.0f : 0.0f;
        float recGoal = targetState == PhoneCallManager.STATE_RECORDING ? 1.0f : 0.0f;
        animEarBlend += (earGoal - animEarBlend) * speed;
        animRecBlend += (recGoal - animRecBlend) * speed;
        return new float[] { animEarBlend, animRecBlend };
    }

    public static void clearAll() {
        VISUAL_STATES.clear();
        contacts = List.of();
        selfState = PhoneCallManager.STATE_IDLE;
        peerName = "";
        bogaCall = false;
        incoming = false;
        outgoing = false;
        speakerphone = false;
        callStartedAtMs = 0L;
        incomingCallerBanner = "";
        incomingBannerActive = false;
        pendingReport = null;
        animEarBlend = 0.0f;
        animRecBlend = 0.0f;
        lastAnimFrameNs = 0L;
    }
}
