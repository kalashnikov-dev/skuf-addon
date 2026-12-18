package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.server.level.ServerPlayer;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import dev.architectury.event.EventResult;
import dev.ftb.mods.ftbquests.events.ObjectCompletedEvent;
import dev.ftb.mods.ftbquests.quest.Chapter;
import dev.ftb.mods.ftbquests.quest.Quest;
import dev.ftb.mods.ftbquests.quest.QuestObjectBase;
import dev.ftb.mods.ftbquests.quest.ServerQuestFile;
import dev.ftb.mods.ftbquests.quest.TeamData;
import dev.ftb.mods.ftbquests.util.TextUtils;

import java.util.List;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Изолированный мост к FTB Quests (вызывается ТОЛЬКО при ModList.get().isLoaded("ftbquests")).
 * 1) Читает реальный прогресс команды игрока и вычисляет открытые прямо сейчас frontier-квесты.
 * 2) Слушает закрытие глав и ключевых milestone-квестов (hexagon / gear / size >= 1.5) для Бога А.
 */
final class FtbQuestsBridge {

    private static final int MAX_FRONTIER = 4;
    private static final AtomicBoolean LISTENERS_REGISTERED = new AtomicBoolean(false);

    private FtbQuestsBridge() {}

    static void registerMilestoneListeners() {
        if (!LISTENERS_REGISTERED.compareAndSet(false, true)) {
            return;
        }
        try {
            ObjectCompletedEvent.CHAPTER.register(event -> {
                onChapterCompleted(event);
                return EventResult.pass();
            });
            ObjectCompletedEvent.QUEST.register(event -> {
                onQuestCompleted(event);
                return EventResult.pass();
            });
            SkufAddon.LOGGER.info("[Observer] FTB Quests milestone listeners registered");
        } catch (Throwable t) {
            SkufAddon.LOGGER.warn("[Observer] Failed to register FTB Quests listeners: {}", t.toString());
        }
    }

    private static void onChapterCompleted(ObjectCompletedEvent.ChapterEvent event) {
        if (!ObserverConfig.ENABLED.get()) {
            return;
        }
        Chapter chapter = event.getChapter();
        if (chapter == null) {
            return;
        }
        ServerPlayer actor = firstOnlinePlayer(event.getOnlineMembers());
        if (actor == null || actor.getServer() == null) {
            return;
        }
        String chTitle = serverSafeTitle(chapter);
        JsonObject payload = new JsonObject();
        payload.addProperty("kind", "chapter");
        payload.addProperty("chapter_title", chTitle);
        payload.addProperty("quest_count", chapter.getQuests().size());

        SkufAddon.LOGGER.info("[Observer] FTB chapter completed: {} -> {}", actor.getGameProfile().getName(), chTitle);
        ObserverHttpClient.sendWorldEvent(
                actor.getServer(),
                actor,
                "quest_milestone",
                payload,
                ObserverHttpClient.EventPriority.NOTABLE,
                actor.blockPosition(),
                actor.level().dimension().location().toString());
    }

    private static void onQuestCompleted(ObjectCompletedEvent.QuestEvent event) {
        if (!ObserverConfig.ENABLED.get()) {
            return;
        }
        Quest quest = event.getQuest();
        if (quest == null || quest.isOptional() || !isMilestoneQuest(quest)) {
            return;
        }
        ServerPlayer actor = firstOnlinePlayer(event.getOnlineMembers());
        if (actor == null || actor.getServer() == null) {
            return;
        }
        String qTitle = serverSafeTitle(quest);
        Chapter ch = quest.getChapter();
        String chTitle = ch != null ? serverSafeTitle(ch) : "";

        JsonObject payload = new JsonObject();
        payload.addProperty("kind", "quest");
        payload.addProperty("quest_id", quest.getCodeString());
        payload.addProperty("quest_title", qTitle);
        payload.addProperty("chapter_title", chTitle);

        SkufAddon.LOGGER.info(
                "[Observer] FTB milestone quest completed: {} -> {} ({})",
                actor.getGameProfile().getName(),
                qTitle,
                chTitle);
        ObserverHttpClient.sendWorldEvent(
                actor.getServer(),
                actor,
                "quest_milestone",
                payload,
                ObserverHttpClient.EventPriority.NOTABLE,
                actor.blockPosition(),
                actor.level().dimension().location().toString());
    }

    private static String serverSafeTitle(QuestObjectBase obj) {
        // QuestObjectBase#getTitle() and #getAltTitle() are @OnlyIn(Dist.CLIENT) in FTB Quests 2001.4.17,
        // so Forge strips them on dedicated servers. getRawTitle() and TextUtils#parseRawText are server-safe.
        String raw = obj.getRawTitle();
        if (raw != null && !raw.isEmpty()) {
            try {
                return TextUtils.parseRawText(raw).getString();
            } catch (Throwable ignored) {
                return raw;
            }
        }
        return obj.getCodeString();
    }

    private static boolean isMilestoneQuest(Quest quest) {
        String shape = quest.getShape();
        boolean milestoneShape = "hexagon".equalsIgnoreCase(shape) || "gear".equalsIgnoreCase(shape);
        return milestoneShape || quest.getSize() >= 1.5;
    }

    private static ServerPlayer firstOnlinePlayer(List<ServerPlayer> members) {
        if (members == null || members.isEmpty()) {
            return null;
        }
        for (ServerPlayer p : members) {
            if (p != null) {
                return p;
            }
        }
        return null;
    }

    static JsonObject captureProgress(ServerPlayer player) {
        try {
            ServerQuestFile file = ServerQuestFile.INSTANCE;
            if (file == null) {
                return null;
            }
            TeamData data = file.getOrCreateTeamData(player);
            if (data == null) {
                return null;
            }

            int completed = 0;
            int total = 0;
            String currentChapter = null;
            JsonArray frontier = new JsonArray();

            for (Chapter chapter : file.getAllChapters()) {
                String chTitle = serverSafeTitle(chapter);
                for (Quest quest : chapter.getQuests()) {
                    if (quest.isOptional()) {
                        continue;
                    }
                    total++;
                    if (data.isCompleted(quest)) {
                        completed++;
                    } else {
                        if (currentChapter == null) {
                            currentChapter = chTitle;
                        }
                        if (frontier.size() < MAX_FRONTIER && data.canStartTasks(quest)) {
                            JsonObject qObj = new JsonObject();
                            qObj.addProperty("id", quest.getCodeString());
                            qObj.addProperty("chapter", chTitle);
                            qObj.addProperty("title", serverSafeTitle(quest));
                            frontier.add(qObj);
                        }
                    }
                }
            }

            if (total == 0) {
                return null;
            }
            if (currentChapter == null && !file.getAllChapters().isEmpty()) {
                currentChapter = serverSafeTitle(file.getAllChapters().get(file.getAllChapters().size() - 1));
            }

            JsonObject out = new JsonObject();
            out.addProperty("completed_count", completed);
            out.addProperty("total_count", total);
            if (currentChapter != null) {
                out.addProperty("current_chapter", currentChapter);
            }
            out.add("frontier", frontier);
            return out;
        } catch (Throwable t) {
            SkufAddon.LOGGER.warn("[Observer] FtbQuestsBridge failed: {}", t.toString());
            return null;
        }
    }
}
