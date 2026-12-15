package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.server.level.ServerPlayer;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import dev.ftb.mods.ftbquests.quest.Chapter;
import dev.ftb.mods.ftbquests.quest.Quest;
import dev.ftb.mods.ftbquests.quest.ServerQuestFile;
import dev.ftb.mods.ftbquests.quest.TeamData;

/**
 * Изолированный мост к FTB Quests (вызывается ТОЛЬКО при ModList.get().isLoaded("ftbquests")).
 * Читает реальный прогресс команды игрока и вычисляет открытые прямо сейчас frontier-квесты.
 */
final class FtbQuestsBridge {

    private static final int MAX_FRONTIER = 4;

    private FtbQuestsBridge() {}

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
                String chTitle = chapter.getTitle().getString();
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
                            qObj.addProperty("title", quest.getTitle().getString());
                            frontier.add(qObj);
                        }
                    }
                }
            }

            if (total == 0) {
                return null;
            }
            if (currentChapter == null && !file.getAllChapters().isEmpty()) {
                currentChapter = file.getAllChapters().get(file.getAllChapters().size() - 1).getTitle().getString();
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
