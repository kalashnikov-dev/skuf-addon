package com.arturgpt.skufaddon.client.observer;

import net.minecraftforge.fml.ModList;

import com.google.gson.JsonObject;

import javax.annotation.Nullable;

/** Безопасная прослойка для чтения JEI: никогда не грузит классы JEI при отсутствии мода. */
final class JeiGuiBridge {

    private JeiGuiBridge() {}

    @Nullable
    static JsonObject capture() {
        if (!ModList.get().isLoaded("jei")) {
            return null;
        }
        return JeiGuiPlugin.captureJeiState();
    }
}
