package com.arturgpt.skufaddon.common.audit;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.common.machine.multiblock.endgame.Novokopiyskoe;

import com.gregtechceu.gtceu.api.GTValues;
import com.gregtechceu.gtceu.api.capability.recipe.FluidRecipeCapability;
import com.gregtechceu.gtceu.api.capability.recipe.ItemRecipeCapability;
import com.gregtechceu.gtceu.api.recipe.GTRecipe;
import com.gregtechceu.gtceu.api.recipe.RecipeHelper;
import com.gregtechceu.gtceu.api.recipe.ingredient.FluidIngredient;
import com.gregtechceu.gtceu.common.item.IntCircuitBehaviour;

import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.nbt.CompoundTag;
import net.minecraft.nbt.Tag;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.crafting.Ingredient;
import net.minecraft.world.item.crafting.Recipe;
import net.minecraft.world.item.crafting.RecipeManager;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;
import net.minecraftforge.registries.ForgeRegistries;

import dev.ftb.mods.ftblibrary.snbt.SNBT;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Full Steam -> UHV progression, recipe-conflict, and endgame-resource regression suite.
 */
@PrefixGameTestTemplate(false)
@GameTestHolder(SkufAddon.MOD_ID)
public final class FullProgressionAuditGameTest {

    private static final List<String> ALL_CHAPTERS = List.of(
            "steam", "lv", "mv", "hv", "sauna", "endgame", "luv", "zpm", "uv", "uhv");

    private static final Set<String> STEAM_TYPES = Set.of(
            "macerator", "alloy_smelter", "forge_hammer", "compressor", "extractor", "furnace");

    private static final Map<String, List<String>> MULTIBLOCK_REQS = Map.of(
            "skufization", List.of("skufizator"),
            "razbor_geympleya", List.of("razbor_geympleya", "block_broken_monitor"),
            "chelyabinsk_proval", List.of("chelyabinsk_proval", "casing_proval_concrete"),
            "sauna_egora", List.of("sauna_egora"),
            "memetic_collision", List.of("memetic_collider", "collision_casing", "ugar_focus_module"),
            "silence_field", List.of("singular_vtykatel", "silence_casing", "silence_lattice", "silence_projector"),
            "correct_manufacturing", List.of("correct_things_factory", "factory_casing", "heart_conduit",
                    "factory_truss", "casing_proval_concrete", "ural_heart_block"),
            "village_crossing", List.of("pgt_gate", "gate_section", "checkpoint_casing", "dusk_lantern"));

    private static final Map<String, String> SINGLEBLOCK_MACHINES = Map.of(
            "normis_filtration", "normis_filtration_machine",
            "cnc_machine", "cnc_machine",
            "pot_distillery", "pot_distillery",
            "vibe_stabilizer", "vibe_stabilizer");

    private FullProgressionAuditGameTest() {}

    @GameTest(template = "empty_5x5", timeoutTicks = 120)
    public static void fullSteamToUhvReachableFromOres(GameTestHelper helper) throws Exception {
        RecipeManager manager = helper.getLevel().getServer().getRecipeManager();
        var access = helper.getLevel().registryAccess();

        List<Recipe<?>> skufProducing = manager.getRecipes().stream()
                .filter(r -> producesSkuf(r, access))
                .toList();

        // Seed ONLY raw world-obtainable SkufOres — no crafted items, no quest rewards, no IV stock.
        Set<String> have = new HashSet<>(List.of(
                "skufit_ore", "deepslate_skufit_ore", "raw_skufit", "raw_skufit_block",
                "pokhuit_ore", "deepslate_pokhuit_ore", "raw_pokhuit", "raw_pokhuit_block",
                "chelyabinsk_shale_ore", "deepslate_chelyabinsk_shale_ore",
                "raw_chelyabinsk_shale", "raw_chelyabinsk_shale_block"));

        for (int tier = GTValues.ULV; tier <= GTValues.UHV; tier++) {
            int before;
            do {
                before = have.size();
                for (Recipe<?> r : skufProducing) {
                    if (!canRun(r, tier, have)) continue;
                    if (r instanceof GTRecipe gt) {
                        for (ItemStack st : RecipeHelper.getOutputItems(gt)) {
                            var key = ForgeRegistries.ITEMS.getKey(st.getItem());
                            if (key != null && key.getNamespace().equals(SkufAddon.MOD_ID)) {
                                have.add(key.getPath());
                            }
                        }
                        for (var fs : RecipeHelper.getOutputFluids(gt)) {
                            var key = ForgeRegistries.FLUIDS.getKey(fs.getFluid());
                            if (key != null && key.getNamespace().equals(SkufAddon.MOD_ID)) {
                                have.add("fluid:" + key.getPath());
                            }
                        }
                    } else {
                        ItemStack out = r.getResultItem(access);
                        if (!out.isEmpty()) {
                            var key = ForgeRegistries.ITEMS.getKey(out.getItem());
                            if (key != null && key.getNamespace().equals(SkufAddon.MOD_ID)) {
                                have.add(key.getPath());
                            }
                        }
                    }
                }
                // Non-recipe mechanics
                if (tier >= GTValues.EV && have.contains("sauna_egora")) {
                    have.add("fluid:warm_vibe_steam");
                }
                if (tier >= GTValues.LV && have.contains("capacitor")) {
                    have.add("burnt_capacitor");
                }
                if (tier >= GTValues.LV && have.contains("lv_normis_filtration_machine")) {
                    have.add("burnt_cable_debris");
                }
            } while (have.size() > before);
        }

        for (String chapter : ALL_CHAPTERS) {
            var stream = FullProgressionAuditGameTest.class
                    .getResourceAsStream("/skufaddon-book/" + chapter + ".snbt");
            if (stream == null) {
                helper.fail("Missing chapter resource: " + chapter);
                return;
            }
            try (var reader = new BufferedReader(new InputStreamReader(stream, StandardCharsets.UTF_8))) {
                var quests = SNBT.readLines(reader.lines().toList()).getList("quests", Tag.TAG_COMPOUND);
                for (Tag entry : quests) {
                    CompoundTag quest = (CompoundTag) entry;
                    for (Tag taskTag : quest.getList("tasks", Tag.TAG_COMPOUND)) {
                        CompoundTag t = (CompoundTag) taskTag;
                        String type = t.getString("type");
                        if (type.equals("advancement")) {
                            var id = ResourceLocation.parse(t.getString("advancement"));
                            if (helper.getLevel().getServer().getAdvancements().getAdvancement(id) == null) {
                                helper.fail("Missing advancement in " + chapter + ": " + id);
                                return;
                            }
                            continue;
                        }
                        if (!type.equals("item")) continue;
                        String itemStr = t.contains("item", Tag.TAG_COMPOUND) ?
                                t.getCompound("item").getString("id") : t.getString("item");
                        if (itemStr.equals("itemfilters:tag")) continue;
                        ResourceLocation rl = ResourceLocation.parse(itemStr);
                        if (!rl.getNamespace().equals(SkufAddon.MOD_ID)) continue;
                        String path = rl.getPath();
                        String checkKey = path.endsWith("_bucket") ?
                                "fluid:" + path.substring(0, path.length() - "_bucket".length()) : path;
                        if (!have.contains(checkKey)) {
                            helper.fail("Unreachable from ores in " + chapter + " (" +
                                    quest.getString("title") + "): " + checkKey);
                            return;
                        }
                    }
                }
            }
        }
        helper.succeed();
    }

    @GameTest(template = "empty_5x5", timeoutTicks = 80)
    public static void zeroSkufRecipeConflictsAndValidSlots(GameTestHelper helper) {
        RecipeManager manager = helper.getLevel().getServer().getRecipeManager();
        for (Recipe<?> r : manager.getRecipes()) {
            if (!(r instanceof GTRecipe gt) || !touchesSkuf(gt)) continue;
            if (gt.duration <= 0) {
                helper.fail("Non-positive duration: " + gt.getId());
                return;
            }
            var itemIn = gt.getInputContents(ItemRecipeCapability.CAP);
            var itemOut = gt.getOutputContents(ItemRecipeCapability.CAP);
            var fluidIn = gt.getInputContents(FluidRecipeCapability.CAP);
            var fluidOut = gt.getOutputContents(FluidRecipeCapability.CAP);
            if (itemIn.size() > gt.recipeType.getMaxInputs(ItemRecipeCapability.CAP) ||
                    itemOut.size() > gt.recipeType.getMaxOutputs(ItemRecipeCapability.CAP) ||
                    fluidIn.size() > gt.recipeType.getMaxInputs(FluidRecipeCapability.CAP) ||
                    fluidOut.size() > gt.recipeType.getMaxOutputs(FluidRecipeCapability.CAP)) {
                helper.fail("Slot overflow: " + gt.getId());
                return;
            }
            var probeItems = new java.util.ArrayList<Object>();
            var probeFluids = new java.util.ArrayList<Object>();
            for (var c : itemIn) {
                if (c.getContent() instanceof Ingredient ing) {
                    ItemStack[] items = ing.getItems();
                    if (items.length == 0) {
                        helper.fail("Empty item input: " + gt.getId());
                        return;
                    }
                    probeItems.add(items[0]);
                }
            }
            for (var c : fluidIn) {
                if (c.getContent() instanceof FluidIngredient fing) {
                    var stacks = fing.getStacks();
                    if (stacks.length == 0) {
                        helper.fail("Empty fluid input: " + gt.getId());
                        return;
                    }
                    probeFluids.add(stacks[0]);
                }
            }
            Map<com.gregtechceu.gtceu.api.capability.recipe.RecipeCapability<?>, List<Object>> probe = Map.of(
                    ItemRecipeCapability.CAP, probeItems,
                    FluidRecipeCapability.CAP, probeFluids);
            if (gt.recipeType.db().find(probe, c -> c.getId().equals(gt.getId())) == null) {
                helper.fail("Recipe not indexed in GT lookup DB: " + gt.getId());
                return;
            }
            GTRecipe first = gt.recipeType.db().find(probe, c -> true);
            if (first != null && !first.getId().equals(gt.getId())) {
                helper.fail("Recipe shadowed: " + gt.getId() + " shadowed by " + first.getId());
                return;
            }
        }
        helper.succeed();
    }

    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void novokopiyskoeRegionsAndAdvancementsValid(GameTestHelper helper) {
        for (int x = -3; x <= -1; x++) {
            for (int z = -6; z <= -4; z++) {
                String path = "/novokopiyskoe/r." + x + "." + z + ".mca.gz";
                try (var stream = Novokopiyskoe.class.getResourceAsStream(path)) {
                    if (stream == null) {
                        helper.fail("Missing Novokopiyskoe region resource: " + path);
                        return;
                    }
                } catch (Exception e) {
                    helper.fail("Failed reading " + path + ": " + e.getMessage());
                    return;
                }
            }
        }
        var advs = helper.getLevel().getServer().getAdvancements();
        for (String name : List.of(
                "vp_commission", "first_collision", "tower_link", "stable_minute",
                "factory_built", "factory_cycle", "factory_seal", "factory_mass",
                "gate_peace", "gate_open", "visit_pgt", "sunset")) {
            ResourceLocation id = SkufAddon.id(name);
            if (advs.getAdvancement(id) == null) {
                helper.fail("Missing registered advancement: " + id);
                return;
            }
        }
        helper.succeed();
    }

    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void lvSmolderingPukanHullYieldsOne(GameTestHelper helper) {
        RecipeManager manager = helper.getLevel().getServer().getRecipeManager();
        ResourceLocation id = new ResourceLocation("gtceu:assembler/craft_smoldering_pukan_hull_lv");
        Recipe<?> recipe = manager.byKey(id).orElse(null);
        if (!(recipe instanceof GTRecipe gt)) {
            helper.fail("Missing recipe: " + id);
            return;
        }
        List<ItemStack> outputs = RecipeHelper.getOutputItems(gt);
        if (outputs.size() != 1) {
            helper.fail("Expected 1 output stack for " + id + ", got " + outputs.size());
            return;
        }
        ItemStack out = outputs.get(0);
        ResourceLocation itemKey = ForgeRegistries.ITEMS.getKey(out.getItem());
        if (itemKey == null || !itemKey.equals(SkufAddon.id("lv_smoldering_pukan")) || out.getCount() != 1) {
            helper.fail("Expected 1x skufaddon:lv_smoldering_pukan, got " + out.getCount() + "x " + itemKey);
            return;
        }
        helper.succeed();
    }

    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void customBlocksHaveDropSelfLootTables(GameTestHelper helper) {
        var level = helper.getLevel();
        var lootData = level.getServer().getLootData();
        var checks = List.of(
                com.arturgpt.skufaddon.common.data.SkufBlocks.BROKEN_MONITOR_BLOCK.get(),
                com.arturgpt.skufaddon.common.data.SkufBlocks.CASING_PROVAL_CONCRETE.get());
        for (var block : checks) {
            ResourceLocation tableId = block.getLootTable();
            var table = lootData.getLootTable(tableId);
            if (table == net.minecraft.world.level.storage.loot.LootTable.EMPTY) {
                helper.fail("Missing loot table for " + tableId);
                return;
            }
            var params = new net.minecraft.world.level.storage.loot.LootParams.Builder(level)
                    .withParameter(net.minecraft.world.level.storage.loot.parameters.LootContextParams.ORIGIN,
                            net.minecraft.world.phys.Vec3
                                    .atCenterOf(helper.absolutePos(net.minecraft.core.BlockPos.ZERO)))
                    .withParameter(net.minecraft.world.level.storage.loot.parameters.LootContextParams.TOOL,
                            ItemStack.EMPTY);
            var drops = block.defaultBlockState().getDrops(params);
            if (drops.stream().noneMatch(s -> s.is(block.asItem()) && s.getCount() >= 1)) {
                helper.fail("Loot table " + tableId + " did not drop self; got " + drops);
                return;
            }
        }
        helper.succeed();
    }

    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void itemsBlocksTooltipsAndLangClean(GameTestHelper helper) throws Exception {
        var ru = loadLangJson("/assets/skufaddon/lang/ru_ru.json");
        var en = loadLangJson("/assets/skufaddon/lang/en_us.json");

        String ruDebug = ru.has("skufaddon.tilt.hidden_debug") ? ru.get("skufaddon.tilt.hidden_debug").getAsString() :
                "";
        String enDebug = en.has("skufaddon.tilt.hidden_debug") ? en.get("skufaddon.tilt.hidden_debug").getAsString() :
                "";
        if (ruDebug.contains("[debug]") || enDebug.contains("[debug]")) {
            helper.fail("hidden_debug still contains [debug]: ru='" + ruDebug + "' en='" + enDebug + "'");
            return;
        }
        for (String key : List.of("item.skufaddon.small_normie_dust_dust", "item.skufaddon.tiny_normie_dust_dust")) {
            if (!en.has(key)) {
                helper.fail("Missing EN lang key: " + key);
                return;
            }
        }

        // Verify all registered SkufItems and SkufBlocks produce >=1 tooltip line with valid RU/EN keys.
        var missingTooltips = new java.util.ArrayList<String>();
        var missingLang = new java.util.ArrayList<String>();
        for (var field : com.arturgpt.skufaddon.common.data.SkufItems.class.getFields()) {
            if (!com.tterrag.registrate.util.entry.ItemEntry.class.isAssignableFrom(field.getType())) continue;
            var entry = (com.tterrag.registrate.util.entry.ItemEntry<?>) field.get(null);
            if (entry == null) continue;
            var item = entry.get();
            var lines = new java.util.ArrayList<net.minecraft.network.chat.Component>();
            item.appendHoverText(new ItemStack(item), null, lines,
                    net.minecraft.world.item.TooltipFlag.Default.NORMAL);
            if (lines.isEmpty()) {
                missingTooltips.add("item:" + entry.getId().getPath());
            } else {
                collectMissingLangKeys(lines, ru, en, missingLang);
                if (entry.getId().getPath().equals("vp_synchronizer")) {
                    for (var c : lines) {
                        if (c.getContents() instanceof net.minecraft.network.chat.contents.TranslatableContents tc &&
                                tc.getKey().equals("skufaddon.end.controls")) {
                            helper.fail("VpSynchronizer tooltip still emits skufaddon.end.controls");
                            return;
                        }
                    }
                }
            }
        }
        for (var field : com.arturgpt.skufaddon.common.data.SkufBlocks.class.getFields()) {
            if (!com.tterrag.registrate.util.entry.BlockEntry.class.isAssignableFrom(field.getType())) continue;
            var entry = (com.tterrag.registrate.util.entry.BlockEntry<?>) field.get(null);
            if (entry == null) continue;
            var item = entry.get().asItem();
            var lines = new java.util.ArrayList<net.minecraft.network.chat.Component>();
            item.appendHoverText(new ItemStack(item), null, lines,
                    net.minecraft.world.item.TooltipFlag.Default.NORMAL);
            if (lines.isEmpty()) {
                missingTooltips.add("block:" + entry.getId().getPath());
            } else {
                collectMissingLangKeys(lines, ru, en, missingLang);
            }
        }
        // Check 4 early multiblocks have >=2 tooltip lines (lore + functional description)
        for (var def : List.of(
                com.arturgpt.skufaddon.common.data.SkufMultiblockMachines.SKUFIZATOR,
                com.arturgpt.skufaddon.common.data.SkufMultiblockMachines.SAUNA_EGORA,
                com.arturgpt.skufaddon.common.data.SkufMultiblockMachines.RAZBOR_GEYMPLAYA,
                com.arturgpt.skufaddon.common.data.SkufMultiblockMachines.CHELYABINSK_PROVAL)) {
            var lines = new java.util.ArrayList<net.minecraft.network.chat.Component>();
            def.getItem().appendHoverText(def.asStack(), null, lines,
                    net.minecraft.world.item.TooltipFlag.Default.NORMAL);
            // Note: GT multiblock tooltips are registered in def.getTooltipBuilder()
            var built = new java.util.ArrayList<net.minecraft.network.chat.Component>();
            if (def.getTooltipBuilder() != null) {
                def.getTooltipBuilder().accept(def.asStack(), built);
            }
            if (built.size() < 2) {
                missingTooltips.add("multiblock:" + def.getId().getPath() + "(" + built.size() + ")");
            } else {
                collectMissingLangKeys(built, ru, en, missingLang);
            }
        }
        if (!missingTooltips.isEmpty()) {
            helper.fail("Missing tooltips (" + missingTooltips.size() + "): " + missingTooltips);
            return;
        }
        if (!missingLang.isEmpty()) {
            helper.fail("Missing tooltip lang keys (" + missingLang.size() + "): " + missingLang);
            return;
        }
        helper.succeed();
    }

    private static com.google.gson.JsonObject loadLangJson(String path) throws Exception {
        try (var stream = FullProgressionAuditGameTest.class.getResourceAsStream(path)) {
            if (stream == null) throw new IllegalStateException("Missing lang resource: " + path);
            try (var reader = new InputStreamReader(stream, StandardCharsets.UTF_8)) {
                return com.google.gson.JsonParser.parseReader(reader).getAsJsonObject();
            }
        }
    }

    private static void collectMissingLangKeys(List<net.minecraft.network.chat.Component> lines,
                                               com.google.gson.JsonObject ru,
                                               com.google.gson.JsonObject en,
                                               List<String> out) {
        for (var c : lines) {
            if (c.getContents() instanceof net.minecraft.network.chat.contents.TranslatableContents tc) {
                String k = tc.getKey();
                if (!ru.has(k)) out.add("ru:" + k);
                if (!en.has(k)) out.add("en:" + k);
            }
        }
    }

    private static boolean producesSkuf(Recipe<?> r, net.minecraft.core.RegistryAccess access) {
        if (r instanceof GTRecipe gt) {
            for (ItemStack st : RecipeHelper.getOutputItems(gt)) {
                var key = ForgeRegistries.ITEMS.getKey(st.getItem());
                if (key != null && key.getNamespace().equals(SkufAddon.MOD_ID)) return true;
            }
            for (var fs : RecipeHelper.getOutputFluids(gt)) {
                var key = ForgeRegistries.FLUIDS.getKey(fs.getFluid());
                if (key != null && key.getNamespace().equals(SkufAddon.MOD_ID)) return true;
            }
            return false;
        }
        try {
            ItemStack out = r.getResultItem(access);
            if (!out.isEmpty()) {
                var key = ForgeRegistries.ITEMS.getKey(out.getItem());
                return key != null && key.getNamespace().equals(SkufAddon.MOD_ID);
            }
        } catch (Exception ignored) {}
        return false;
    }

    private static boolean touchesSkuf(GTRecipe gt) {
        if (gt.getId().getNamespace().equals(SkufAddon.MOD_ID)) return true;
        for (var c : gt.getInputContents(ItemRecipeCapability.CAP)) {
            if (c.getContent() instanceof Ingredient ing && Arrays.stream(ing.getItems()).anyMatch(
                    s -> ForgeRegistries.ITEMS.getKey(s.getItem()).getNamespace().equals(SkufAddon.MOD_ID)))
                return true;
        }
        for (var c : gt.getOutputContents(ItemRecipeCapability.CAP)) {
            if (c.getContent() instanceof Ingredient ing && Arrays.stream(ing.getItems()).anyMatch(
                    s -> ForgeRegistries.ITEMS.getKey(s.getItem()).getNamespace().equals(SkufAddon.MOD_ID)))
                return true;
        }
        for (var c : gt.getInputContents(FluidRecipeCapability.CAP)) {
            if (c.getContent() instanceof FluidIngredient fing && Arrays.stream(fing.getStacks()).anyMatch(
                    s -> ForgeRegistries.FLUIDS.getKey(s.getFluid()).getNamespace().equals(SkufAddon.MOD_ID)))
                return true;
        }
        for (var c : gt.getOutputContents(FluidRecipeCapability.CAP)) {
            if (c.getContent() instanceof FluidIngredient fing && Arrays.stream(fing.getStacks()).anyMatch(
                    s -> ForgeRegistries.FLUIDS.getKey(s.getFluid()).getNamespace().equals(SkufAddon.MOD_ID)))
                return true;
        }
        return false;
    }

    private static boolean canRun(Recipe<?> r, int tier, Set<String> have) {
        if (r instanceof GTRecipe gt) {
            long eut = gt.getInputEUt().getTotalEU();
            String type = gt.recipeType.registryName.getPath();
            int reqTier = (STEAM_TYPES.contains(type) && eut <= GTValues.V[GTValues.LV]) ?
                    GTValues.ULV : eutToTier(eut);
            if (reqTier > tier) return false;
            if (MULTIBLOCK_REQS.containsKey(type)) {
                if (!have.containsAll(MULTIBLOCK_REQS.get(type))) return false;
            } else if (SINGLEBLOCK_MACHINES.containsKey(type)) {
                String mname = SINGLEBLOCK_MACHINES.get(type);
                boolean ok = false;
                for (int t = Math.max(GTValues.LV, reqTier); t <= tier; t++) {
                    if (have.contains(GTValues.VN[t].toLowerCase(java.util.Locale.ROOT) + "_" + mname)) {
                        ok = true;
                        break;
                    }
                }
                if (!ok) return false;
            } else if (reqTier > GTValues.UV) {
                return false;
            }
            for (var c : gt.getInputContents(ItemRecipeCapability.CAP)) {
                if (!(c.getContent() instanceof Ingredient ing)) continue;
                ItemStack[] stacks = ing.getItems();
                if (stacks.length == 0) return false;
                if (IntCircuitBehaviour.isIntegratedCircuit(stacks[0])) continue;
                boolean anyNonSkuf = false;
                boolean anyHave = false;
                for (ItemStack st : stacks) {
                    var key = ForgeRegistries.ITEMS.getKey(st.getItem());
                    if (key == null) continue;
                    if (!key.getNamespace().equals(SkufAddon.MOD_ID)) {
                        anyNonSkuf = true;
                        break;
                    }
                    if (have.contains(key.getPath())) {
                        anyHave = true;
                        break;
                    }
                }
                if (!anyNonSkuf && !anyHave) return false;
            }
            for (var c : gt.getInputContents(FluidRecipeCapability.CAP)) {
                if (!(c.getContent() instanceof FluidIngredient fing)) continue;
                var stacks = fing.getStacks();
                if (stacks.length == 0) return false;
                boolean anyNonSkuf = false;
                boolean anyHave = false;
                for (var fs : stacks) {
                    var key = ForgeRegistries.FLUIDS.getKey(fs.getFluid());
                    if (key == null) continue;
                    if (!key.getNamespace().equals(SkufAddon.MOD_ID)) {
                        anyNonSkuf = true;
                        break;
                    }
                    if (have.contains("fluid:" + key.getPath())) {
                        anyHave = true;
                        break;
                    }
                }
                if (!anyNonSkuf && !anyHave) return false;
            }
            return true;
        }
        // Vanilla crafting/smelting
        for (Ingredient ing : r.getIngredients()) {
            if (ing.isEmpty()) continue;
            ItemStack[] stacks = ing.getItems();
            boolean ok = false;
            for (ItemStack st : stacks) {
                var key = ForgeRegistries.ITEMS.getKey(st.getItem());
                if (key == null) continue;
                if (!key.getNamespace().equals(SkufAddon.MOD_ID) || have.contains(key.getPath())) {
                    ok = true;
                    break;
                }
            }
            if (!ok) return false;
        }
        return true;
    }

    private static int eutToTier(long eut) {
        if (eut <= 0) return GTValues.ULV;
        for (int t = GTValues.ULV; t <= GTValues.UHV; t++) {
            if (eut <= GTValues.V[t]) return t;
        }
        return GTValues.UHV;
    }
}
