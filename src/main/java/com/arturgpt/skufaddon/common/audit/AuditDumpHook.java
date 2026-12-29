package com.arturgpt.skufaddon.common.audit;

import com.arturgpt.skufaddon.SkufAddon;

import com.gregtechceu.gtceu.api.capability.recipe.FluidRecipeCapability;
import com.gregtechceu.gtceu.api.capability.recipe.ItemRecipeCapability;
import com.gregtechceu.gtceu.api.capability.recipe.RecipeCapability;
import com.gregtechceu.gtceu.api.recipe.GTRecipe;
import com.gregtechceu.gtceu.api.recipe.content.Content;
import com.gregtechceu.gtceu.api.recipe.ingredient.FluidIngredient;
import com.gregtechceu.gtceu.api.recipe.ingredient.SizedIngredient;
import com.gregtechceu.gtceu.api.registry.GTRegistries;
import com.gregtechceu.gtceu.common.item.IntCircuitBehaviour;

import net.minecraft.resources.ResourceLocation;
import net.minecraft.server.MinecraftServer;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.crafting.Ingredient;
import net.minecraft.world.item.crafting.Recipe;
import net.minecraftforge.common.MinecraftForge;
import net.minecraftforge.event.server.ServerStartedEvent;
import net.minecraftforge.fluids.FluidStack;
import net.minecraftforge.fml.ModList;
import net.minecraftforge.registries.ForgeRegistries;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.google.gson.JsonArray;
import com.google.gson.JsonObject;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Passive, read-only audit dump hook.
 * Activated ONLY when JVM property {@code -Dskufaddon.dumpAudit=
 * 
<dir>
 * } is set.
 * Optionally halts server after dump if {@code -Dskufaddon.dumpAuditExit=true}.
 */
public final class AuditDumpHook {

    private static final Gson GSON = new GsonBuilder().setPrettyPrinting().disableHtmlEscaping().create();

    private AuditDumpHook() {}

    public static void register() {
        MinecraftForge.EVENT_BUS.addListener(AuditDumpHook::onServerStarted);
    }

    private static void onServerStarted(ServerStartedEvent event) {
        String outDirStr = System.getProperty("skufaddon.dumpAudit");
        if (outDirStr == null || outDirStr.isBlank()) {
            return;
        }
        Path outDir = Path.of(outDirStr.trim());
        MinecraftServer server = event.getServer();
        try {
            Files.createDirectories(outDir);
            dumpAll(server, outDir);
            SkufAddon.LOGGER.info("AuditDumpHook wrote audit dump to {}", outDir.toAbsolutePath());
        } catch (Exception e) {
            SkufAddon.LOGGER.error("AuditDumpHook failed writing dump to {}", outDir, e);
        }
        if ("true".equalsIgnoreCase(System.getProperty("skufaddon.dumpAuditExit"))) {
            server.halt(false);
        }
    }

    private static void dumpAll(MinecraftServer server, Path outDir) throws IOException {
        JsonArray recipesArr = new JsonArray();
        JsonArray slotOverflows = new JsonArray();
        JsonArray notIndexed = new JsonArray();
        JsonArray emptyIngredients = new JsonArray();
        JsonArray nonPositiveDuration = new JsonArray();
        JsonArray lookupShadowing = new JsonArray();

        int totalRecipes = 0;
        int gtRecipes = 0;
        int skufTouching = 0;

        for (Recipe<?> recipe : server.getRecipeManager().getRecipes()) {
            totalRecipes++;
            ResourceLocation recipeId = recipe.getId();
            if (recipe instanceof GTRecipe gt) {
                gtRecipes++;
                JsonObject obj = serializeGtRecipe(gt, slotOverflows, notIndexed, emptyIngredients,
                        nonPositiveDuration, lookupShadowing);
                recipesArr.add(obj);
                if (touchesSkuf(obj)) {
                    skufTouching++;
                }
            } else {
                JsonObject obj = serializeVanillaRecipe(server, recipe, recipeId);
                recipesArr.add(obj);
                if (touchesSkuf(obj)) {
                    skufTouching++;
                }
            }
        }

        JsonObject conflicts = new JsonObject();
        conflicts.add("slot_overflows", slotOverflows);
        conflicts.add("not_indexed", notIndexed);
        conflicts.add("empty_ingredients", emptyIngredients);
        conflicts.add("non_positive_duration", nonPositiveDuration);
        conflicts.add("lookup_shadowing", lookupShadowing);

        JsonObject registries = serializeRegistries(server);

        JsonObject meta = new JsonObject();
        meta.addProperty("timestamp", Instant.now().toString());
        meta.addProperty("total_recipes", totalRecipes);
        meta.addProperty("gt_recipes", gtRecipes);
        meta.addProperty("skuf_touching_recipes", skufTouching);
        meta.addProperty("mod_count", ModList.get().getMods().size());
        meta.addProperty("slot_overflow_count", slotOverflows.size());
        meta.addProperty("not_indexed_count", notIndexed.size());
        meta.addProperty("empty_ingredient_count", emptyIngredients.size());
        meta.addProperty("non_positive_duration_count", nonPositiveDuration.size());
        meta.addProperty("lookup_shadowing_count", lookupShadowing.size());

        writeJson(outDir.resolve("recipes.json"), recipesArr);
        writeJson(outDir.resolve("gt_conflicts.json"), conflicts);
        writeJson(outDir.resolve("registries.json"), registries);
        writeJson(outDir.resolve("meta.json"), meta);
    }

    private static JsonObject serializeGtRecipe(
                                                GTRecipe gt,
                                                JsonArray slotOverflows,
                                                JsonArray notIndexed,
                                                JsonArray emptyIngredients,
                                                JsonArray nonPositiveDuration,
                                                JsonArray lookupShadowing) {
        String id = gt.getId().toString();
        String typeName = String.valueOf(gt.recipeType.registryName);
        JsonObject obj = new JsonObject();
        obj.addProperty("id", id);
        obj.addProperty("kind", "gtceu");
        obj.addProperty("recipeType", typeName);
        obj.addProperty("eu_t", gt.getInputEUt().getTotalEU());
        obj.addProperty("output_eu_t", gt.getOutputEUt().getTotalEU());
        obj.addProperty("duration", gt.duration);

        int maxItemIn = gt.recipeType.getMaxInputs(ItemRecipeCapability.CAP);
        int maxItemOut = gt.recipeType.getMaxOutputs(ItemRecipeCapability.CAP);
        int maxFluidIn = gt.recipeType.getMaxInputs(FluidRecipeCapability.CAP);
        int maxFluidOut = gt.recipeType.getMaxOutputs(FluidRecipeCapability.CAP);
        obj.addProperty("max_item_in", maxItemIn);
        obj.addProperty("max_item_out", maxItemOut);
        obj.addProperty("max_fluid_in", maxFluidIn);
        obj.addProperty("max_fluid_out", maxFluidOut);

        List<Content> itemInContents = gt.getInputContents(ItemRecipeCapability.CAP);
        List<Content> itemOutContents = gt.getOutputContents(ItemRecipeCapability.CAP);
        List<Content> fluidInContents = gt.getInputContents(FluidRecipeCapability.CAP);
        List<Content> fluidOutContents = gt.getOutputContents(FluidRecipeCapability.CAP);

        boolean hasEmpty = false;
        Integer circuit = null;
        List<Object> probeItems = new ArrayList<>();
        List<Object> probeFluids = new ArrayList<>();

        JsonArray inputsItem = new JsonArray();
        for (Content c : itemInContents) {
            JsonObject entry = serializeItemContent(c);
            if (entry.getAsJsonArray("alternatives").isEmpty()) {
                hasEmpty = true;
                addEmpty(emptyIngredients, id, typeName, "input_item");
            } else if (c.getContent() instanceof Ingredient ing) {
                ItemStack[] stacks = ing.getItems();
                if (stacks.length > 0) {
                    probeItems.add(stacks[0]);
                }
            }
            if (entry.get("isCircuit").getAsBoolean() && circuit == null && entry.has("circuitConfig")) {
                circuit = entry.get("circuitConfig").getAsInt();
            }
            inputsItem.add(entry);
        }

        JsonArray outputsItem = new JsonArray();
        for (Content c : itemOutContents) {
            JsonObject entry = serializeItemContent(c);
            if (entry.getAsJsonArray("alternatives").isEmpty()) {
                hasEmpty = true;
                addEmpty(emptyIngredients, id, typeName, "output_item");
            }
            outputsItem.add(entry);
        }

        JsonArray inputsFluid = new JsonArray();
        for (Content c : fluidInContents) {
            JsonObject entry = serializeFluidContent(c);
            if (entry.getAsJsonArray("alternatives").isEmpty()) {
                hasEmpty = true;
                addEmpty(emptyIngredients, id, typeName, "input_fluid");
            } else if (c.getContent() instanceof FluidIngredient fing) {
                FluidStack[] stacks = fing.getStacks();
                if (stacks.length > 0) {
                    probeFluids.add(stacks[0]);
                }
            }
            inputsFluid.add(entry);
        }

        JsonArray outputsFluid = new JsonArray();
        for (Content c : fluidOutContents) {
            JsonObject entry = serializeFluidContent(c);
            if (entry.getAsJsonArray("alternatives").isEmpty()) {
                hasEmpty = true;
                addEmpty(emptyIngredients, id, typeName, "output_fluid");
            }
            outputsFluid.add(entry);
        }

        if (circuit != null) {
            obj.addProperty("circuit", circuit);
        }
        obj.add("inputs_item", inputsItem);
        obj.add("outputs_item", outputsItem);
        obj.add("inputs_fluid", inputsFluid);
        obj.add("outputs_fluid", outputsFluid);

        JsonArray condArr = new JsonArray();
        if (gt.conditions != null) {
            for (var cond : gt.conditions) {
                condArr.add(cond.getClass().getSimpleName());
            }
        }
        obj.add("conditions", condArr);

        if (itemInContents.size() > maxItemIn || itemOutContents.size() > maxItemOut ||
                fluidInContents.size() > maxFluidIn || fluidOutContents.size() > maxFluidOut) {
            JsonObject ov = new JsonObject();
            ov.addProperty("id", id);
            ov.addProperty("recipeType", typeName);
            ov.addProperty("itemIn", itemInContents.size());
            ov.addProperty("maxItemIn", maxItemIn);
            ov.addProperty("itemOut", itemOutContents.size());
            ov.addProperty("maxItemOut", maxItemOut);
            ov.addProperty("fluidIn", fluidInContents.size());
            ov.addProperty("maxFluidIn", maxFluidIn);
            ov.addProperty("fluidOut", fluidOutContents.size());
            ov.addProperty("maxFluidOut", maxFluidOut);
            slotOverflows.add(ov);
        }

        if (gt.duration <= 0) {
            JsonObject np = new JsonObject();
            np.addProperty("id", id);
            np.addProperty("recipeType", typeName);
            np.addProperty("duration", gt.duration);
            nonPositiveDuration.add(np);
        }

        boolean indexed = false;
        if (hasEmpty) {
            obj.addProperty("empty_ingredient", true);
        } else {
            try {
                Map<RecipeCapability<?>, List<Object>> probe = Map.of(
                        ItemRecipeCapability.CAP, probeItems,
                        FluidRecipeCapability.CAP, probeFluids);
                GTRecipe self = gt.recipeType.db().find(probe, c -> c.getId().equals(gt.getId()));
                indexed = self != null;
                if (!indexed) {
                    JsonObject ni = new JsonObject();
                    ni.addProperty("id", id);
                    ni.addProperty("recipeType", typeName);
                    notIndexed.add(ni);
                }
                GTRecipe first = gt.recipeType.db().find(probe, c -> true);
                if (first != null && !first.getId().equals(gt.getId())) {
                    JsonObject sh = new JsonObject();
                    sh.addProperty("recipe", id);
                    sh.addProperty("shadowed_by", first.getId().toString());
                    sh.addProperty("recipe_type", typeName);
                    if (circuit != null) {
                        sh.addProperty("recipe_circuit", circuit);
                    }
                    Integer winnerCircuit = detectCircuit(first);
                    if (winnerCircuit != null) {
                        sh.addProperty("winner_circuit", winnerCircuit);
                    }
                    lookupShadowing.add(sh);
                }
            } catch (Exception e) {
                obj.addProperty("db_probe_error", e.getClass().getSimpleName() + ": " + e.getMessage());
            }
        }
        obj.addProperty("indexed_in_db", indexed);
        return obj;
    }

    private static Integer detectCircuit(GTRecipe gt) {
        for (Content c : gt.getInputContents(ItemRecipeCapability.CAP)) {
            if (c.getContent() instanceof Ingredient ing) {
                for (ItemStack st : ing.getItems()) {
                    if (IntCircuitBehaviour.isIntegratedCircuit(st)) {
                        return IntCircuitBehaviour.getCircuitConfiguration(st);
                    }
                }
            }
        }
        return null;
    }

    private static JsonObject serializeItemContent(Content c) {
        JsonObject entry = new JsonObject();
        JsonArray alts = new JsonArray();
        int count = 1;
        boolean isCircuit = false;
        Integer circuitConfig = null;
        if (c.getContent() instanceof Ingredient ing) {
            if (ing instanceof SizedIngredient sized) {
                count = sized.getAmount();
            }
            Set<String> seen = new LinkedHashSet<>();
            for (ItemStack st : ing.getItems()) {
                if (st.isEmpty()) continue;
                ResourceLocation key = ForgeRegistries.ITEMS.getKey(st.getItem());
                if (key != null) {
                    seen.add(key.toString());
                }
                if (IntCircuitBehaviour.isIntegratedCircuit(st)) {
                    isCircuit = true;
                    circuitConfig = IntCircuitBehaviour.getCircuitConfiguration(st);
                }
            }
            for (String s : seen) {
                alts.add(s);
            }
        }
        entry.add("alternatives", alts);
        entry.addProperty("count", count);
        entry.addProperty("chance", c.chance);
        entry.addProperty("maxChance", c.maxChance);
        entry.addProperty("isCircuit", isCircuit);
        if (circuitConfig != null) {
            entry.addProperty("circuitConfig", circuitConfig);
        }
        return entry;
    }

    private static JsonObject serializeFluidContent(Content c) {
        JsonObject entry = new JsonObject();
        JsonArray alts = new JsonArray();
        long amount = 0;
        if (c.getContent() instanceof FluidIngredient fing) {
            amount = fing.getAmount();
            Set<String> seen = new LinkedHashSet<>();
            for (FluidStack st : fing.getStacks()) {
                if (st.isEmpty()) continue;
                ResourceLocation key = ForgeRegistries.FLUIDS.getKey(st.getFluid());
                if (key != null) {
                    seen.add(key.toString());
                }
            }
            for (String s : seen) {
                alts.add(s);
            }
        }
        entry.add("alternatives", alts);
        entry.addProperty("amount", amount);
        entry.addProperty("chance", c.chance);
        entry.addProperty("maxChance", c.maxChance);
        return entry;
    }

    private static JsonObject serializeVanillaRecipe(MinecraftServer server, Recipe<?> recipe,
                                                     ResourceLocation recipeId) {
        JsonObject obj = new JsonObject();
        obj.addProperty("id", recipeId.toString());
        obj.addProperty("kind", "vanilla");
        ResourceLocation typeKey = ForgeRegistries.RECIPE_TYPES.getKey(recipe.getType());
        obj.addProperty("recipeType", typeKey != null ? typeKey.toString() : "unknown");
        ResourceLocation serKey = ForgeRegistries.RECIPE_SERIALIZERS.getKey(recipe.getSerializer());
        obj.addProperty("serializer", serKey != null ? serKey.toString() : "unknown");

        JsonArray inputs = new JsonArray();
        for (Ingredient ing : recipe.getIngredients()) {
            if (ing.isEmpty()) continue;
            JsonObject entry = new JsonObject();
            JsonArray alts = new JsonArray();
            Set<String> seen = new LinkedHashSet<>();
            for (ItemStack st : ing.getItems()) {
                if (st.isEmpty()) continue;
                ResourceLocation key = ForgeRegistries.ITEMS.getKey(st.getItem());
                if (key != null) seen.add(key.toString());
            }
            for (String s : seen) alts.add(s);
            entry.add("alternatives", alts);
            entry.addProperty("count", 1);
            entry.addProperty("chance", 1);
            entry.addProperty("maxChance", 1);
            entry.addProperty("isCircuit", false);
            inputs.add(entry);
        }
        obj.add("inputs_item", inputs);

        JsonArray outputs = new JsonArray();
        try {
            ItemStack out = recipe.getResultItem(server.registryAccess());
            if (out != null && !out.isEmpty()) {
                ResourceLocation outKey = ForgeRegistries.ITEMS.getKey(out.getItem());
                if (outKey != null) {
                    JsonObject entry = new JsonObject();
                    JsonArray alts = new JsonArray();
                    alts.add(outKey.toString());
                    entry.add("alternatives", alts);
                    entry.addProperty("count", out.getCount());
                    entry.addProperty("chance", 1);
                    entry.addProperty("maxChance", 1);
                    entry.addProperty("isCircuit", false);
                    outputs.add(entry);
                }
            }
        } catch (Exception ignored) {
            // Special dynamic recipes may throw without a crafting container
        }
        obj.add("outputs_item", outputs);
        obj.add("inputs_fluid", new JsonArray());
        obj.add("outputs_fluid", new JsonArray());
        return obj;
    }

    private static boolean touchesSkuf(JsonObject obj) {
        if (obj.get("id").getAsString().contains("skufaddon")) return true;
        for (String field : List.of("inputs_item", "outputs_item", "inputs_fluid", "outputs_fluid")) {
            if (!obj.has(field)) continue;
            for (var el : obj.getAsJsonArray(field)) {
                for (var alt : el.getAsJsonObject().getAsJsonArray("alternatives")) {
                    if (alt.getAsString().startsWith("skufaddon:")) return true;
                }
            }
        }
        return false;
    }

    private static void addEmpty(JsonArray arr, String id, String typeName, String slot) {
        JsonObject o = new JsonObject();
        o.addProperty("id", id);
        o.addProperty("recipeType", typeName);
        o.addProperty("slot", slot);
        arr.add(o);
    }

    private static JsonObject serializeRegistries(MinecraftServer server) {
        JsonObject root = new JsonObject();

        JsonArray skufItems = new JsonArray();
        for (var entry : ForgeRegistries.ITEMS.getEntries()) {
            if (entry.getKey().location().getNamespace().equals(SkufAddon.MOD_ID)) {
                skufItems.add(entry.getKey().location().toString());
            }
        }
        root.add("skuf_items", skufItems);

        JsonArray skufBlocks = new JsonArray();
        for (var entry : ForgeRegistries.BLOCKS.getEntries()) {
            if (entry.getKey().location().getNamespace().equals(SkufAddon.MOD_ID)) {
                skufBlocks.add(entry.getKey().location().toString());
            }
        }
        root.add("skuf_blocks", skufBlocks);

        JsonArray skufFluids = new JsonArray();
        for (var entry : ForgeRegistries.FLUIDS.getEntries()) {
            ResourceLocation key = entry.getKey().location();
            if (key.getNamespace().equals(SkufAddon.MOD_ID)) {
                JsonObject f = new JsonObject();
                f.addProperty("id", key.toString());
                f.addProperty("isSource", entry.getValue().isSource(entry.getValue().defaultFluidState()));
                skufFluids.add(f);
            }
        }
        root.add("skuf_fluids", skufFluids);

        JsonArray advancements = new JsonArray();
        for (var adv : server.getAdvancements().getAllAdvancements()) {
            if (adv.getId().getNamespace().equals(SkufAddon.MOD_ID)) {
                advancements.add(adv.getId().toString());
            }
        }
        root.add("skuf_advancements", advancements);

        JsonArray recipeTypes = new JsonArray();
        for (var rt : GTRegistries.RECIPE_TYPES.values()) {
            JsonObject o = new JsonObject();
            o.addProperty("id", String.valueOf(rt.registryName));
            o.addProperty("maxItemIn", rt.getMaxInputs(ItemRecipeCapability.CAP));
            o.addProperty("maxItemOut", rt.getMaxOutputs(ItemRecipeCapability.CAP));
            o.addProperty("maxFluidIn", rt.getMaxInputs(FluidRecipeCapability.CAP));
            o.addProperty("maxFluidOut", rt.getMaxOutputs(FluidRecipeCapability.CAP));
            recipeTypes.add(o);
        }
        root.add("gt_recipe_types", recipeTypes);

        JsonArray mods = new JsonArray();
        for (var mod : ModList.get().getMods()) {
            JsonObject m = new JsonObject();
            m.addProperty("modId", mod.getModId());
            m.addProperty("version", mod.getVersion().toString());
            mods.add(m);
        }
        root.add("loaded_mods", mods);

        return root;
    }

    private static void writeJson(Path path, Object data) throws IOException {
        Files.writeString(path, GSON.toJson(data), StandardCharsets.UTF_8);
    }
}
