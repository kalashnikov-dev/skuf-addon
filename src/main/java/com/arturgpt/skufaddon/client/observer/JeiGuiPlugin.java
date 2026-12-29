package com.arturgpt.skufaddon.client.observer;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.client.Minecraft;
import net.minecraft.client.gui.screens.Screen;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.world.item.ItemStack;
import net.minecraftforge.fluids.FluidStack;
import net.minecraftforge.registries.ForgeRegistries;

import com.google.gson.JsonObject;
import mezz.jei.api.IModPlugin;
import mezz.jei.api.JeiPlugin;
import mezz.jei.api.constants.VanillaTypes;
import mezz.jei.api.forge.ForgeTypes;
import mezz.jei.api.runtime.IBookmarkOverlay;
import mezz.jei.api.runtime.IIngredientFilter;
import mezz.jei.api.runtime.IIngredientListOverlay;
import mezz.jei.api.runtime.IJeiRuntime;
import mezz.jei.api.runtime.IRecipesGui;

import javax.annotation.Nullable;

/**
 * Опциональный клиентский мост к JEI (загружается только если мод JEI установлен).
 * Читает предмет под курсором в оверлее/рецептах JEI, открытый экран рецепта и строку поиска.
 */
@JeiPlugin
public final class JeiGuiPlugin implements IModPlugin {

    private static final ResourceLocation UID = SkufAddon.id("jei_gui_bridge");
    private static volatile IJeiRuntime runtime;

    @Override
    public ResourceLocation getPluginUid() {
        return UID;
    }

    @Override
    public void onRuntimeAvailable(IJeiRuntime jeiRuntime) {
        runtime = jeiRuntime;
    }

    @Override
    public void onRuntimeUnavailable() {
        runtime = null;
    }

    @Nullable
    static JsonObject captureJeiState() {
        IJeiRuntime rt = runtime;
        if (rt == null) {
            return null;
        }
        try {
            JsonObject out = new JsonObject();
            Minecraft mc = Minecraft.getInstance();
            Screen scr = mc != null ? mc.screen : null;
            if (scr != null && scr.getClass().getName().startsWith("mezz.jei.")) {
                out.addProperty("recipe_screen_open", true);
            }

            ItemStack hovered = findHoveredItem(rt);
            if (hovered != null && !hovered.isEmpty()) {
                JsonObject item = new JsonObject();
                ResourceLocation id = ForgeRegistries.ITEMS.getKey(hovered.getItem());
                if (id != null) {
                    item.addProperty("id", id.toString());
                }
                item.addProperty("name", hovered.getHoverName().getString());
                out.add("hovered_ingredient", item);
            } else {
                FluidStack hoveredFluid = findHoveredFluid(rt);
                if (hoveredFluid != null && !hoveredFluid.isEmpty()) {
                    JsonObject fluid = new JsonObject();
                    ResourceLocation id = ForgeRegistries.FLUIDS.getKey(hoveredFluid.getFluid());
                    if (id != null) {
                        fluid.addProperty("id", id.toString());
                    }
                    fluid.addProperty("name", hoveredFluid.getDisplayName().getString());
                    fluid.addProperty("kind", "fluid");
                    out.add("hovered_ingredient", fluid);
                }
            }

            IIngredientFilter filter = rt.getIngredientFilter();
            if (filter != null) {
                String q = filter.getFilterText();
                if (q != null && !q.isBlank()) {
                    String clean = q.trim();
                    if (clean.length() > 80) {
                        clean = clean.substring(0, 80);
                    }
                    out.addProperty("search_text", clean);
                }
            }
            return out.entrySet().isEmpty() ? null : out;
        } catch (Throwable ignored) {
            return null;
        }
    }

    @Nullable
    private static ItemStack findHoveredItem(IJeiRuntime rt) {
        IRecipesGui recipesGui = rt.getRecipesGui();
        if (recipesGui != null) {
            var opt = recipesGui.getIngredientUnderMouse(VanillaTypes.ITEM_STACK);
            if (opt != null && opt.isPresent() && !opt.get().isEmpty()) {
                return opt.get();
            }
        }
        IIngredientListOverlay listOverlay = rt.getIngredientListOverlay();
        if (listOverlay != null) {
            ItemStack st = listOverlay.getIngredientUnderMouse(VanillaTypes.ITEM_STACK);
            if (st != null && !st.isEmpty()) {
                return st;
            }
        }
        IBookmarkOverlay bookmarkOverlay = rt.getBookmarkOverlay();
        if (bookmarkOverlay != null) {
            ItemStack st = bookmarkOverlay.getIngredientUnderMouse(VanillaTypes.ITEM_STACK);
            if (st != null && !st.isEmpty()) {
                return st;
            }
        }
        return null;
    }

    @Nullable
    private static FluidStack findHoveredFluid(IJeiRuntime rt) {
        IRecipesGui recipesGui = rt.getRecipesGui();
        if (recipesGui != null) {
            var opt = recipesGui.getIngredientUnderMouse(ForgeTypes.FLUID_STACK);
            if (opt != null && opt.isPresent() && !opt.get().isEmpty()) {
                return opt.get();
            }
        }
        IIngredientListOverlay listOverlay = rt.getIngredientListOverlay();
        if (listOverlay != null) {
            FluidStack fl = listOverlay.getIngredientUnderMouse(ForgeTypes.FLUID_STACK);
            if (fl != null && !fl.isEmpty()) {
                return fl;
            }
        }
        IBookmarkOverlay bookmarkOverlay = rt.getBookmarkOverlay();
        if (bookmarkOverlay != null) {
            FluidStack fl = bookmarkOverlay.getIngredientUnderMouse(ForgeTypes.FLUID_STACK);
            if (fl != null && !fl.isEmpty()) {
                return fl;
            }
        }
        return null;
    }
}
