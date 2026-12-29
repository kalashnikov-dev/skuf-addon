package com.arturgpt.skufaddon.client.observer;

import net.minecraft.client.Minecraft;
import net.minecraft.client.gui.screens.Screen;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.world.level.material.Fluid;

import com.google.gson.JsonObject;
import dev.emi.emi.api.EmiApi;
import dev.emi.emi.api.stack.EmiStack;
import dev.emi.emi.api.stack.EmiStackInteraction;

import java.util.List;

import javax.annotation.Nullable;

/**
 * Опциональный клиентский читатель EMI (загружается только если мод EMI установлен).
 * Читает предмет/жидкость под курсором в оверлее или экране рецептов EMI, признак экрана рецепта и строку поиска.
 */
final class EmiGuiReader {

    private EmiGuiReader() {}

    @Nullable
    static JsonObject captureEmiState() {
        try {
            JsonObject out = new JsonObject();
            Minecraft mc = Minecraft.getInstance();
            Screen scr = mc != null ? mc.screen : null;
            if (scr != null && scr.getClass().getName().startsWith("dev.emi.emi.screen.")) {
                out.addProperty("recipe_screen_open", true);
            }

            try {
                EmiStackInteraction inter = EmiApi.getHoveredStack(false);
                if (inter != null && !inter.isEmpty() && inter.getStack() != null && !inter.getStack().isEmpty()) {
                    List<EmiStack> stacks = inter.getStack().getEmiStacks();
                    if (stacks != null) {
                        for (EmiStack st : stacks) {
                            if (st == null || st.isEmpty()) {
                                continue;
                            }
                            JsonObject hov = new JsonObject();
                            ResourceLocation id = st.getId();
                            if (id != null) {
                                hov.addProperty("id", id.toString());
                            }
                            if (st.getName() != null) {
                                String name = st.getName().getString().trim();
                                if (!name.isEmpty()) {
                                    hov.addProperty("name", name);
                                }
                            }
                            if (st.getKeyOfType(Fluid.class) != null) {
                                hov.addProperty("kind", "fluid");
                            }
                            if (!hov.entrySet().isEmpty()) {
                                out.add("hovered_ingredient", hov);
                                break;
                            }
                        }
                    }
                }
            } catch (Throwable ignored) {}

            try {
                String q = EmiApi.getSearchText();
                if (q != null && !q.isBlank()) {
                    String clean = q.trim();
                    if (clean.length() > 80) {
                        clean = clean.substring(0, 80);
                    }
                    out.addProperty("search_text", clean);
                }
            } catch (Throwable ignored) {}

            return out.entrySet().isEmpty() ? null : out;
        } catch (Throwable ignored) {
            return null;
        }
    }
}
