package com.arturgpt.skufaddon.common.data;

import com.arturgpt.skufaddon.SkufAddon;

import com.gregtechceu.gtceu.api.GTValues;
import com.gregtechceu.gtceu.api.capability.recipe.FluidRecipeCapability;
import com.gregtechceu.gtceu.api.capability.recipe.ItemRecipeCapability;
import com.gregtechceu.gtceu.api.data.chemical.ChemicalHelper;
import com.gregtechceu.gtceu.api.data.tag.TagPrefix;
import com.gregtechceu.gtceu.api.recipe.GTRecipe;
import com.gregtechceu.gtceu.api.recipe.RecipeHelper;
import com.gregtechceu.gtceu.api.recipe.ingredient.FluidIngredient;
import com.gregtechceu.gtceu.api.recipe.ingredient.SizedIngredient;
import com.gregtechceu.gtceu.common.data.GTItems;
import com.gregtechceu.gtceu.common.data.GTMaterials;
import com.gregtechceu.gtceu.common.item.IntCircuitBehaviour;
import com.gregtechceu.gtceu.data.recipe.CustomTags;

import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.item.crafting.Ingredient;
import net.minecraft.world.item.crafting.Recipe;
import net.minecraft.world.item.crafting.RecipeManager;
import net.minecraftforge.fluids.FluidStack;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;
import net.minecraftforge.registries.ForgeRegistries;

import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

@PrefixGameTestTemplate(false)
@GameTestHolder(SkufAddon.MOD_ID)
public final class SkufRecipesGameTest {

    private SkufRecipesGameTest() {}

    /**
     * Verifies previously conflicting/overflowing GTCEu recipes load cleanly into RecipeManager
     * with valid item and fluid I/O slot counts.
     */
    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void keyGtceuRecipesLoadWithinSlotLimits(GameTestHelper helper) {
        RecipeManager manager = helper.getLevel().getServer().getRecipeManager();
        List<String> requiredIds = List.of(
                "gtceu:assembler/craft_casing_pohuit_reinforced",
                "gtceu:assembler/vashche_pohuy",
                "gtceu:assembler/vp_relay",
                "gtceu:assembler/vp_transmitter",
                "gtceu:assembler/vp_casing_batch",
                "gtceu:assembler/vp_synchronizer",
                "gtceu:macerator/repair_burnt_cable_debris",
                "gtceu:centrifuge/centrifuge_burnt_cable_debris",
                "gtceu:autoclave/compress_vibe_singularity");

        // RecipeManager also contains recipes rejected by GT's machine lookup during staging.
        for (String idStr : requiredIds) {
            ResourceLocation id = new ResourceLocation(idStr);
            Recipe<?> recipe = manager.byKey(id).orElse(null);
            if (!(recipe instanceof GTRecipe gt)) {
                helper.fail("Missing or non-GTCEu recipe in RecipeManager: " + idStr);
                return;
            }
            if (id.getPath().startsWith("assembler/")) {
                if (!indexed(gt) || gt.getInputEUt().getTotalEU() != GTValues.VA[GTValues.IV]) {
                    helper.fail("Not available in the IV assembler lookup: " + id);
                    return;
                }
            }
            int itemIn = gt.getInputContents(ItemRecipeCapability.CAP).size();
            int maxItemIn = gt.recipeType.getMaxInputs(ItemRecipeCapability.CAP);
            if (itemIn > maxItemIn) {
                helper.fail(idStr + " exceeds max item inputs: " + itemIn + " > " + maxItemIn);
                return;
            }
            int fluidIn = gt.getInputContents(FluidRecipeCapability.CAP).size();
            int maxFluidIn = gt.recipeType.getMaxInputs(FluidRecipeCapability.CAP);
            if (fluidIn > maxFluidIn) {
                helper.fail(idStr + " exceeds max fluid inputs: " + fluidIn + " > " + maxFluidIn);
                return;
            }
            int fluidOut = gt.getOutputContents(FluidRecipeCapability.CAP).size();
            int maxFluidOut = gt.recipeType.getMaxOutputs(FluidRecipeCapability.CAP);
            if (fluidOut > maxFluidOut) {
                helper.fail(idStr + " exceeds max fluid outputs: " + fluidOut + " > " + maxFluidOut);
                return;
            }
        }

        // Catch stale recipes even if they have a different name or run in a different machine.
        var vpParts = Set.of(SkufMultiblockMachines.VP.asStack().getItem(),
                SkufMultiblockMachines.VP_RELAY.asStack().getItem(), SkufBlocks.VP_TRANSMITTER.asItem(),
                SkufBlocks.CASING_POHUIT_REINFORCED.asItem(), SkufItems.VP_SYNCHRONIZER.get());
        for (var recipe : manager.getRecipes()) {
            if (!(recipe instanceof GTRecipe gt) || requiredIds.contains(gt.getId().toString())) continue;
            for (var output : gt.getOutputContents(ItemRecipeCapability.CAP)) {
                if (!(output.getContent() instanceof Ingredient ingredient)) continue;
                for (var stack : ingredient.getItems()) {
                    if (vpParts.contains(stack.getItem())) {
                        helper.fail("Unexpected VP recipe: " + gt.getId());
                        return;
                    }
                }
            }
        }

        // Verify centrifuge_burnt_cable_debris actually yields ugar_gas fluid output
        GTRecipe cent = (GTRecipe) manager
                .byKey(new ResourceLocation("gtceu:centrifuge/centrifuge_burnt_cable_debris")).orElseThrow();
        if (cent.getOutputContents(FluidRecipeCapability.CAP).isEmpty()) {
            helper.fail("centrifuge_burnt_cable_debris lost its ugar_gas fluid output");
            return;
        }

        helper.succeed();
    }

    private static boolean indexed(GTRecipe gt) {
        var items = gt.getInputContents(ItemRecipeCapability.CAP).stream()
                .<Object>map(c -> ((Ingredient) c.getContent()).getItems()[0]).toList();
        var fluids = gt.getInputContents(FluidRecipeCapability.CAP).stream()
                .<Object>map(c -> ((FluidIngredient) c.getContent()).getStacks()[0]).toList();
        return gt.recipeType.db().find(Map.of(ItemRecipeCapability.CAP, items, FluidRecipeCapability.CAP, fluids),
                candidate -> candidate.getId().equals(gt.getId())) != null;
    }

    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void boardProgression(GameTestHelper helper) {
        var manager = helper.getLevel().getServer().getRecipeManager();
        // Both early fluids must be available before the MV distillery and the vibe stabilizer.
        requireRecipe(helper, manager, GTValues.LV, "centrifuge/condense_sweat");
        requireRecipe(helper, manager, GTValues.LV, "mixer/jizhnyak_from_normie");
        for (String old : List.of("circuit_1_craft_dodik_board", "circuit_2_craft_lyudskaya_board",
                "circuit_3_craft_zapizdosh_mainframe")) {
            if (manager.byKey(new ResourceLocation("gtceu", "chemical_reactor/" + old)).isPresent())
                helper.fail("Obsolete chemical shortcut: " + old);
        }
        checkBoard(helper, manager, GTValues.LV, "assembler/circuit_1_craft_dodik_board",
                SkufItems.DODIK_CIRCUIT_BASIC.asStack(), SkufMaterials.sweat.getFluid(200),
                ChemicalHelper.get(TagPrefix.plate, SkufMaterials.honestSteel),
                ChemicalHelper.get(TagPrefix.wireGtSingle, GTMaterials.Copper, 2), GTItems.RESISTOR.asStack(2));
        checkBoard(helper, manager, GTValues.LV, "circuit_assembler/dodik_board_batch",
                SkufItems.DODIK_CIRCUIT_BASIC.asStack(4), SkufMaterials.condensedSweat.getFluid(250),
                ChemicalHelper.get(TagPrefix.plate, SkufMaterials.honestSteel, 2),
                ChemicalHelper.get(TagPrefix.wireFine, GTMaterials.Copper, 4), GTItems.RESISTOR.asStack(4));
        checkBoard(helper, manager, GTValues.MV, "assembler/circuit_2_craft_lyudskaya_board",
                SkufItems.DODIK_CIRCUIT_ADVANCED.asStack(), SkufMaterials.jizhnyak.getFluid(250),
                SkufItems.DODIK_CIRCUIT_BASIC.asStack(2), ChemicalHelper.get(TagPrefix.plate, SkufMaterials.pokhuit),
                GTItems.DIODE.asStack(2));
        checkBoard(helper, manager, GTValues.MV, "circuit_assembler/lyudskaya_board_batch",
                SkufItems.DODIK_CIRCUIT_ADVANCED.asStack(2), SkufMaterials.stabilizedVibe.getFluid(250),
                SkufItems.DODIK_CIRCUIT_BASIC.asStack(2), ChemicalHelper.get(TagPrefix.plate, SkufMaterials.pokhuit, 2),
                GTItems.DIODE.asStack(2));
        var hv = new ItemStack[] { SkufItems.DODIK_CIRCUIT_ADVANCED.asStack(2),
                ChemicalHelper.get(TagPrefix.plate, SkufMaterials.crystallizedDodikSweat, 2),
                GTItems.TRANSISTOR.asStack(4) };
        checkBoard(helper, manager, GTValues.HV, "assembler/circuit_3_craft_zapizdosh_mainframe",
                SkufItems.DODIK_CIRCUIT_EXTREME.asStack(), SkufMaterials.condensedSweat.getFluid(500), hv);
        checkBoard(helper, manager, GTValues.HV, "circuit_assembler/zapizdosh_mainframe_batch",
                SkufItems.DODIK_CIRCUIT_EXTREME.asStack(2), SkufMaterials.hiddenSweat.getFluid(500), hv);
        var ev = new ItemStack[] { SkufItems.DODIK_CIRCUIT_EXTREME.asStack(),
                SkufItems.CHARRED_DEVELOPER_CIRCUIT.asStack(),
                ChemicalHelper.get(TagPrefix.gem, SkufMaterials.correctMatter),
                GTItems.RANDOM_ACCESS_MEMORY.asStack(2) };
        checkBoard(helper, manager, GTValues.EV, "assembler/craft_correct_developer_schematic",
                SkufItems.CORRECT_DEVELOPER_SCHEMATIC.asStack(), SkufMaterials.stabilizedVibe.getFluid(500), ev);
        checkBoard(helper, manager, GTValues.EV, "circuit_assembler/correct_developer_schematic_batch",
                SkufItems.CORRECT_DEVELOPER_SCHEMATIC.asStack(2), SkufMaterials.warmVibeSteam.getFluid(1000), ev);
        var iv = new ItemStack[] { SkufItems.CORRECT_DEVELOPER_SCHEMATIC.asStack(2),
                SkufItems.MYPOSHKO_SCRIPT.asStack(),
                ChemicalHelper.get(TagPrefix.plate, SkufMaterials.honestSteel, 8),
                ChemicalHelper.get(TagPrefix.gem, SkufMaterials.correctMatter, 4),
                GTItems.RANDOM_ACCESS_MEMORY.asStack(8) };
        checkBoard(helper, manager, GTValues.IV, "assembler/craft_arturian_mainframe",
                SkufItems.ARTURIAN_MAINFRAME.asStack(), SkufMaterials.stabilizedVibe.getFluid(2000), iv);
        checkBoard(helper, manager, GTValues.IV, "circuit_assembler/arturian_mainframe_batch",
                SkufItems.ARTURIAN_MAINFRAME.asStack(2), SkufMaterials.coolantOfDenial.getFluid(1000), iv);
        helper.succeed();
    }

    private static void checkBoard(GameTestHelper helper, RecipeManager manager, int tier, String key,
                                   ItemStack output, FluidStack fluid, ItemStack... parts) {
        var gt = requireRecipe(helper, manager, tier, key);
        var inputs = gt.getInputContents(ItemRecipeCapability.CAP);
        var fluids = gt.getInputContents(FluidRecipeCapability.CAP);
        var outputs = gt.getOutputContents(ItemRecipeCapability.CAP);
        if (inputs.size() != parts.length || fluids.size() != 1 || outputs.size() != 1 ||
                gt.getInputEUt().getTotalEU() != GTValues.VA[tier])
            helper.fail("Wrong slots or EU/t: " + key);
        for (var part : parts) {
            if (inputs.stream().noneMatch(c -> matches((Ingredient) c.getContent(), part)))
                helper.fail("Missing " + part + " in " + key);
        }
        var liquid = (FluidIngredient) fluids.get(0).getContent();
        if (!liquid.test(fluid) || liquid.getAmount() != fluid.getAmount() ||
                !matches((Ingredient) outputs.get(0).getContent(), output))
            helper.fail("Wrong fluid or yield: " + key);
    }

    private static boolean matches(Ingredient ingredient, ItemStack stack) {
        int count = ingredient instanceof SizedIngredient sized ? sized.getAmount() : 1;
        return stack.getCount() == count && ingredient.test(stack);
    }

    private static void checkTiltBoard(GameTestHelper helper, Recipe<?> recipe, int tier) {
        var boards = List.of(SkufItems.DODIK_CIRCUIT_BASIC, SkufItems.DODIK_CIRCUIT_ADVANCED,
                SkufItems.DODIK_CIRCUIT_EXTREME, SkufItems.CORRECT_DEVELOPER_SCHEMATIC, SkufItems.ARTURIAN_MAINFRAME,
                SkufItems.MALYAVA_BOARD, SkufItems.OBSHCHAK_BOARD, SkufItems.BLAT_CIRCUIT, SkufItems.LAST_SHIFT_BOARD);
        var expected = boards.get(tier - GTValues.LV).asStack();
        List<Ingredient> inputs = recipe instanceof GTRecipe gt ?
                gt.getInputContents(ItemRecipeCapability.CAP).stream().map(c -> (Ingredient) c.getContent()).toList() :
                recipe.getIngredients();
        int found = 0;
        for (Ingredient input : inputs) {
            if (matches(input, expected)) found++;
            for (ItemStack choice : input.getItems()) {
                if (choice.is(expected.getItem())) continue;
                if (choice.is(CustomTags.CIRCUITS) || boards.stream().anyMatch(b -> choice.is(b.get()))) {
                    helper.fail("Unexpected circuit in " + recipe.getId() + ": " + choice);
                }
            }
        }
        if (found != 1) helper.fail("Expected one " + expected + " in " + recipe.getId());
    }

    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void productionLinesThroughIV(GameTestHelper helper) {
        var manager = helper.getLevel().getServer().getRecipeManager();
        for (int tier = GTValues.LV; tier <= GTValues.UHV; tier++) {
            String name = GTValues.VN[tier].toLowerCase(Locale.ROOT);
            for (String model : List.of("smoldering_pukan", "normis_filtration_machine", "cnc_machine",
                    "pot_distillery", "vibe_stabilizer")) {
                String recipe = model.equals("smoldering_pukan") ? model + "_hull_" + name :
                        model + (tier == GTValues.LV ? "" : "_" + name);
                boolean sealBatch = tier == GTValues.UHV && model.equals("smoldering_pukan");
                var gt = requireRecipe(helper, manager, Math.min(tier, GTValues.UV),
                        sealBatch ? "assembler/late_uhv_hulls" : "assembler/craft_" + recipe);
                var outputs = gt.getOutputContents(ItemRecipeCapability.CAP);
                var product = ((Ingredient) outputs.get(0).getContent()).getItems()[0];
                if (!SkufAddon.id(name + "_" + model).equals(ForgeRegistries.ITEMS.getKey(product.getItem()))) {
                    helper.fail("Wrong model from " + gt.getId());
                }
                if (!model.equals("smoldering_pukan")) {
                    checkTiltBoard(helper, gt, tier);
                    int slots = tier >= GTValues.EV ? 5 : 6;
                    if (gt.getInputContents(ItemRecipeCapability.CAP).size() != slots ||
                            gt.getInputContents(FluidRecipeCapability.CAP).size() != (tier == GTValues.LV ? 0 : 1)) {
                        helper.fail("Incomplete machine inputs: " + gt.getId());
                    }
                }
            }
        }
        for (String model : List.of("normis_filtration", "cnc", "pot_distillery", "vibe_stabilizer")) {
            var id = new ResourceLocation("gtceu", "shaped/machine_" + model + "_lv");
            var bench = manager.byKey(id).orElseThrow();
            checkTiltBoard(helper, bench, GTValues.LV);
            var result = bench.getResultItem(helper.getLevel().registryAccess());
            String family = ForgeRegistries.ITEMS.getKey(result.getItem()).getPath().substring("lv_".length());
            var assembler = requireRecipe(helper, manager, GTValues.LV, "assembler/craft_" + family);
            var parts = new java.util.ArrayList<>(bench.getIngredients().stream().filter(i -> !i.isEmpty()).toList());
            for (var input : assembler.getInputContents(ItemRecipeCapability.CAP)) {
                var part = (Ingredient) input.getContent();
                int count = part instanceof SizedIngredient sized ? sized.getAmount() : 1;
                for (int i = 0; i < count; i++) {
                    parts.remove(parts.stream().filter(p -> p.test(part.getItems()[0])).findFirst().orElseThrow());
                }
            }
            if (parts.size() != 1 ||
                    !parts.get(0).test(ChemicalHelper.get(TagPrefix.cableGtSingle, SkufMaterials.honestSteel))) {
                helper.fail("LV bench should cost one additional cable: " + id);
            }
        }

        // A more specific filter recipe can shadow the original water or rotten flesh path in GT's index.
        for (String key : List.of("normis_filtration/normis_filtration", "normis_filtration/normie_dust_from_trash",
                "vibe_stabilizer/vent_sweat", "cnc_machine/cnc_bit_from_rod", "cnc_machine/cnc_cutter_assembly",
                "alloy_smelter/honest_steel_alloy", "macerator/normie_dust_maceration",
                "centrifuge/sweat_from_rotten_flesh")) {
            requireRecipe(helper, manager, GTValues.LV, key);
        }
        for (String key : List.of("pot_distillery/jizhnyak_distillation", "autoclave/correct_matter_crystallization",
                "autoclave/grow_dodik_crystal", "cnc_machine/polish_correct_matter",
                "cnc_machine/polish_crystallized_dodik_sweat", "vibe_stabilizer/stabilized_vibe_synthesis")) {
            requireRecipe(helper, manager, GTValues.MV, key);
        }
        for (String key : List.of("normis_filtration/wash_ignore_slag", "pot_distillery/distill_dense_jizhnyak",
                "vibe_stabilizer/recover_vibe_from_scrubber", "cnc_machine/mill_pokhuit_frames")) {
            requireRecipe(helper, manager, GTValues.EV, key);
        }
        helper.succeed();
    }

    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void lateGameProgression(GameTestHelper helper) {
        var manager = helper.getLevel().getServer().getRecipeManager();
        checkBoard(helper, manager, GTValues.LuV, "assembler/late_ugar_focus_module",
                SkufBlocks.UGAR_FOCUS_MODULE.asStack(), SkufMaterials.memeticResin.getFluid(250),
                SkufItems.UGAR_FOCUSER.asStack(), SkufBlocks.CASING_POHUIT_REINFORCED.asStack(),
                ChemicalHelper.get(TagPrefix.plate, GTMaterials.RhodiumPlatedPalladium),
                new ItemStack(Items.GLASS_PANE, 2), ChemicalHelper.get(TagPrefix.wireFine, GTMaterials.Gold, 4));
        checkBoard(helper, manager, GTValues.LuV, "assembler/late_memetic_collider",
                SkufMultiblockMachines.MEMETIC_COLLIDER.asStack(), SkufMaterials.coolantOfDenial.getFluid(1000),
                SkufComponentMachines.SMOLDERING_PUKAN[GTValues.LuV].asStack(), SkufItems.MALYAVA_BOARD.asStack(2),
                GTItems.SENSOR_LuV.asStack(2), ChemicalHelper.get(TagPrefix.frameGt, SkufMaterials.pokhuit, 4),
                GTItems.EMITTER_LuV.asStack(2));
        checkLine(helper, manager, GTValues.LuV,
                "pot_distillery/late_memetic_resin",
                "cnc_machine/late_postirony_lens",
                "assembler/late_ugar_focuser",
                "assembler/late_ugar_focus_module",
                "assembler/late_memetic_collider",
                "memetic_collision/late_memetic_collision",
                "normis_filtration/late_washed_meaning",
                "vibe_stabilizer/late_chifir",
                "assembler/late_meaning_stabilizer",
                "assembler/late_luv_board",
                "circuit_assembler/late_luv_board_batch");
        checkLine(helper, manager, GTValues.ZPM,
                "pot_distillery/late_cell_brew",
                "normis_filtration/late_balanda",
                "vibe_stabilizer/late_liquid_prime",
                "cnc_machine/late_prime_ring",
                "assembler/late_silence_emitter",
                "assembler/late_zoning_cassette",
                "assembler/late_zpm_board",
                "circuit_assembler/late_zpm_board_batch");
        checkLine(helper, manager, GTValues.UV,
                "centrifuge/late_recycle_sediment",
                "normis_filtration/late_cell_sludge",
                "pot_distillery/late_ural_concentrate",
                "vibe_stabilizer/late_strict_vibe",
                "cnc_machine/late_prison_bar",
                "assembler/late_factory_frame",
                "assembler/late_ural_heart",
                "assembler/late_shiv_blank",
                "assembler/late_matter_recovery",
                "assembler/late_uhv_hulls",
                "assembler/late_uv_board",
                "circuit_assembler/late_uv_board_batch",
                "assembler/late_uhv_board",
                "circuit_assembler/late_uhv_board_batch",
                "assembler/late_barbed_span",
                "assembler/late_end_stabilizer");
        checkLine(helper, manager, GTValues.UHV,
                "normis_filtration/late_workshop_breath",
                "pot_distillery/late_peace_ingot",
                "vibe_stabilizer/late_village_silence",
                "cnc_machine/late_settlement_crowbar",
                "vibe_stabilizer/late_derevenskiy_pokoy");
        helper.succeed();
    }

    @GameTest(template = "empty_5x5")
    public static void industrialProgression(GameTestHelper h) {
        var db = h.getLevel().getServer().getRecipeManager();
        checkLine(h, db, GTValues.ZPM, "autoclave/compress_vibe_singularity");
        requireRecipe(h, db, GTValues.ZPM, "assembler/craft_factory_order_core");
        var mill = requireRecipe(h, db, GTValues.EV, "cnc_machine/mill_pokhuit_frames");
        var recycle = requireRecipe(h, db, GTValues.LV, "macerator/macerate_pokhuit_frame");
        int frames = RecipeHelper.getOutputItems(mill).get(0).getCount();
        int dust = RecipeHelper.getOutputItems(recycle).get(0).getCount();
        if (frames != 4 || mill.getInputContents(ItemRecipeCapability.CAP).stream()
                .noneMatch(input -> matches((Ingredient) input.getContent(),
                        ChemicalHelper.get(TagPrefix.ingot, SkufMaterials.pokhuit,
                                frames * dust))))
            h.fail("CNC frame batch must conserve Pokhuit through GT recycling");
        for (String id : List.of("assembler/late_uhv_hulls", "correct_manufacturing/plant_uhv_hulls")) {
            var hulls = requireRecipe(h, db, GTValues.UV, id);
            if (hulls.getInputContents(ItemRecipeCapability.CAP).stream()
                    .noneMatch(input -> matches((Ingredient) input.getContent(), SkufItems.THIEVES_SEAL.asStack())))
                h.fail("Missing seal in " + id);
        }
        var truss = requireRecipe(h, db, GTValues.UV, "assembler/late_factory_truss");
        if (truss.getInputContents(ItemRecipeCapability.CAP).stream()
                .noneMatch(c -> ((Ingredient) c.getContent()).test(IntCircuitBehaviour.stack(9))))
            h.fail("Trusses need a circuit to avoid consuming frames intended for the factory or barbed spans");
        var sediment = requireRecipe(h, db, GTValues.UV, "centrifuge/late_recycle_sediment");
        if (sediment.getInputContents(ItemRecipeCapability.CAP).stream()
                .noneMatch(input -> matches((Ingredient) input.getContent(), SkufItems.LATRINE_SEDIMENT.asStack(2))) ||
                !ItemStack.matches(RecipeHelper.getOutputItems(sediment).get(0),
                        ChemicalHelper.get(TagPrefix.dust, SkufMaterials.slagIgnore)))
            h.fail("Expected one slag from the two spare sediment");
        var yields = Map.of("skufization/crystallize_dodik_sweat", 4,
                "chelyabinsk_proval/craft_charred_developer_circuit", 2, "assembler/vp_casing_batch", 16);
        for (var entry : yields.entrySet()) {
            var recipe = requireRecipe(h, db, GTValues.IV, entry.getKey());
            if (RecipeHelper.getOutputItems(recipe).get(0).getCount() != entry.getValue())
                h.fail("Wrong batch size " + entry.getKey());
        }
        for (var bypass : List.of("chemical_reactor/crystallize_dodik_sweat",
                "large_chemical_reactor/crystallize_dodik_sweat", "assembler/craft_charred_developer_circuit",
                "chemical_reactor/late_memetic_neutron", "large_chemical_reactor/late_memetic_neutron",
                "vibe_stabilizer/late_silence_imprint", "assembler/late_thieves_seal",
                "assembler/craft_smoldering_pukan_hull_uhv")) {
            if (db.byKey(ResourceLocation.fromNamespaceAndPath("gtceu", bypass)).isPresent())
                h.fail("Multiblock bypass: " + bypass);
        }
        h.succeed();
    }

    @GameTest(template = "empty_5x5")
    public static void endgameIndex(GameTestHelper h) {
        var db = h.getLevel().getServer().getRecipeManager();
        checkLine(h, db, GTValues.MV, "skufization/crystallize_dodik_sweat");
        checkLine(h, db, GTValues.HV, "chelyabinsk_proval/craft_charred_developer_circuit");
        checkLine(h, db, GTValues.LuV, "assembler/late_collision_casing");
        checkLine(h, db, GTValues.ZPM, "assembler/late_silence_casing");
        checkLine(h, db, GTValues.ZPM, "assembler/late_silence_lattice");
        checkLine(h, db, GTValues.UV, "assembler/late_factory_casing");
        checkLine(h, db, GTValues.UV, "assembler/late_heart_conduit");
        checkLine(h, db, GTValues.UV, "assembler/late_checkpoint_casing");
        checkLine(h, db, GTValues.UV, "assembler/late_dusk_lantern");
        checkLine(h, db, GTValues.ZPM, "assembler/late_silence_projector", "assembler/late_singular_vtykatel");
        checkLine(h, db, GTValues.UV, "assembler/late_factory_truss", "assembler/late_ural_heart_block",
                "assembler/late_correct_things_factory",
                "assembler/late_gate_section", "assembler/late_pgt_gate", "correct_manufacturing/plant_shiv_blank",
                "correct_manufacturing/plant_matter_recovery", "correct_manufacturing/plant_thieves_seal",
                "correct_manufacturing/plant_uhv_hulls",
                "correct_manufacturing/plant_correct_things");
        checkLine(h, db, GTValues.UHV, "village_crossing/open_gate");
        requireRecipe(h, db, GTValues.ZPM, "silence_field/tower_imprint");
        requireRecipe(h, db, GTValues.ZPM, "silence_field/tower_cassettes");
        h.succeed();
    }

    @GameTest(template = "empty_5x5")
    public static void constructionBatches(GameTestHelper h) {
        record Batch(String name, int tier, int program, int yieldCount, int seconds, int fluid, int slots) {}
        var db = h.getLevel().getServer().getRecipeManager();
        for (var b : List.of(
                new Batch("vp_casing_batch", GTValues.IV, 16, 16, 4, 1000, 5),
                new Batch("late_ugar_focus_module", GTValues.LuV, 0, 1, 10, 250, 5),
                new Batch("late_collision_casing", GTValues.LuV, 11, 8, 8, 250, 5),
                new Batch("late_silence_casing", GTValues.ZPM, 12, 8, 8, 250, 5),
                new Batch("late_silence_lattice", GTValues.ZPM, 13, 8, 8, 250, 5),
                new Batch("late_silence_projector", GTValues.ZPM, 0, 1, 8, 125, 4),
                new Batch("late_factory_casing", GTValues.UV, 14, 8, 8, 250, 5),
                new Batch("late_heart_conduit", GTValues.UV, 15, 8, 8, 250, 5),
                new Batch("late_factory_truss", GTValues.UV, 9, 4, 4, 0, 3),
                new Batch("late_ural_heart_block", GTValues.UV, 0, 1, 5, 0, 3),
                new Batch("late_checkpoint_casing", GTValues.UV, 16, 16, 8, 250, 5),
                new Batch("late_dusk_lantern", GTValues.UV, 17, 8, 8, 250, 5),
                new Batch("late_gate_section", GTValues.UV, 0, 8, 10, 0, 3))) {
            var id = "assembler/" + b.name();
            checkLine(h, db, b.tier(), id);
            var recipe = requireRecipe(h, db, b.tier(), id);
            var inputs = recipe.getInputContents(ItemRecipeCapability.CAP);
            if (inputs.size() != b.slots() ||
                    inputs.stream().anyMatch(c -> ((Ingredient) c.getContent()).getItems().length == 0))
                h.fail("Empty or missing construction ingredient: " + id);
            if (b.program() > 0 && inputs.stream()
                    .noneMatch(c -> ((Ingredient) c.getContent()).test(IntCircuitBehaviour.stack(b.program()))))
                h.fail("Wrong construction program: " + id);
            if (recipe.duration != b.seconds() * 20 ||
                    RecipeHelper.getOutputItems(recipe).get(0).getCount() != b.yieldCount() ||
                    RecipeHelper.getInputFluids(recipe).stream().mapToInt(FluidStack::getAmount).sum() != b.fluid())
                h.fail("Wrong construction batch: " + id);
        }
        h.succeed();
    }

    private static void checkLine(GameTestHelper helper, RecipeManager manager, int tier, String... recipes) {
        for (String id : recipes) {
            var gt = requireRecipe(helper, manager, tier, id);
            if (gt.getInputEUt().getTotalEU() != GTValues.VA[tier] ||
                    gt.getInputContents(ItemRecipeCapability.CAP).size() >
                            gt.recipeType.getMaxInputs(ItemRecipeCapability.CAP) ||
                    gt.getOutputContents(ItemRecipeCapability.CAP).size() >
                            gt.recipeType.getMaxOutputs(ItemRecipeCapability.CAP) ||
                    gt.getInputContents(FluidRecipeCapability.CAP).size() >
                            gt.recipeType.getMaxInputs(FluidRecipeCapability.CAP) ||
                    gt.getOutputContents(FluidRecipeCapability.CAP).size() >
                            gt.recipeType.getMaxOutputs(FluidRecipeCapability.CAP)) {
                helper.fail("Wrong voltage or slot count in " + id);
            }
            for (var output : gt.getOutputContents(ItemRecipeCapability.CAP)) {
                if (((Ingredient) output.getContent()).getItems().length == 0) helper.fail("Empty output in " + id);
            }
        }
    }

    private static GTRecipe requireRecipe(GameTestHelper helper, RecipeManager manager, int tier, String key) {
        var id = new ResourceLocation("gtceu", key);
        var gt = (GTRecipe) manager.byKey(id).orElseThrow(() -> new IllegalStateException("Missing " + id));
        if (!indexed(gt) || gt.getInputEUt().getTotalEU() > GTValues.VA[tier]) {
            helper.fail("Unavailable at " + GTValues.VN[tier] + ": " + id);
        }
        return gt;
    }
}
