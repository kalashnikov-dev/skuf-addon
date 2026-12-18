package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.client.observer.DmChatClient;
import com.arturgpt.skufaddon.client.render.OreRevealRenderer;

import net.minecraft.core.BlockPos;
import net.minecraft.network.FriendlyByteBuf;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerPlayer;
import net.minecraftforge.api.distmarker.Dist;
import net.minecraftforge.fml.DistExecutor;
import net.minecraftforge.network.NetworkDirection;
import net.minecraftforge.network.NetworkRegistry;
import net.minecraftforge.network.PacketDistributor;
import net.minecraftforge.network.simple.SimpleChannel;

import java.util.List;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Сетевой канал для окна личного чата с Богом А (F7).
 * Поддерживает пагинированную историю из memory.db (scope=private:<player>),
 * отправку/доставку ЛС, статус «Бог А думает…» и быстрые кнопки (Звонок / Микро).
 */
public final class DmChatNetwork {

    public static final byte ACTION_TOGGLE_CALL = 1;
    public static final byte ACTION_CYCLE_MIC = 2;
    public static final byte ACTION_DM_OPEN = 3;
    public static final byte ACTION_DM_CLOSE = 4;

    public static final String PROACTIVE_ON = "on";
    public static final String PROACTIVE_QUIET = "quiet";
    public static final String PROACTIVE_OFF = "off";

    public static final byte STAGE_IDLE = 0;
    public static final byte STAGE_READING = 1;
    public static final byte STAGE_THINKING = 2;
    public static final byte STAGE_TYPING = 3;

    private static final int MAX_TEXT_CHARS = 2048;
    private static final String VERSION = "4";
    private static final SimpleChannel CHANNEL = NetworkRegistry.newSimpleChannel(
            SkufAddon.id("dm_chat"),
            () -> VERSION,
            VERSION::equals,
            VERSION::equals);

    public record DmEntry(long id, boolean fromBogA, boolean voice, long epochSec, String text) {

        public static void write(DmEntry entry, FriendlyByteBuf buf) {
            buf.writeVarLong(entry.id());
            buf.writeBoolean(entry.fromBogA());
            buf.writeBoolean(entry.voice());
            buf.writeVarLong(entry.epochSec());
            String t = entry.text() != null ? entry.text() : "";
            if (t.length() > MAX_TEXT_CHARS) {
                t = t.substring(0, MAX_TEXT_CHARS);
            }
            buf.writeUtf(t, MAX_TEXT_CHARS);
        }

        public static DmEntry read(FriendlyByteBuf buf) {
            long id = buf.readVarLong();
            boolean fromBogA = buf.readBoolean();
            boolean voice = buf.readBoolean();
            long epochSec = buf.readVarLong();
            String text = buf.readUtf(MAX_TEXT_CHARS);
            return new DmEntry(id, fromBogA, voice, epochSec, text);
        }
    }

    public record HistoryRequest(long beforeId, int limit) {

        void write(FriendlyByteBuf buf) {
            buf.writeVarLong(beforeId);
            buf.writeVarInt(limit);
        }

        static HistoryRequest read(FriendlyByteBuf buf) {
            return new HistoryRequest(buf.readVarLong(), buf.readVarInt());
        }
    }

    public record SendDm(String message) {

        void write(FriendlyByteBuf buf) {
            buf.writeUtf(message != null ? message : "", 500);
        }

        static SendDm read(FriendlyByteBuf buf) {
            return new SendDm(buf.readUtf(500));
        }
    }

    public record QuickAction(byte action) {

        void write(FriendlyByteBuf buf) {
            buf.writeByte(action);
        }

        static QuickAction read(FriendlyByteBuf buf) {
            return new QuickAction(buf.readByte());
        }
    }

    public record HistoryPage(
                              List<DmEntry> entries,
                              boolean prepend,
                              boolean hasMore,
                              long oldestId,
                              String micMode,
                              boolean inCall) {

        void write(FriendlyByteBuf buf) {
            buf.writeCollection(entries, (out, entry) -> DmEntry.write(entry, out));
            buf.writeBoolean(prepend);
            buf.writeBoolean(hasMore);
            buf.writeVarLong(oldestId);
            buf.writeUtf(micMode != null ? micMode : "wake", 16);
            buf.writeBoolean(inCall);
        }

        static HistoryPage read(FriendlyByteBuf buf) {
            List<DmEntry> list = buf.readList(DmEntry::read);
            boolean prepend = buf.readBoolean();
            boolean more = buf.readBoolean();
            long oldest = buf.readVarLong();
            String mic = buf.readUtf(16);
            boolean call = buf.readBoolean();
            return new HistoryPage(list, prepend, more, oldest, mic, call);
        }
    }

    public record PushMessage(DmEntry entry, boolean mirrorToChatIfClosed, boolean proactive) {

        void write(FriendlyByteBuf buf) {
            DmEntry.write(entry, buf);
            buf.writeBoolean(mirrorToChatIfClosed);
            buf.writeBoolean(proactive);
        }

        static PushMessage read(FriendlyByteBuf buf) {
            return new PushMessage(DmEntry.read(buf), buf.readBoolean(), buf.readBoolean());
        }
    }

    public record StatusUpdate(byte stage, int readingDurationMs, String micMode, boolean inCall) {

        public boolean thinking() {
            return stage != STAGE_IDLE;
        }

        public void write(FriendlyByteBuf buf) {
            buf.writeByte(stage);
            buf.writeVarInt(Math.max(0, readingDurationMs));
            buf.writeUtf(micMode != null ? micMode : "wake", 16);
            buf.writeBoolean(inCall);
        }

        public static StatusUpdate read(FriendlyByteBuf buf) {
            return new StatusUpdate(buf.readByte(), buf.readVarInt(), buf.readUtf(16), buf.readBoolean());
        }
    }

    public record SyncPrefs(boolean dmTtsEnabled, String proactiveMode) {

        public static void write(SyncPrefs prefs, FriendlyByteBuf buf) {
            buf.writeBoolean(prefs.dmTtsEnabled());
            buf.writeUtf(normalizeProactiveMode(prefs.proactiveMode()), 16);
        }

        public static SyncPrefs read(FriendlyByteBuf buf) {
            return new SyncPrefs(buf.readBoolean(), normalizeProactiveMode(buf.readUtf(16)));
        }
    }

    public record OreHighlight(List<BlockPos> positions, int durationTicks) {

        void write(FriendlyByteBuf buf) {
            int n = positions == null ? 0 : Math.min(positions.size(), 16);
            buf.writeVarInt(n);
            for (int i = 0; i < n; i++) {
                buf.writeBlockPos(positions.get(i));
            }
            buf.writeVarInt(durationTicks);
        }

        static OreHighlight read(FriendlyByteBuf buf) {
            int n = Math.max(0, Math.min(buf.readVarInt(), 16));
            java.util.List<BlockPos> list = new java.util.ArrayList<>(n);
            for (int i = 0; i < n; i++) {
                list.add(buf.readBlockPos());
            }
            int dur = buf.readVarInt();
            return new OreHighlight(list, dur);
        }
    }

    private static final ConcurrentHashMap<UUID, Boolean> DM_TTS_PREFS = new ConcurrentHashMap<>();
    private static final ConcurrentHashMap<UUID, String> PROACTIVE_PREFS = new ConcurrentHashMap<>();
    private static final java.util.Set<UUID> OPEN_DM_SCREENS = ConcurrentHashMap.newKeySet();

    public static String normalizeProactiveMode(String mode) {
        if (mode == null) {
            return PROACTIVE_ON;
        }
        String norm = mode.trim().toLowerCase(java.util.Locale.ROOT);
        return switch (norm) {
            case PROACTIVE_QUIET, PROACTIVE_OFF -> norm;
            default -> PROACTIVE_ON;
        };
    }

    private DmChatNetwork() {}

    public static void init() {
        CHANNEL.messageBuilder(HistoryRequest.class, 0, NetworkDirection.PLAY_TO_SERVER)
                .encoder(HistoryRequest::write)
                .decoder(HistoryRequest::read)
                .consumerMainThread((msg, ctx) -> handleHistoryRequest(ctx.get().getSender(), msg))
                .add();

        CHANNEL.messageBuilder(SendDm.class, 1, NetworkDirection.PLAY_TO_SERVER)
                .encoder(SendDm::write)
                .decoder(SendDm::read)
                .consumerMainThread((msg, ctx) -> handleSendDm(ctx.get().getSender(), msg))
                .add();

        CHANNEL.messageBuilder(QuickAction.class, 2, NetworkDirection.PLAY_TO_SERVER)
                .encoder(QuickAction::write)
                .decoder(QuickAction::read)
                .consumerMainThread((msg, ctx) -> handleQuickAction(ctx.get().getSender(), msg))
                .add();

        CHANNEL.messageBuilder(HistoryPage.class, 3, NetworkDirection.PLAY_TO_CLIENT)
                .encoder(HistoryPage::write)
                .decoder(HistoryPage::read)
                .consumerMainThread((msg, ctx) -> DistExecutor.unsafeRunWhenOn(
                        Dist.CLIENT,
                        () -> () -> DmChatClient.onHistoryPage(
                                msg.entries(),
                                msg.prepend(),
                                msg.hasMore(),
                                msg.oldestId(),
                                msg.micMode(),
                                msg.inCall())))
                .add();

        CHANNEL.messageBuilder(PushMessage.class, 4, NetworkDirection.PLAY_TO_CLIENT)
                .encoder(PushMessage::write)
                .decoder(PushMessage::read)
                .consumerMainThread((msg, ctx) -> DistExecutor.unsafeRunWhenOn(
                        Dist.CLIENT,
                        () -> () -> DmChatClient.onPushMessage(
                                msg.entry(), msg.mirrorToChatIfClosed(), msg.proactive())))
                .add();

        CHANNEL.messageBuilder(StatusUpdate.class, 5, NetworkDirection.PLAY_TO_CLIENT)
                .encoder(StatusUpdate::write)
                .decoder(StatusUpdate::read)
                .consumerMainThread((msg, ctx) -> DistExecutor.unsafeRunWhenOn(
                        Dist.CLIENT,
                        () -> () -> DmChatClient.onStatusUpdate(
                                msg.stage(), msg.readingDurationMs(), msg.micMode(), msg.inCall())))
                .add();

        CHANNEL.messageBuilder(SyncPrefs.class, 6, NetworkDirection.PLAY_TO_SERVER)
                .encoder(SyncPrefs::write)
                .decoder(SyncPrefs::read)
                .consumerMainThread((msg, ctx) -> {
                    ServerPlayer sender = ctx.get().getSender();
                    if (sender != null) {
                        applyPrefs(sender.getUUID(), msg);
                    }
                })
                .add();

        CHANNEL.messageBuilder(OreHighlight.class, 7, NetworkDirection.PLAY_TO_CLIENT)
                .encoder(OreHighlight::write)
                .decoder(OreHighlight::read)
                .consumerMainThread((msg, ctx) -> DistExecutor.unsafeRunWhenOn(
                        Dist.CLIENT,
                        () -> () -> OreRevealRenderer.highlight(msg.positions(), msg.durationTicks())))
                .add();
    }

    public static void syncPrefs(boolean dmTtsEnabled, String proactiveMode) {
        CHANNEL.sendToServer(new SyncPrefs(dmTtsEnabled, normalizeProactiveMode(proactiveMode)));
    }

    public static void applyPrefs(UUID playerUuid, SyncPrefs prefs) {
        if (playerUuid == null || prefs == null) {
            return;
        }
        DM_TTS_PREFS.put(playerUuid, prefs.dmTtsEnabled());
        PROACTIVE_PREFS.put(playerUuid, normalizeProactiveMode(prefs.proactiveMode()));
    }

    public static boolean isDmTtsEnabled(UUID playerUuid) {
        return playerUuid != null && Boolean.TRUE.equals(DM_TTS_PREFS.get(playerUuid));
    }

    public static String getProactiveMode(UUID playerUuid) {
        if (playerUuid == null) {
            return PROACTIVE_ON;
        }
        return normalizeProactiveMode(PROACTIVE_PREFS.getOrDefault(playerUuid, PROACTIVE_ON));
    }

    public static void setProactiveMode(UUID playerUuid, String mode) {
        if (playerUuid != null) {
            PROACTIVE_PREFS.put(playerUuid, normalizeProactiveMode(mode));
        }
    }

    public static boolean isDmScreenOpen(UUID playerUuid) {
        return playerUuid != null && OPEN_DM_SCREENS.contains(playerUuid);
    }

    public static void setDmScreenOpen(UUID playerUuid, boolean open) {
        if (playerUuid == null) {
            return;
        }
        if (open) {
            OPEN_DM_SCREENS.add(playerUuid);
        } else {
            OPEN_DM_SCREENS.remove(playerUuid);
        }
    }

    public static void clearPlayerState(UUID playerUuid) {
        if (playerUuid == null) {
            return;
        }
        OPEN_DM_SCREENS.remove(playerUuid);
    }

    public static void requestHistory(long beforeId, int limit) {
        CHANNEL.sendToServer(new HistoryRequest(beforeId, limit));
    }

    public static void sendDm(String message) {
        if (message == null || message.isBlank()) {
            return;
        }
        CHANNEL.sendToServer(new SendDm(message.trim()));
    }

    public static void sendQuickAction(byte action) {
        CHANNEL.sendToServer(new QuickAction(action));
    }

    public static void pushMessage(ServerPlayer target, DmEntry entry, boolean mirrorToChatIfClosed) {
        pushMessage(target, entry, mirrorToChatIfClosed, false);
    }

    public static void pushMessage(
                                   ServerPlayer target,
                                   DmEntry entry,
                                   boolean mirrorToChatIfClosed,
                                   boolean proactive) {
        if (target == null || target.hasDisconnected() || entry == null) {
            return;
        }
        CHANNEL.send(
                PacketDistributor.PLAYER.with(() -> target),
                new PushMessage(entry, mirrorToChatIfClosed, proactive));
    }

    public static void sendOreHighlight(ServerPlayer target, List<BlockPos> positions, int durationTicks) {
        if (target == null || target.hasDisconnected() || positions == null || positions.isEmpty()) {
            return;
        }
        CHANNEL.send(
                PacketDistributor.PLAYER.with(() -> target),
                new OreHighlight(positions, durationTicks));
    }

    public static int computeReadingMs(String msg) {
        int len = msg == null ? 0 : msg.trim().length();
        return Math.max(400, Math.min(900, 350 + 25 * len));
    }

    public static byte resolveStage(byte stage, long readingUntilMs, long nowMs) {
        if (stage == STAGE_READING && nowMs >= readingUntilMs) {
            return STAGE_THINKING;
        }
        return stage;
    }

    public static String statusLabel(byte stage, int dots) {
        int clampedDots = Math.max(0, Math.min(3, dots));
        String suffix = ".".repeat(clampedDots);
        return switch (stage) {
            case STAGE_READING -> "Бог А читает" + suffix;
            case STAGE_THINKING -> "Бог А думает" + suffix;
            case STAGE_TYPING -> "Бог А печатает" + suffix;
            default -> "";
        };
    }

    public static void pushStatus(ServerPlayer target, boolean thinking) {
        pushStage(target, thinking ? STAGE_THINKING : STAGE_IDLE, 0);
    }

    public static void pushStage(ServerPlayer target, byte stage, int readingDurationMs) {
        if (target == null || target.hasDisconnected()) {
            return;
        }
        String mic = VoiceMicManager.getMode(target.getUUID()).code();
        boolean inCall = VoiceCallManager.isPlayerInActiveCall(target.getUUID());
        CHANNEL.send(
                PacketDistributor.PLAYER.with(() -> target),
                new StatusUpdate(stage, Math.max(0, readingDurationMs), mic, inCall));
    }

    private static void handleHistoryRequest(ServerPlayer sender, HistoryRequest msg) {
        if (sender == null || sender.getServer() == null) {
            return;
        }
        MinecraftServer server = sender.getServer();
        int limit = Math.max(1, Math.min(msg.limit(), 200));
        long beforeId = Math.max(0L, msg.beforeId());
        String mic = VoiceMicManager.getMode(sender.getUUID()).code();
        boolean inCall = VoiceCallManager.isPlayerInActiveCall(sender.getUUID());

        ObserverHttpClient.fetchDmHistoryAsync(server, sender, limit, beforeId, page -> {
            if (sender.hasDisconnected()) {
                return;
            }
            List<DmEntry> entries = page != null ? page.entries() : List.of();
            boolean hasMore = page != null && page.hasMore();
            long oldestId = page != null ? page.oldestId() : 0L;
            CHANNEL.send(
                    PacketDistributor.PLAYER.with(() -> sender),
                    new HistoryPage(entries, beforeId > 0L, hasMore, oldestId, mic, inCall));
        });
    }

    private static void handleSendDm(ServerPlayer sender, SendDm msg) {
        if (sender == null || msg == null || msg.message().isBlank()) {
            return;
        }
        ObserverEvents.dispatchPrivateDm(sender, msg.message());
    }

    private static void handleQuickAction(ServerPlayer sender, QuickAction msg) {
        if (sender == null || msg == null) {
            return;
        }
        if (msg.action() == ACTION_TOGGLE_CALL) {
            if (VoiceCallManager.isPlayerInActiveCall(sender.getUUID())) {
                VoiceCallManager.hangup(sender, "dm_button");
            } else {
                VoiceCallManager.startCall(sender, false);
            }
            pushStatus(sender, false);
        } else if (msg.action() == ACTION_CYCLE_MIC) {
            VoiceMicManager.MicMode cur = VoiceMicManager.getMode(sender.getUUID());
            VoiceMicManager.MicMode next = switch (cur) {
                case WAKE -> VoiceMicManager.MicMode.ALWAYS;
                case ALWAYS -> VoiceMicManager.MicMode.OFF;
                case OFF -> VoiceMicManager.MicMode.WAKE;
            };
            VoiceMicManager.setMode(sender.getUUID(), next);
            pushStatus(sender, false);
        } else if (msg.action() == ACTION_DM_OPEN) {
            setDmScreenOpen(sender.getUUID(), true);
        } else if (msg.action() == ACTION_DM_CLOSE) {
            setDmScreenOpen(sender.getUUID(), false);
        }
    }
}
