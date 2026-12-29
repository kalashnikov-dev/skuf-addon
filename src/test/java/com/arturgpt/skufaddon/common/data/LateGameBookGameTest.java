package com.arturgpt.skufaddon.common.data;

import com.arturgpt.skufaddon.SkufAddon;

import com.gregtechceu.gtceu.api.GTValues;
import com.gregtechceu.gtceu.api.capability.recipe.FluidRecipeCapability;
import com.gregtechceu.gtceu.api.capability.recipe.ItemRecipeCapability;
import com.gregtechceu.gtceu.api.recipe.GTRecipe;
import com.gregtechceu.gtceu.api.recipe.RecipeHelper;
import com.gregtechceu.gtceu.utils.GTUtil;

import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.nbt.CompoundTag;
import net.minecraft.nbt.Tag;
import net.minecraft.resources.ResourceLocation;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;
import net.minecraftforge.registries.ForgeRegistries;

import dev.ftb.mods.ftblibrary.snbt.SNBT;
import dev.ftb.mods.ftbquests.quest.Chapter;
import dev.ftb.mods.ftbquests.quest.Quest;
import dev.ftb.mods.ftbquests.quest.ServerQuestFile;
import dev.ftb.mods.ftbquests.quest.task.ItemTask;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;

@PrefixGameTestTemplate(false)
@GameTestHolder(SkufAddon.MOD_ID)
public final class LateGameBookGameTest {

    private LateGameBookGameTest() {}

    // Supply earlier Skuf resources and stock GT components. No quest rewards or UHV GT assembler.
    @GameTest(template = "empty_5x5", timeoutTicks = 80)
    public static void lateQuestsReachable(GameTestHelper helper) throws Exception {
        for (var chapter : List.of("steam", "lv", "mv", "hv", "sauna", "endgame"))
            checkChapter(helper, chapter, null);
        var recipes = helper.getLevel().getServer().getRecipeManager().getRecipes().stream()
                .filter(GTRecipe.class::isInstance).map(GTRecipe.class::cast)
                .filter(r -> isWorkshopRecipe(r.getId().getPath())).toList();
        checkRoute(helper, recipes, "");
        for (String omitted : List.of("memetic_collision", "silence_field", "correct_manufacturing"))
            checkRoute(helper, recipes, omitted);
        helper.succeed();
    }

    private static void checkRoute(GameTestHelper helper, List<GTRecipe> recipes, String omitted) throws Exception {
        var stock = new HashSet<>(List.of("arturian_mainframe", "normie_dust_dust", "cnc_cutter", "skufit_frame",
                "correct_matter_microcapsule", "correct_matter_gem", "coolant_of_denial", "demo", "ugar_gas",
                "casing_pohuit_reinforced", "stabilized_vibe", "technical_tears", "myposhko_script", "absolute_pohuit",
                "normis_singularity", "slag_ignore_dust", "warm_vibe_steam", "padik_noble_gas", "dodik_circuit_3",
                "honest_steel_plate", "charred_developer_circuit", "zhizhnyak_loss", "pokhuit_frame",
                "casing_proval_concrete", "ural_isotope_dust", "pravilnaya_vesh"));
        for (int tier = GTValues.LuV; tier <= GTValues.UHV; tier++) {
            int before;
            do {
                before = stock.size();
                for (var recipe : recipes) {
                    if (recipe.getId().getPath().startsWith(omitted + "/") || !canRun(recipe, tier, stock)) continue;
                    RecipeHelper.getOutputItems(recipe)
                            .forEach(stack -> stock.add(ForgeRegistries.ITEMS.getKey(stack.getItem()).getPath()));
                    RecipeHelper.getOutputFluids(recipe)
                            .forEach(stack -> stock.add(ForgeRegistries.FLUIDS.getKey(stack.getFluid()).getPath()));
                }
            } while (stock.size() > before);
            if (!omitted.isEmpty()) continue;
            String chapter = GTValues.VN[tier].toLowerCase(Locale.ROOT);
            checkChapter(helper, chapter, stock);
            // Structure parts need to be reachable even if a quest only checks a formation event.
            var structural = switch (tier) {
                case GTValues.LuV -> List.of("collision_casing", "ugar_focus_module");
                case GTValues.ZPM -> List.of("silence_casing", "silence_lattice", "silence_projector");
                case GTValues.UV -> List.of("factory_casing", "heart_conduit", "factory_truss");
                default -> List.of("checkpoint_casing", "dusk_lantern");
            };
            for (var id : structural) if (!stock.contains(id)) helper.fail("Unavailable casing " + id);
            if (tier == GTValues.UV && !stock.contains("ural_heart_block"))
                helper.fail("No suspended heart before UHV");
            if (tier == GTValues.UHV && !stock.containsAll(List.of("pgt_gate", "gate_section",
                    "derevenskiy_pokoy_singularity", "village_silence", "stabilized_vibe")))
                helper.fail("Missing gate activation ingredient");
        }
        if (!omitted.isEmpty() && (stock.contains("pgt_gate") || stock.contains("derevenskiy_pokoy_singularity")))
            helper.fail("Finale available without " + omitted);
    }

    private static boolean isWorkshopRecipe(String path) {
        return path.startsWith("silence_field/tower_") || path.startsWith("correct_manufacturing/plant_") ||
                path.startsWith("assembler/craft_") && path.matches(
                        "assembler/craft_(smoldering_pukan_hull|normis_filtration_machine|cnc_machine|pot_distillery|vibe_stabilizer)_(luv|zpm|uv|uhv)") ||
                path.contains("/late_") && !path.startsWith("large_chemical_reactor/") ||
                path.equals("autoclave/compress_vibe_singularity") || path.equals("assembler/craft_factory_order_core");
    }

    private static boolean canRun(GTRecipe recipe, int tier, Set<String> stock) {
        int voltage = GTUtil.getTierByVoltage(recipe.getInputEUt().getTotalEU());
        if (voltage > tier) return false;
        String type = recipe.getId().getPath().split("/")[0];
        String machine = switch (type) {
            case "normis_filtration" -> "normis_filtration_machine";
            case "cnc_machine", "vibe_stabilizer", "pot_distillery" -> type;
            default -> null;
        };
        if (type.equals("silence_field") && !stock.containsAll(List.of("singular_vtykatel", "silence_projector",
                "silence_casing", "silence_lattice")))
            return false;
        if (type.equals("correct_manufacturing") && !stock.containsAll(List.of("correct_things_factory",
                "factory_truss", "factory_casing", "heart_conduit", "ural_heart_block")))
            return false;
        if (type.equals("memetic_collision") &&
                !stock.containsAll(List.of("memetic_collider", "ugar_focus_module", "collision_casing")))
            return false;
        if (machine == null && voltage > GTValues.UV) return false;
        if (machine != null && !stock.contains(GTValues.VN[voltage].toLowerCase(Locale.ROOT) + "_" + machine)) {
            return false;
        }
        for (var input : recipe.getInputContents(ItemRecipeCapability.CAP)) {
            if (Arrays.stream(ItemRecipeCapability.CAP.of(input.getContent()).getItems())
                    .noneMatch(stack -> available(ForgeRegistries.ITEMS.getKey(stack.getItem()), stock)))
                return false;
        }
        for (var input : recipe.getInputContents(FluidRecipeCapability.CAP)) {
            if (Arrays.stream(FluidRecipeCapability.CAP.of(input.getContent()).getStacks())
                    .noneMatch(stack -> available(ForgeRegistries.FLUIDS.getKey(stack.getFluid()), stock)))
                return false;
        }
        return true;
    }

    private static boolean available(ResourceLocation id, Set<String> stock) {
        return !id.getNamespace().equals(SkufAddon.MOD_ID) || stock.contains(id.getPath());
    }

    private static void checkChapter(GameTestHelper helper, String chapter, Set<String> stock) throws Exception {
        var stream = LateGameBookGameTest.class.getResourceAsStream("/skufaddon-book/" + chapter + ".snbt");
        try (var reader = new BufferedReader(new InputStreamReader(stream, StandardCharsets.UTF_8))) {
            var file = ServerQuestFile.INSTANCE;
            var testChapter = new Chapter(1L, file, file.getDefaultChapterGroup());
            var quests = SNBT.readLines(reader.lines().toList()).getList("quests", Tag.TAG_COMPOUND);
            if (quests.isEmpty()) helper.fail("Empty chapter " + chapter);
            for (var entry : quests) {
                var quest = (CompoundTag) entry;
                if (quest.getList("tasks", Tag.TAG_COMPOUND).isEmpty())
                    helper.fail("No tasks: " + quest.getString("title"));
                for (var task : quest.getList("tasks", Tag.TAG_COMPOUND)) {
                    var tag = (CompoundTag) task;
                    if (tag.getString("type").equals("advancement")) {
                        var id = ResourceLocation.parse(tag.getString("advancement"));
                        if (helper.getLevel().getServer().getAdvancements().getAdvancement(id) == null)
                            helper.fail("Missing advancement " + id);
                        if (tag.getString("title").isBlank() ||
                                !ForgeRegistries.ITEMS.containsKey(ResourceLocation.parse(tag.getString("icon"))))
                            helper.fail("Missing task presentation " + id);
                        continue;
                    }
                    if (tag.getString("type").equals("checkmark")) {
                        if (tag.getString("title").isBlank()) helper.fail("Unlabelled manual task");
                        continue;
                    }
                    String item = tag.contains("item", Tag.TAG_COMPOUND) ?
                            tag.getCompound("item").getString("id") : tag.getString("item");
                    if (!tag.getString("type").equals("item") || item.isEmpty())
                        helper.fail("Use inventory items for collectibles: " + quest.getString("title"));
                    var target = ResourceLocation.parse(item);
                    var path = target.getPath();
                    if (!ForgeRegistries.ITEMS.containsKey(target)) helper.fail("Missing " + target);
                    if (path.endsWith("_bucket")) {
                        path = path.substring(0, path.length() - "_bucket".length());
                        var fluid = ForgeRegistries.FLUIDS.getValue(SkufAddon.id(path));
                        if (fluid == null || fluid.getBucket() != ForgeRegistries.ITEMS.getValue(target))
                            helper.fail("Wrong filled bucket for " + path);
                        var check = new ItemTask(3L, new Quest(2L, testChapter));
                        check.readData(tag);
                        if (check.getMaxProgress() != 1 || !check.test(fluid.getBucket().getDefaultInstance()) ||
                                !check.submitItemsOnInventoryChange() || check.consumesResources() ||
                                check.isOnlyFromCrafting() || check.isTaskScreenOnly())
                            helper.fail("Bucket must be detected in inventory and kept: " + target);
                    }
                    if (stock != null && (!target.getNamespace().equals(SkufAddon.MOD_ID) || !stock.contains(path)))
                        helper.fail("Unavailable in " + chapter + ": " + target);
                }
                for (var reward : quest.getList("rewards", Tag.TAG_COMPOUND)) {
                    var id = ResourceLocation.parse(((CompoundTag) reward).getString("item"));
                    if (!ForgeRegistries.ITEMS.containsKey(id)) helper.fail("Unknown reward " + id);
                }
                var icon = ResourceLocation.parse(quest.getString("icon"));
                if (!ForgeRegistries.ITEMS.containsKey(icon)) helper.fail("Unknown icon " + icon);
            }
        }
    }
}
