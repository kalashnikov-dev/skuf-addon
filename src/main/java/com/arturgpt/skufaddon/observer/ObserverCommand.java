package com.arturgpt.skufaddon.observer;

import net.minecraft.commands.CommandSourceStack;
import net.minecraft.commands.Commands;
import net.minecraft.network.chat.Component;
import net.minecraft.server.level.ServerPlayer;
import net.minecraftforge.event.RegisterCommandsEvent;

import com.mojang.brigadier.arguments.StringArgumentType;
import com.mojang.brigadier.builder.LiteralArgumentBuilder;

/**
 * Серверная команда /boga (приватный вывод вызвавшему, не засоряет общий чат):
 * - /boga look [комментарий]
 * - /boga rate good
 * - /boga rate bad [как надо было ответить]
 * - /boga status
 * - /boga mood <ugar|pot|no_sweat|pohui> (OP)
 * - /boga dream (OP)
 * - /boga voice <status|on|off|test [текст]>
 * - /boga mic <status|wake|always|off|echo on|echo off>
 * - /boga peek <status|now>
 * - /boga proactive <status|on|quiet|off|test [player]>
 * - /boga dm <сообщение> (личка с Богом А)
 * - /boga call [all|status] (прямой голосовой созвон Live API)
 * - /boga hangup (завершить звонок)
 */
public final class ObserverCommand {

    private ObserverCommand() {}

    public static void onRegisterCommands(RegisterCommandsEvent event) {
        event.getDispatcher().register(
                Commands.literal("boga")
                        .then(Commands.literal("rate")
                                .requires(src -> src.hasPermission(2))
                                .then(Commands.literal("good")
                                        .executes(ctx -> submitRating(ctx.getSource(), "good", null)))
                                .then(Commands.literal("bad")
                                        .executes(ctx -> submitRating(ctx.getSource(), "bad", null))
                                        .then(Commands.argument("rewrite", StringArgumentType.greedyString())
                                                .executes(ctx -> submitRating(
                                                        ctx.getSource(),
                                                        "bad",
                                                        StringArgumentType.getString(ctx, "rewrite"))))))
                        .then(Commands.literal("look")
                                .executes(ctx -> requestVisionLook(ctx.getSource(), null))
                                .then(Commands.argument("comment", StringArgumentType.greedyString())
                                        .executes(ctx -> requestVisionLook(
                                                ctx.getSource(),
                                                StringArgumentType.getString(ctx, "comment")))))
                        .then(Commands.literal("status")
                                .executes(ctx -> fetchStatus(ctx.getSource())))
                        .then(Commands.literal("mood")
                                .requires(src -> src.hasPermission(2))
                                .then(Commands.literal("ugar")
                                        .executes(ctx -> setMood(ctx.getSource(), "ugar")))
                                .then(Commands.literal("pot")
                                        .executes(ctx -> setMood(ctx.getSource(), "pot")))
                                .then(Commands.literal("no_sweat")
                                        .executes(ctx -> setMood(ctx.getSource(), "no_sweat")))
                                .then(Commands.literal("pohui")
                                        .executes(ctx -> setMood(ctx.getSource(), "pohui"))))
                        .then(Commands.literal("dream")
                                .requires(src -> src.hasPermission(2))
                                .executes(ctx -> triggerDream(ctx.getSource(), false)))
                        .then(Commands.literal("voice")
                                .then(Commands.literal("status")
                                        .executes(ctx -> reportVoiceStatus(ctx.getSource())))
                                .then(Commands.literal("on")
                                        .requires(src -> src.hasPermission(2))
                                        .executes(ctx -> setVoiceEnabled(ctx.getSource(), true)))
                                .then(Commands.literal("off")
                                        .requires(src -> src.hasPermission(2))
                                        .executes(ctx -> setVoiceEnabled(ctx.getSource(), false)))
                                .then(Commands.literal("test")
                                        .requires(src -> src.hasPermission(2))
                                        .executes(ctx -> triggerVoiceTest(ctx.getSource(), null))
                                        .then(Commands.argument("text", StringArgumentType.greedyString())
                                                .executes(ctx -> triggerVoiceTest(
                                                        ctx.getSource(),
                                                        StringArgumentType.getString(ctx, "text"))))))
                        .then(Commands.literal("mic")
                                .then(Commands.literal("status")
                                        .executes(ctx -> reportMicStatus(ctx.getSource())))
                                .then(Commands.literal("wake")
                                        .executes(ctx -> setMicMode(ctx.getSource(), VoiceMicManager.MicMode.WAKE)))
                                .then(Commands.literal("always")
                                        .executes(ctx -> setMicMode(ctx.getSource(), VoiceMicManager.MicMode.ALWAYS)))
                                .then(Commands.literal("off")
                                        .executes(ctx -> setMicMode(ctx.getSource(), VoiceMicManager.MicMode.OFF)))
                                .then(Commands.literal("echo")
                                        .then(Commands.literal("on")
                                                .executes(ctx -> setMicEchoGate(ctx.getSource(), true)))
                                        .then(Commands.literal("off")
                                                .executes(ctx -> setMicEchoGate(ctx.getSource(), false)))))
                        .then(Commands.literal("peek")
                                .then(Commands.literal("status")
                                        .executes(ctx -> reportPeekStatus(ctx.getSource())))
                                .then(Commands.literal("now")
                                        .requires(src -> src.hasPermission(2))
                                        .executes(ctx -> triggerPeekNow(ctx.getSource()))))
                        .then(Commands.literal("proactive")
                                .then(Commands.literal("status")
                                        .executes(ctx -> reportProactiveStatus(ctx.getSource())))
                                .then(Commands.literal("on")
                                        .executes(ctx -> setProactiveMode(ctx.getSource(), DmChatNetwork.PROACTIVE_ON)))
                                .then(Commands.literal("quiet")
                                        .executes(
                                                ctx -> setProactiveMode(ctx.getSource(),
                                                        DmChatNetwork.PROACTIVE_QUIET)))
                                .then(Commands.literal("off")
                                        .executes(
                                                ctx -> setProactiveMode(ctx.getSource(), DmChatNetwork.PROACTIVE_OFF)))
                                .then(Commands.literal("test")
                                        .requires(src -> src.hasPermission(2))
                                        .executes(ctx -> triggerProactiveTest(ctx.getSource(), null))
                                        .then(Commands.argument("player", StringArgumentType.word())
                                                .executes(ctx -> triggerProactiveTest(
                                                        ctx.getSource(),
                                                        StringArgumentType.getString(ctx, "player")))))
                                .then(buildProactiveWorldCommand()))
                        .then(Commands.literal("dm")
                                .then(Commands.argument("message", StringArgumentType.greedyString())
                                        .executes(ctx -> sendPrivateDm(
                                                ctx.getSource(),
                                                StringArgumentType.getString(ctx, "message")))))
                        .then(Commands.literal("call")
                                .executes(ctx -> startVoiceCall(ctx.getSource(), false))
                                .then(Commands.literal("all")
                                        .executes(ctx -> startVoiceCall(ctx.getSource(), true)))
                                .then(Commands.literal("status")
                                        .executes(ctx -> reportCallStatus(ctx.getSource()))))
                        .then(Commands.literal("hangup")
                                .executes(ctx -> hangupVoiceCall(ctx.getSource()))));
    }

    private static int submitRating(CommandSourceStack src, String rating, String rewrite) {
        String caller = src.getTextName();
        ObserverHttpClient.sendFeedbackAsync(
                src.getServer(),
                rating,
                rewrite,
                caller,
                msg -> src.sendSuccess(() -> Component.literal(msg), false));
        return 1;
    }

    private static int fetchStatus(CommandSourceStack src) {
        ObserverHttpClient.fetchBogaStatusAsync(
                src.getServer(),
                msg -> src.sendSuccess(() -> Component.literal(msg), false));
        return 1;
    }

    private static int setMood(CommandSourceStack src, String moodCode) {
        ObserverHttpClient.setMoodAsync(
                src.getServer(),
                moodCode,
                msg -> src.sendSuccess(() -> Component.literal(msg), false));
        return 1;
    }

    private static int requestVisionLook(CommandSourceStack src, String comment) {
        if (!(src.getEntity() instanceof ServerPlayer player)) {
            src.sendFailure(Component.literal("[Бог А] Команда /boga look доступна только игроку."));
            return 0;
        }
        ServerVisionAssembler.requestFromCommand(player, comment);
        return 1;
    }

    private static int triggerDream(CommandSourceStack src, boolean dryRun) {
        ObserverHttpClient.triggerDreamAsync(
                src.getServer(),
                dryRun,
                msg -> src.sendSuccess(() -> Component.literal(msg), false));
        return 1;
    }

    private static int reportVoiceStatus(CommandSourceStack src) {
        boolean on = VoiceNetwork.isVoiceEnabled();
        String backend = SvcVoiceBridge.isSvcActive() ? "Simple Voice Chat (StaticAudioChannel + микрофон)" :
                (SvcVoiceBridge.isSvcLoaded() ? "SVC загружен (ожидает сервер)" : "OpenAL fallback");
        String micInfo = "";
        if (src.getEntity() instanceof ServerPlayer player) {
            micInfo = " | Микрофон: " + VoiceMicManager.getMode(player.getUUID()).code();
        }
        final String finalMicInfo = micInfo;
        src.sendSuccess(
                () -> Component
                        .literal("[Бог А] Голос: " + (on ? "ВКЛ" : "ВЫКЛ") + " [" + backend + "]" + finalMicInfo),
                false);
        return 1;
    }

    private static int reportMicStatus(CommandSourceStack src) {
        if (!(src.getEntity() instanceof ServerPlayer player)) {
            src.sendSuccess(
                    () -> Component.literal("[Бог А] Серверный захват SVC: " +
                            (ObserverConfig.SVC_VOICE_INPUT_ENABLED.get() ? "ВКЛ" : "ВЫКЛ")),
                    false);
            return 1;
        }
        String mode = VoiceMicManager.getMode(player.getUUID()).code();
        String echo = VoiceMicManager.isEchoGateEnabled(player.getUUID()) ? "ВКЛ" : "ВЫКЛ";
        src.sendSuccess(
                () -> Component.literal("[Бог А] Микрофон (" + (SvcVoiceBridge.isSvcLoaded() ? "SVC" : "нет SVC") +
                        "): режим=" + mode + ", эхо-гейт=" + echo),
                false);
        return 1;
    }

    private static int setMicMode(CommandSourceStack src, VoiceMicManager.MicMode mode) {
        if (!(src.getEntity() instanceof ServerPlayer player)) {
            src.sendFailure(Component.literal("[Бог А] Команда /boga mic доступна только игроку."));
            return 0;
        }
        VoiceMicManager.setMode(player.getUUID(), mode);
        src.sendSuccess(
                () -> Component.literal("[Бог А] Режим микрофона: " + mode.code()),
                false);
        return 1;
    }

    private static int setMicEchoGate(CommandSourceStack src, boolean enabled) {
        if (!(src.getEntity() instanceof ServerPlayer player)) {
            src.sendFailure(Component.literal("[Бог А] Команда /boga mic echo доступна только игроку."));
            return 0;
        }
        VoiceMicManager.setEchoGateEnabled(player.getUUID(), enabled);
        src.sendSuccess(
                () -> Component.literal("[Бог А] Эхо-гейт микрофона: " + (enabled ? "ВКЛ" : "ВЫКЛ")),
                false);
        return 1;
    }

    private static int setVoiceEnabled(CommandSourceStack src, boolean enabled) {
        ObserverHttpClient.setVoiceEnabledAsync(
                src.getServer(),
                enabled,
                msg -> src.sendSuccess(() -> Component.literal(msg), false));
        return 1;
    }

    private static int triggerVoiceTest(CommandSourceStack src, String text) {
        src.sendSuccess(() -> Component.literal("[Бог А] Генерирую тестовый голос..."), false);
        ObserverHttpClient.triggerVoiceTestAsync(
                src.getServer(),
                text,
                msg -> src.sendSuccess(() -> Component.literal(msg), false));
        return 1;
    }

    private static int reportPeekStatus(CommandSourceStack src) {
        boolean globalOn = ServerVisionAssembler.isAutoPeekGloballyEnabled();
        if (!(src.getEntity() instanceof ServerPlayer player)) {
            src.sendSuccess(
                    () -> Component.literal("[Бог А] Авто-подглядывание: " + (globalOn ? "ВКЛ" : "ВЫКЛ")),
                    false);
            return 1;
        }
        boolean canNow = ServerVisionAssembler.canAutoPeekPlayer(player);
        src.sendSuccess(
                () -> Component.literal("[Бог А] Авто-подглядывание всегда ВКЛ (сервер=" + (globalOn ? "ВКЛ" : "ВЫКЛ") +
                        ", доступно сейчас=" + (canNow ? "да" : "нет (GUI/звонок/режим)") + ")."),
                false);
        return 1;
    }

    private static int reportProactiveStatus(CommandSourceStack src) {
        String playerMode = (src.getEntity() instanceof ServerPlayer sp) ?
                DmChatNetwork.getProactiveMode(sp.getUUID()) : DmChatNetwork.PROACTIVE_ON;
        ObserverHttpClient.fetchProactiveStatusAsync(
                src.getServer(),
                playerMode,
                msg -> src.sendSuccess(() -> Component.literal(msg), false));
        return 1;
    }

    private static int setProactiveMode(CommandSourceStack src, String mode) {
        if (!(src.getEntity() instanceof ServerPlayer player)) {
            src.sendFailure(Component.literal("[Бог А] Команда /boga proactive on|quiet|off доступна только игроку."));
            return 0;
        }
        String norm = DmChatNetwork.normalizeProactiveMode(mode);
        DmChatNetwork.setProactiveMode(player.getUUID(), norm);
        src.sendSuccess(
                () -> Component.literal("[Бог А] Проактивные ЛС для тебя: " + norm),
                false);
        return 1;
    }

    private static int triggerProactiveTest(CommandSourceStack src, String targetName) {
        ServerPlayer target = null;
        if (targetName != null && !targetName.isBlank()) {
            target = src.getServer().getPlayerList().getPlayerByName(targetName.trim());
        } else if (src.getEntity() instanceof ServerPlayer sp) {
            target = sp;
        } else {
            for (ServerPlayer p : src.getServer().getPlayerList().getPlayers()) {
                target = p;
                break;
            }
        }
        if (target == null) {
            src.sendFailure(Component.literal("[Бог А] Целевой игрок не найден онлайн."));
            return 0;
        }
        boolean sent = ObserverEvents.triggerProactiveTest(target, true);
        if (sent) {
            final String who = target.getGameProfile().getName();
            src.sendSuccess(() -> Component.literal("[Бог А] Запущен тест проактивного ЛС для " + who + "..."), false);
            return 1;
        }
        src.sendFailure(Component.literal("[Бог А] Не удалось запустить тест (Observer выключен)."));
        return 0;
    }

    private static int triggerWorldEffectTest(CommandSourceStack src, String effectId, String targetName) {
        ServerPlayer target = (targetName != null && !targetName.isBlank()) ?
                src.getServer().getPlayerList().getPlayerByName(targetName.trim()) :
                (src.getEntity() instanceof ServerPlayer sp ? sp : null);
        if (target == null) {
            src.sendFailure(Component.literal("[Бог А] Целевой игрок не найден онлайн."));
            return 0;
        }
        boolean ok = SkyExecutor.executeEffect(target, effectId, null, 0, true);
        if (ok) {
            final String who = target.getGameProfile().getName();
            src.sendSuccess(
                    () -> Component.literal("[SkyExecutor] Выполнен эффект " + effectId + " для " + who + "."),
                    false);
            return 1;
        }
        src.sendFailure(
                Component.literal("[SkyExecutor] Не удалось выполнить эффект " + effectId + " (условие/ID?)."));
        return 0;
    }

    private static LiteralArgumentBuilder<CommandSourceStack> buildProactiveWorldCommand() {
        var playerArg = Commands.argument("player", StringArgumentType.word())
                .executes(ctx -> triggerWorldEffectTest(
                        ctx.getSource(),
                        StringArgumentType.getString(ctx, "effect"),
                        StringArgumentType.getString(ctx, "player")));
        var effectArg = Commands.argument("effect", StringArgumentType.word())
                .executes(ctx -> triggerWorldEffectTest(
                        ctx.getSource(),
                        StringArgumentType.getString(ctx, "effect"),
                        null))
                .then(playerArg);
        return Commands.literal("world")
                .requires(src -> src.hasPermission(2))
                .then(effectArg);
    }

    private static int triggerPeekNow(CommandSourceStack src) {
        if (!(src.getEntity() instanceof ServerPlayer player)) {
            src.sendFailure(Component.literal("[Бог А] Команда /boga peek now доступна только игроку."));
            return 0;
        }
        boolean sent = ServerVisionAssembler.requestAutoPeek(player, "ручная проверка", true);
        if (sent) {
            src.sendSuccess(() -> Component.literal("[Бог А] Тихий авто-кадр запрошен..."), false);
            return 1;
        }
        src.sendFailure(
                Component.literal("[Бог А] Не удалось запросить авто-кадр (Observer выключен или идёт загрузка)."));
        return 0;
    }

    private static int sendPrivateDm(CommandSourceStack src, String message) {
        if (!(src.getEntity() instanceof ServerPlayer player)) {
            src.sendFailure(Component.literal("[Бог А] Команда /boga dm доступна только игроку."));
            return 0;
        }
        String clean = message == null ? "" : message.trim();
        if (clean.isEmpty()) {
            src.sendFailure(Component.literal("[Бог А] Напиши текст после /boga dm."));
            return 0;
        }
        ObserverEvents.dispatchPrivateDm(player, clean);
        return 1;
    }

    private static int startVoiceCall(CommandSourceStack src, boolean broadcastAll) {
        if (!(src.getEntity() instanceof ServerPlayer player)) {
            src.sendFailure(Component.literal("[Бог А] Команда /boga call доступна только игроку."));
            return 0;
        }
        return VoiceCallManager.startCall(player, broadcastAll) ? 1 : 0;
    }

    private static int reportCallStatus(CommandSourceStack src) {
        src.sendSuccess(() -> Component.literal(VoiceCallManager.getStatusText()), false);
        return 1;
    }

    private static int hangupVoiceCall(CommandSourceStack src) {
        ServerPlayer requester = src.getEntity() instanceof ServerPlayer p ? p : null;
        if (!VoiceCallManager.hangup(requester, "command")) {
            src.sendSuccess(() -> Component.literal("[Бог А] Сейчас активного звонка нет."), false);
        }
        return 1;
    }
}
