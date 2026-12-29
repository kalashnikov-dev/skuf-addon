package com.arturgpt.skufaddon.client.observer;

import net.minecraftforge.fml.ModList;

import com.google.gson.JsonObject;

import javax.annotation.Nullable;

/** Безопасная прослойка для чтения EMI: никогда не грузит классы EMI при отсутствии мода. */
final class EmiGuiBridge {

    private EmiGuiBridge() {}

    @Nullable
    static JsonObject capture() {
        if (!ModList.get().isLoaded("emi")) {
            return null;
        }
        return EmiGuiReader.captureEmiState();
    }
}
