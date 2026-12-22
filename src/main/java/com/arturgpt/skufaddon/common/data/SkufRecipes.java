package com.arturgpt.skufaddon.common.data;

import com.arturgpt.skufaddon.common.machine.multiblock.sauna.SaunaEgoraMachine;

import com.gregtechceu.gtceu.api.GTValues;
import com.gregtechceu.gtceu.api.data.chemical.ChemicalHelper;
import com.gregtechceu.gtceu.api.data.chemical.material.Material;
import com.gregtechceu.gtceu.common.data.GTItems;
import com.gregtechceu.gtceu.common.data.GTMachines;
import com.gregtechceu.gtceu.common.data.GTMaterials;
import com.gregtechceu.gtceu.common.data.GTRecipeTypes;
import com.gregtechceu.gtceu.data.recipe.CustomTags;
import com.gregtechceu.gtceu.data.recipe.VanillaRecipeHelper;
import com.gregtechceu.gtceu.data.recipe.builder.GTRecipeBuilder;

import net.minecraft.data.recipes.FinishedRecipe;
import net.minecraft.world.item.Items;

import java.util.function.Consumer;

import static com.gregtechceu.gtceu.api.data.tag.TagPrefix.*;

public class SkufRecipes {

    public static void init(Consumer<FinishedRecipe> provider) {
        circuitsChain(provider);
        baseRecipes(provider);
        vanillaCrafting(provider);
        bootstrapFix(provider);
        machineCrafting(provider);
        industrialMachines(provider, GTValues.EV);
        industrialMachines(provider, GTValues.IV);
        factoryLines(provider);
        vpChain(provider);
        productionChain(provider);
        stabilizerChain(provider);
        recyclingChain(provider);
        myposhkoChain(provider);
        saunaChain(provider);
        gameplayBreakdownChain(provider);
        chelyabinskProvalChain(provider);
        endgameChain(provider);
        sweatProcessing(provider);
        skufizatorChain(provider);
    }

    // Each model can be built from stock parts. Upgrading a line never requires breaking a running machine.
    private static void industrialMachines(Consumer<FinishedRecipe> provider, int tier) {
        boolean iv = tier == GTValues.IV;
        var pump = iv ? GTItems.ELECTRIC_PUMP_IV : GTItems.ELECTRIC_PUMP_EV;
        industrialModel("normis_filtration_machine", tier)
                .inputItems(pump).inputItems(dust, SkufMaterials.normieDust, 8)
                .outputItems(SkufSingleblockMachines.NORMIS_FILTRATION_MACHINE[tier].asStack())
                .save(provider);
        industrialModel("cnc_machine", tier)
                .inputItems(iv ? GTItems.ELECTRIC_MOTOR_IV : GTItems.ELECTRIC_MOTOR_EV)
                .inputItems(SkufItems.CNC_CUTTER)
                .outputItems(SkufSingleblockMachines.CNC_MACHINE[tier].asStack())
                .save(provider);
        industrialModel("pot_distillery", tier)
                .inputItems(pump).inputItems(frameGt, SkufMaterials.skufit, 2)
                .outputItems(SkufSingleblockMachines.POT_DISTILLERY[tier].asStack())
                .save(provider);
        industrialModel("vibe_stabilizer", tier)
                .inputItems(iv ? GTItems.SENSOR_IV : GTItems.SENSOR_EV)
                .inputItems(SkufItems.CORRECT_MATTER_MICROCAPSULE)
                .outputItems(SkufSingleblockMachines.VIBE_STABILIZER[tier].asStack())
                .save(provider);
    }

    private static GTRecipeBuilder industrialModel(String family, int tier) {
        boolean iv = tier == GTValues.IV;
        var fluid = iv ? SkufMaterials.coolantOfDenial : SkufMaterials.stabilizedVibe;
        return GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_" + family + (iv ? "_iv" : "_ev"))
                .inputItems(SkufComponentMachines.SMOLDERING_PUKAN[tier].asStack())
                .inputItems(iv ? CustomTags.IV_CIRCUITS : CustomTags.EV_CIRCUITS)
                .inputItems(iv ? SkufItems.CORRECT_DEVELOPER_SCHEMATIC : SkufItems.DODIK_CIRCUIT_EXTREME)
                .inputItems(cableGtSingle, iv ? GTMaterials.Tungsten : GTMaterials.Aluminium, 2)
                .inputFluids(fluid.getFluid(500))
                .duration(300).EUt(GTValues.VA[tier]);
    }

    private static void factoryLines(Consumer<FinishedRecipe> provider) {
        // The LV stabilizer vents sweat. Actual stabilized vibe still needs MV and Correct Matter.
        SkufRecipeTypes.VIBE_STABILIZER_RECIPES.recipeBuilder("vent_sweat")
                .inputItems(dust, SkufMaterials.normieDust)
                .inputFluids(SkufMaterials.sweat.getFluid(500))
                .outputFluids(SkufMaterials.puffSmoke.getFluid(500))
                .duration(120).EUt(GTValues.VA[GTValues.LV]).save(provider);

        // GT's default gem plates require a whole block. CNC handles the first plate before mass production.
        GTRecipeTypes.AUTOCLAVE_RECIPES.recipeBuilder("grow_dodik_crystal")
                .inputItems(dust, SkufMaterials.crystallizedDodikSweat)
                .inputFluids(GTMaterials.Water.getFluid(250))
                .outputItems(gem, SkufMaterials.crystallizedDodikSweat)
                .duration(200).EUt(GTValues.VA[GTValues.MV]).save(provider);
        for (var material : new Material[] {
                SkufMaterials.correctMatter, SkufMaterials.crystallizedDodikSweat }) {
            SkufRecipeTypes.CNC_RECIPES.recipeBuilder("polish_" + material.getName())
                    .inputItems(gem, material).circuitMeta(3).outputItems(plate, material)
                    .duration(160).EUt(GTValues.VA[GTValues.MV]).save(provider);
        }

        // Higher-tier recipes are optional production shortcuts and never supply their own prerequisites.
        // A water + flesh batch shadows the bootstrap recipes in GT's ingredient index.
        SkufRecipeTypes.NORMIS_FILTRATION_RECIPES.recipeBuilder("wash_ignore_slag")
                .inputItems(dust, SkufMaterials.slagIgnore)
                .inputFluids(SkufMaterials.dilutedSweat.getFluid(1500))
                .outputItems(dust, SkufMaterials.normieDust, 4)
                .outputFluids(SkufMaterials.sweat.getFluid(1000))
                .duration(80).EUt(GTValues.VA[GTValues.EV]).save(provider);
        SkufRecipeTypes.POT_DISTILLERY_RECIPES.recipeBuilder("distill_dense_jizhnyak")
                .inputFluids(SkufMaterials.denseJizhnyak.getFluid(1000))
                .outputItems(dust, SkufMaterials.correctMatter, 3)
                .outputFluids(SkufMaterials.puffSmoke.getFluid(1000))
                .duration(120).EUt(GTValues.VA[GTValues.EV]).save(provider);
        SkufRecipeTypes.VIBE_STABILIZER_RECIPES.recipeBuilder("recover_vibe_from_scrubber")
                .inputItems(SkufItems.CORRECT_MATTER_MICROCAPSULE)
                .inputFluids(SkufMaterials.dilutedSweat.getFluid(1500))
                .outputFluids(SkufMaterials.stabilizedVibe.getFluid(4000))
                .duration(120).EUt(GTValues.VA[GTValues.EV]).save(provider);
        SkufRecipeTypes.CNC_RECIPES.recipeBuilder("mill_pokhuit_frames")
                .inputItems(ingot, SkufMaterials.pokhuit, 6).circuitMeta(4)
                .outputItems(frameGt, SkufMaterials.pokhuit, 4)
                .duration(80).EUt(GTValues.VA[GTValues.EV]).save(provider);
    }

    private static void vpChain(Consumer<FinishedRecipe> provider) {
        var assembler = GTRecipeTypes.ASSEMBLER_RECIPES;
        int iv = GTValues.VA[GTValues.IV];
        // Keep both casing recipe IDs. The hand and its components take 285 casings in total.
        assembler.recipeBuilder("craft_casing_pohuit_reinforced")
                .inputItems(plate, SkufMaterials.pokhuit, 6)
                .inputItems(frameGt, SkufMaterials.pokhuit)
                .inputItems(SkufItems.DODIK_CIRCUIT_ADVANCED)
                .circuitMeta(15)
                .outputItems(SkufBlocks.CASING_POHUIT_REINFORCED, 2)
                .duration(40).EUt(iv).save(provider);

        assembler.recipeBuilder("vp_casing_batch")
                .inputItems(plate, SkufMaterials.pokhuit, 20)
                .inputItems(frameGt, SkufMaterials.pokhuit, 4)
                .inputItems(SkufItems.DODIK_CIRCUIT_ADVANCED, 2)
                .inputFluids(SkufMaterials.stabilizedVibe.getFluid(1000))
                .circuitMeta(16)
                .outputItems(SkufBlocks.CASING_POHUIT_REINFORCED, 8)
                .duration(80).EUt(iv).save(provider);

        assembler.recipeBuilder("vp_transmitter")
                .inputItems(SkufBlocks.CASING_POHUIT_REINFORCED, 4)
                .inputItems(GTItems.EMITTER_IV)
                .inputItems(CustomTags.EV_CIRCUITS)
                .inputItems(Items.GLOWSTONE_DUST, 4)
                .inputFluids(SkufMaterials.stabilizedVibe.getFluid(1000))
                .outputItems(SkufBlocks.VP_TRANSMITTER, 4)
                .duration(200).EUt(iv).save(provider);

        assembler.recipeBuilder("vashche_pohuy")
                .inputItems(GTMachines.HULL[GTValues.IV].asStack())
                .inputItems(SkufItems.ARTURIAN_MAINFRAME)
                .inputItems(SkufItems.ABSOLUTE_POHUIT)
                .inputItems(GTItems.EMITTER_IV, 2)
                .inputItems(GTItems.SENSOR_IV, 2)
                .inputItems(SkufBlocks.CASING_POHUIT_REINFORCED, 4)
                .inputFluids(SkufMaterials.coolantOfDenial.getFluid(1000))
                .outputItems(SkufMultiblockMachines.VP.asStack())
                .duration(600).EUt(iv).save(provider);

        // A pair shares one IV circuit and one sensor. No extra mainframes for expanding the network.
        assembler.recipeBuilder("vp_relay")
                .inputItems(frameGt, SkufMaterials.pokhuit, 2)
                .inputItems(GTItems.EMITTER_EV, 2)
                .inputItems(GTItems.SENSOR_EV)
                .inputItems(CustomTags.IV_CIRCUITS)
                .inputItems(cableGtSingle, GTMaterials.Platinum, 4)
                .inputFluids(SkufMaterials.stabilizedVibe.getFluid(500))
                .outputItems(SkufMultiblockMachines.VP_RELAY.asStack(2))
                .duration(160).EUt(iv).save(provider);

        assembler.recipeBuilder("vp_synchronizer")
                .inputItems(plate, SkufMaterials.pokhuit, 2)
                .inputItems(GTItems.SENSOR_EV)
                .inputItems(GTItems.EMITTER_EV)
                .inputItems(CustomTags.IV_CIRCUITS)
                .outputItems(SkufItems.VP_SYNCHRONIZER)
                .duration(100).EUt(iv).save(provider);
    }

    private static void baseRecipes(Consumer<FinishedRecipe> provider) {
        SkufRecipeTypes.NORMIS_FILTRATION_RECIPES.recipeBuilder("normis_filtration")
                .inputFluids(GTMaterials.Water.getFluid(1000))
                .outputFluids(SkufMaterials.sweat.getFluid(200))
                .duration(600)
                .EUt(30)
                .save(provider);
    }

    private static void bootstrapFix(Consumer<FinishedRecipe> provider) {
        // SKU-62: expensive GT-macerator bootstrap (no addon machine). Filtration stays
        // the proper path: 1 flesh → dust + sweat, cheaper and with a byproduct.
        GTRecipeTypes.MACERATOR_RECIPES.recipeBuilder("normie_dust_maceration")
                .inputItems(Items.ROTTEN_FLESH, 2)
                .outputItems(dust, SkufMaterials.normieDust)
                .duration(400)
                .EUt(16)
                .save(provider);

        // Two batches supply the first board before the Normis filter is available.
        GTRecipeTypes.CENTRIFUGE_RECIPES.recipeBuilder("sweat_from_rotten_flesh")
                .inputItems(Items.ROTTEN_FLESH, 2)
                .outputFluids(SkufMaterials.sweat.getFluid(100))
                .duration(200)
                .EUt(16)
                .save(provider);

        GTRecipeTypes.CENTRIFUGE_RECIPES.recipeBuilder("puff_smoke_extraction")
                .inputItems(dust, SkufMaterials.normieDust)
                .circuitMeta(5)
                .outputFluids(SkufMaterials.puffSmoke.getFluid(250))
                .duration(160)
                .EUt(16)
                .save(provider);
    }

    // SKU-47: tiered boards and mainframes
    private static void circuitsChain(Consumer<FinishedRecipe> provider) {
        // The first board predates all Skuf machines. Sweat doubles as the solder.
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("circuit_1_craft_dodik_board")
                .inputItems(plate, SkufMaterials.honestSteel)
                .inputItems(wireGtSingle, GTMaterials.Copper, 2)
                .inputItems(CustomTags.RESISTORS, 2)
                .inputFluids(SkufMaterials.sweat.getFluid(200))
                .outputItems(SkufItems.DODIK_CIRCUIT_BASIC)
                .duration(160)
                .EUt(GTValues.VA[GTValues.LV])
                .save(provider);

        GTRecipeTypes.CIRCUIT_ASSEMBLER_RECIPES.recipeBuilder("dodik_board_batch")
                .inputItems(plate, SkufMaterials.honestSteel, 2)
                .inputItems(wireFine, GTMaterials.Copper, 4)
                .inputItems(CustomTags.RESISTORS, 4)
                .inputFluids(SkufMaterials.condensedSweat.getFluid(250))
                .outputItems(SkufItems.DODIK_CIRCUIT_BASIC, 4)
                .duration(320)
                .EUt(GTValues.VA[GTValues.LV])
                .save(provider);

        // The first MV boards build the distillery and stabilizer. Only the batch can require vibe.
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("circuit_2_craft_lyudskaya_board")
                .inputItems(SkufItems.DODIK_CIRCUIT_BASIC, 2)
                .inputItems(plate, SkufMaterials.pokhuit)
                .inputItems(CustomTags.DIODES, 2)
                .inputFluids(SkufMaterials.jizhnyak.getFluid(250))
                .outputItems(SkufItems.DODIK_CIRCUIT_ADVANCED)
                .duration(200)
                .EUt(GTValues.VA[GTValues.MV])
                .save(provider);

        GTRecipeTypes.CIRCUIT_ASSEMBLER_RECIPES.recipeBuilder("lyudskaya_board_batch")
                .inputItems(SkufItems.DODIK_CIRCUIT_BASIC, 2)
                .inputItems(plate, SkufMaterials.pokhuit, 2)
                .inputItems(CustomTags.DIODES, 2)
                .inputFluids(SkufMaterials.stabilizedVibe.getFluid(250))
                .outputItems(SkufItems.DODIK_CIRCUIT_ADVANCED, 2)
                .duration(240)
                .EUt(GTValues.VA[GTValues.MV])
                .save(provider);

        // From HV onward the same parts yield a second board with a dedicated process fluid.
        // Hidden sweat and sauna steam are optional: neither gates the machines that produce them.
        for (boolean batch : new boolean[] { false, true }) {
            var machine = batch ? GTRecipeTypes.CIRCUIT_ASSEMBLER_RECIPES : GTRecipeTypes.ASSEMBLER_RECIPES;
            int count = batch ? 2 : 1;

            machine.recipeBuilder(batch ? "zapizdosh_mainframe_batch" : "circuit_3_craft_zapizdosh_mainframe")
                    .inputItems(SkufItems.DODIK_CIRCUIT_ADVANCED, 2)
                    .inputItems(plate, SkufMaterials.crystallizedDodikSweat, 2)
                    .inputItems(CustomTags.TRANSISTORS, 4)
                    .inputFluids((batch ? SkufMaterials.hiddenSweat : SkufMaterials.condensedSweat).getFluid(500))
                    .outputItems(SkufItems.DODIK_CIRCUIT_EXTREME, count)
                    .duration(batch ? 400 : 300).EUt(GTValues.VA[GTValues.HV]).save(provider);

            machine.recipeBuilder(batch ? "correct_developer_schematic_batch" : "craft_correct_developer_schematic")
                    .inputItems(SkufItems.DODIK_CIRCUIT_EXTREME)
                    .inputItems(SkufItems.CHARRED_DEVELOPER_CIRCUIT)
                    .inputItems(gem, SkufMaterials.correctMatter)
                    .inputItems(GTItems.RANDOM_ACCESS_MEMORY, 2)
                    .inputFluids(batch ? SkufMaterials.warmVibeSteam.getFluid(1000) :
                            SkufMaterials.stabilizedVibe.getFluid(500))
                    .outputItems(SkufItems.CORRECT_DEVELOPER_SCHEMATIC, count)
                    .duration(batch ? 480 : 360).EUt(GTValues.VA[GTValues.EV]).save(provider);

            machine.recipeBuilder(batch ? "arturian_mainframe_batch" : "craft_arturian_mainframe")
                    .inputItems(SkufItems.CORRECT_DEVELOPER_SCHEMATIC, 2)
                    .inputItems(SkufItems.MYPOSHKO_SCRIPT)
                    .inputItems(plate, SkufMaterials.honestSteel, 8)
                    .inputItems(gem, SkufMaterials.correctMatter, 4)
                    .inputItems(GTItems.RANDOM_ACCESS_MEMORY, 8)
                    .inputFluids(batch ? SkufMaterials.coolantOfDenial.getFluid(1000) :
                            SkufMaterials.stabilizedVibe.getFluid(2000))
                    .outputItems(SkufItems.ARTURIAN_MAINFRAME, count)
                    .duration(batch ? 800 : 600).EUt(GTValues.VA[GTValues.IV]).save(provider);
        }
    }

    private static void machineCrafting(Consumer<FinishedRecipe> provider) {
        // ── Hulls: SMOLDERING_PUKAN in Assembler (LV -> UHV) ───────────────────
        // LV Smoldering Pukan (Assembler bonus: yields 2x compared to 1x on workbench)
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_smoldering_pukan_hull_lv")
                .inputItems(plate, SkufMaterials.honestSteel, 8)
                .inputItems(cableGtSingle, SkufMaterials.honestSteel, 1)
                .outputItems(SkufComponentMachines.SMOLDERING_PUKAN[GTValues.LV].asStack(2))
                .duration(100)
                .EUt(GTValues.VA[GTValues.LV])
                .save(provider);

        // MV Smoldering Pukan
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_smoldering_pukan_hull_mv")
                .inputItems(plate, SkufMaterials.pokhuit, 8)
                .inputItems(cableGtSingle, SkufMaterials.pokhuit, 1)
                .outputItems(SkufComponentMachines.SMOLDERING_PUKAN[GTValues.MV].asStack(1))
                .duration(100)
                .EUt(GTValues.VA[GTValues.MV])
                .save(provider);

        // HV Smoldering Pukan
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_smoldering_pukan_hull_hv")
                .inputItems(plate, SkufMaterials.crystallizedDodikSweat, 8)
                .inputItems(cableGtSingle, SkufMaterials.crystallizedDodikSweat, 1)
                .outputItems(SkufComponentMachines.SMOLDERING_PUKAN[GTValues.HV].asStack(1))
                .duration(100)
                .EUt(GTValues.VA[GTValues.HV])
                .save(provider);

        // EV Smoldering Pukan
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_smoldering_pukan_hull_ev")
                .inputItems(plate, GTMaterials.Titanium, 8)
                .inputItems(cableGtSingle, GTMaterials.Aluminium, 1)
                .outputItems(SkufComponentMachines.SMOLDERING_PUKAN[GTValues.EV].asStack(1))
                .duration(100)
                .EUt(GTValues.VA[GTValues.EV])
                .save(provider);

        // IV Smoldering Pukan
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_smoldering_pukan_hull_iv")
                .inputItems(plate, GTMaterials.TungstenSteel, 8)
                .inputItems(cableGtSingle, GTMaterials.Tungsten, 1)
                .outputItems(SkufComponentMachines.SMOLDERING_PUKAN[GTValues.IV].asStack(1))
                .duration(100)
                .EUt(GTValues.VA[GTValues.IV])
                .save(provider);

        // LuV Smoldering Pukan
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_smoldering_pukan_hull_luv")
                .inputItems(plate, GTMaterials.RhodiumPlatedPalladium, 8)
                .inputItems(cableGtSingle, GTMaterials.NiobiumTitanium, 1)
                .outputItems(SkufComponentMachines.SMOLDERING_PUKAN[GTValues.LuV].asStack(1))
                .duration(100)
                .EUt(GTValues.VA[GTValues.LuV])
                .save(provider);

        // ZPM Smoldering Pukan
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_smoldering_pukan_hull_zpm")
                .inputItems(plate, GTMaterials.Naquadah, 8)
                .inputItems(cableGtSingle, GTMaterials.VanadiumGallium, 1)
                .outputItems(SkufComponentMachines.SMOLDERING_PUKAN[GTValues.ZPM].asStack(1))
                .duration(100)
                .EUt(GTValues.VA[GTValues.ZPM])
                .save(provider);

        // UV Smoldering Pukan
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_smoldering_pukan_hull_uv")
                .inputItems(plate, GTMaterials.NaquadahAlloy, 8)
                .inputItems(cableGtSingle, GTMaterials.YttriumBariumCuprate, 1)
                .outputItems(SkufComponentMachines.SMOLDERING_PUKAN[GTValues.UV].asStack(1))
                .duration(100)
                .EUt(GTValues.VA[GTValues.UV])
                .save(provider);

        // UHV Smoldering Pukan
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_smoldering_pukan_hull_uhv")
                .inputItems(plate, GTMaterials.Neutronium, 8)
                .inputItems(cableGtSingle, GTMaterials.Europium, 1)
                .outputItems(SkufComponentMachines.SMOLDERING_PUKAN[GTValues.UHV].asStack(1))
                .duration(100)
                .EUt(GTValues.VA[GTValues.UHV])
                .save(provider);

        // ── LV Machines: dodik_circuit_basic + honestSteel cable ──────────────
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_normis_filtration_machine")
                .inputItems(SkufComponentMachines.SMOLDERING_PUKAN[GTValues.LV].asStack())
                .inputItems(dust, SkufMaterials.normieDust, 2)
                .inputItems(SkufItems.DODIK_CIRCUIT_BASIC)
                .inputItems(cableGtSingle, SkufMaterials.honestSteel)
                .outputItems(SkufSingleblockMachines.NORMIS_FILTRATION_MACHINE[GTValues.LV].asStack())
                .duration(200)
                .EUt(30)
                .save(provider);

        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_cnc_machine")
                .inputItems(SkufComponentMachines.SMOLDERING_PUKAN[GTValues.LV].asStack())
                .inputItems(SkufItems.CNC_BIT, 2)
                .inputItems(SkufItems.DODIK_CIRCUIT_BASIC)
                .inputItems(cableGtSingle, SkufMaterials.honestSteel)
                .outputItems(SkufSingleblockMachines.CNC_MACHINE[GTValues.LV].asStack())
                .duration(200)
                .EUt(30)
                .save(provider);

        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_pot_distillery")
                .inputItems(SkufComponentMachines.SMOLDERING_PUKAN[GTValues.LV].asStack())
                .inputItems(frameGt, SkufMaterials.skufit)
                .inputItems(SkufItems.DODIK_CIRCUIT_BASIC)
                .inputItems(cableGtSingle, SkufMaterials.honestSteel)
                .outputItems(SkufSingleblockMachines.POT_DISTILLERY[GTValues.LV].asStack())
                .duration(200)
                .EUt(30)
                .save(provider);

        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_vibe_stabilizer")
                .inputItems(SkufComponentMachines.SMOLDERING_PUKAN[GTValues.LV].asStack())
                .inputItems(frameGt, SkufMaterials.pokhuit)
                .inputItems(SkufItems.DODIK_CIRCUIT_BASIC)
                .inputItems(cableGtSingle, SkufMaterials.honestSteel)
                .outputItems(SkufSingleblockMachines.VIBE_STABILIZER[GTValues.LV].asStack())
                .duration(200)
                .EUt(30)
                .save(provider);

        // ── MV: dodik_circuit_advanced + pokhuit cable ────────────────────────
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_normis_filtration_machine_mv")
                .inputItems(SkufComponentMachines.SMOLDERING_PUKAN[GTValues.MV].asStack())
                .inputItems(dust, SkufMaterials.normieDust, 2)
                .inputItems(SkufItems.DODIK_CIRCUIT_ADVANCED)
                .inputItems(cableGtSingle, SkufMaterials.pokhuit)
                .outputItems(SkufSingleblockMachines.NORMIS_FILTRATION_MACHINE[GTValues.MV].asStack())
                .duration(200)
                .EUt(120)
                .save(provider);

        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_cnc_machine_mv")
                .inputItems(SkufComponentMachines.SMOLDERING_PUKAN[GTValues.MV].asStack())
                .inputItems(SkufItems.CNC_BIT, 2)
                .inputItems(SkufItems.DODIK_CIRCUIT_ADVANCED)
                .inputItems(cableGtSingle, SkufMaterials.pokhuit)
                .outputItems(SkufSingleblockMachines.CNC_MACHINE[GTValues.MV].asStack())
                .duration(200)
                .EUt(120)
                .save(provider);

        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_pot_distillery_mv")
                .inputItems(SkufComponentMachines.SMOLDERING_PUKAN[GTValues.MV].asStack())
                .inputItems(frameGt, SkufMaterials.skufit)
                .inputItems(SkufItems.DODIK_CIRCUIT_ADVANCED)
                .inputItems(cableGtSingle, SkufMaterials.pokhuit)
                .outputItems(SkufSingleblockMachines.POT_DISTILLERY[GTValues.MV].asStack())
                .duration(200)
                .EUt(120)
                .save(provider);

        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_vibe_stabilizer_mv")
                .inputItems(SkufComponentMachines.SMOLDERING_PUKAN[GTValues.MV].asStack())
                .inputItems(plate, SkufMaterials.correctMatter)
                .inputItems(frameGt, SkufMaterials.pokhuit)
                .inputItems(SkufItems.DODIK_CIRCUIT_ADVANCED)
                .inputItems(cableGtSingle, SkufMaterials.pokhuit)
                .outputItems(SkufSingleblockMachines.VIBE_STABILIZER[GTValues.MV].asStack())
                .duration(600)
                .EUt(120)
                .save(provider);

        // ── HV: dodik_circuit_extreme + crystallizedDodikSweat cable ──────────
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_normis_filtration_machine_hv")
                .inputItems(SkufComponentMachines.SMOLDERING_PUKAN[GTValues.HV].asStack())
                .inputItems(dust, SkufMaterials.normieDust, 2)
                .inputItems(SkufItems.DODIK_CIRCUIT_EXTREME)
                .inputItems(cableGtSingle, SkufMaterials.crystallizedDodikSweat)
                .outputItems(SkufSingleblockMachines.NORMIS_FILTRATION_MACHINE[GTValues.HV].asStack())
                .duration(200)
                .EUt(480)
                .save(provider);

        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_cnc_machine_hv")
                .inputItems(SkufComponentMachines.SMOLDERING_PUKAN[GTValues.HV].asStack())
                .inputItems(SkufItems.CNC_BIT, 2)
                .inputItems(SkufItems.DODIK_CIRCUIT_EXTREME)
                .inputItems(cableGtSingle, SkufMaterials.crystallizedDodikSweat)
                .outputItems(SkufSingleblockMachines.CNC_MACHINE[GTValues.HV].asStack())
                .duration(200)
                .EUt(480)
                .save(provider);

        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_pot_distillery_hv")
                .inputItems(SkufComponentMachines.SMOLDERING_PUKAN[GTValues.HV].asStack())
                .inputItems(frameGt, SkufMaterials.skufit)
                .inputItems(SkufItems.DODIK_CIRCUIT_EXTREME)
                .inputItems(cableGtSingle, SkufMaterials.crystallizedDodikSweat)
                .outputItems(SkufSingleblockMachines.POT_DISTILLERY[GTValues.HV].asStack())
                .duration(200)
                .EUt(480)
                .save(provider);

        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_vibe_stabilizer_hv")
                .inputItems(SkufComponentMachines.SMOLDERING_PUKAN[GTValues.HV].asStack())
                .inputItems(plate, SkufMaterials.correctMatter)
                .inputItems(frameGt, SkufMaterials.pokhuit)
                .inputItems(SkufItems.DODIK_CIRCUIT_EXTREME)
                .inputItems(cableGtSingle, SkufMaterials.crystallizedDodikSweat)
                .outputItems(SkufSingleblockMachines.VIBE_STABILIZER[GTValues.HV].asStack())
                .duration(600)
                .EUt(480)
                .save(provider);

        // Four panels per casing keep the shell affordable.
        GTRecipeTypes.MIXER_RECIPES.recipeBuilder("craft_proval_concrete")
                .inputItems(dust, SkufMaterials.chelyabinskShale, 4)
                .inputItems(dust, SkufMaterials.honestSteel, 1)
                .inputItems(com.gregtechceu.gtceu.common.data.GTBlocks.CASING_STEEL_SOLID.asItem(), 1)
                .outputItems(SkufBlocks.CASING_PROVAL_CONCRETE, 4)
                .duration(100)
                .EUt(GTValues.VA[GTValues.HV])
                .save(provider);
    }

    private static void productionChain(Consumer<FinishedRecipe> provider) {
        SkufRecipeTypes.NORMIS_FILTRATION_RECIPES.recipeBuilder("normie_dust_from_trash")
                .inputItems(Items.ROTTEN_FLESH)
                .outputItems(dust, SkufMaterials.normieDust)
                .outputFluids(SkufMaterials.sweat.getFluid(100))
                .duration(160)
                .EUt(16)
                .save(provider);

        GTRecipeTypes.ALLOY_SMELTER_RECIPES.recipeBuilder("honest_steel_alloy")
                .inputItems(ingot, SkufMaterials.skufit)
                .inputItems(dust, SkufMaterials.normieDust, 2)
                .outputItems(ingot, SkufMaterials.honestSteel, 2)
                .duration(240)
                .EUt(30)
                .save(provider);

        GTRecipeTypes.MIXER_RECIPES.recipeBuilder("jizhnyak_from_normie")
                .inputItems(dust, SkufMaterials.normieDust)
                .inputFluids(SkufMaterials.sweat.getFluid(1000))
                .inputFluids(SkufMaterials.puffSmoke.getFluid(1000))
                .outputFluids(SkufMaterials.jizhnyak.getFluid(2000))
                .duration(180)
                .EUt(30)
                .save(provider);

        SkufRecipeTypes.POT_DISTILLERY_RECIPES.recipeBuilder("jizhnyak_distillation")
                .inputFluids(SkufMaterials.jizhnyak.getFluid(1000))
                .outputItems(dust, SkufMaterials.correctMatter)
                .outputFluids(SkufMaterials.puffSmoke.getFluid(500))
                .duration(260)
                .EUt(48)
                .save(provider);

        GTRecipeTypes.AUTOCLAVE_RECIPES.recipeBuilder("correct_matter_crystallization")
                .inputItems(dust, SkufMaterials.correctMatter)
                .inputFluids(GTMaterials.Water.getFluid(250))
                .outputItems(gem, SkufMaterials.correctMatter)
                .duration(400)
                .EUt(60)
                .save(provider);

        // Cheap MV teaser kept tiny — canonical ural_isotope is Chelyabinsk Proval (HV).
        GTRecipeTypes.CENTRIFUGE_RECIPES.recipeBuilder("ural_isotope_extraction")
                .inputFluids(SkufMaterials.jizhnyak.getFluid(4000))
                .circuitMeta(2)
                .outputItems(dust, SkufMaterials.uralIsotope)
                .outputFluids(SkufMaterials.sweat.getFluid(500))
                .duration(1200)
                .EUt(120)
                .save(provider);

        SkufRecipeTypes.CNC_RECIPES.recipeBuilder("cnc_bit_from_rod")
                .inputItems(rod, SkufMaterials.honestSteel)
                .circuitMeta(1)
                .outputItems(SkufItems.CNC_BIT, 2)
                .duration(120)
                .EUt(16)
                .save(provider);

        SkufRecipeTypes.CNC_RECIPES.recipeBuilder("cnc_cutter_assembly")
                .inputItems(SkufItems.CNC_BIT, 2)
                .inputItems(plate, SkufMaterials.honestSteel)
                .circuitMeta(2)
                .outputItems(SkufItems.CNC_CUTTER)
                .duration(200)
                .EUt(30)
                .save(provider);

        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("pravilnaya_vesh_assembly")
                .inputItems(gem, SkufMaterials.correctMatter, 2)
                .inputItems(plate, SkufMaterials.honestSteel, 2)
                .inputItems(SkufItems.CNC_CUTTER)
                .inputFluids(SkufMaterials.stabilizedVibe.getFluid(250))
                .inputItems(SkufItems.DODIK_CIRCUIT_ADVANCED)
                .outputItems(SkufItems.PRAVILNAYA_VESH)
                .duration(600)
                .EUt(120)
                .save(provider);
    }

    private static void stabilizerChain(Consumer<FinishedRecipe> provider) {
        SkufRecipeTypes.VIBE_STABILIZER_RECIPES.recipeBuilder("stabilized_vibe_synthesis")
                .inputItems(dust, SkufMaterials.correctMatter)
                .inputFluids(SkufMaterials.sweat.getFluid(1000))
                .outputFluids(SkufMaterials.stabilizedVibe.getFluid(1000))
                .duration(240)
                .EUt(48)
                .save(provider);

        GTRecipeTypes.AUTOCLAVE_RECIPES.recipeBuilder("vibe_infused_crystallization")
                .inputItems(dust, SkufMaterials.correctMatter, 2)
                .inputFluids(SkufMaterials.stabilizedVibe.getFluid(1000))
                .outputItems(gem, SkufMaterials.correctMatter, 3)
                .duration(300)
                .EUt(60)
                .save(provider);
    }

    private static void recyclingChain(Consumer<FinishedRecipe> provider) {
        GTRecipeTypes.CENTRIFUGE_RECIPES.recipeBuilder("slag_ignore_from_centrifuge")
                .inputFluids(SkufMaterials.zhizhnyakLoss.getFluid(1000))
                .circuitMeta(5)
                .outputItems(dust, SkufMaterials.slagIgnore)
                .outputFluids(SkufMaterials.puffSmoke.getFluid(250))
                .duration(200)
                .EUt(GTValues.VA[GTValues.MV])
                .save(provider);

        GTRecipeTypes.CENTRIFUGE_RECIPES.recipeBuilder("reclaim_zhizhnyak_loss")
                .inputFluids(SkufMaterials.zhizhnyakLoss.getFluid(1000))
                .circuitMeta(4)
                .outputFluids(SkufMaterials.sweat.getFluid(400))
                .outputItems(dust, SkufMaterials.normieDust)
                .duration(220)
                .EUt(60)
                .save(provider);

        GTRecipeTypes.ARC_FURNACE_RECIPES.recipeBuilder("burn_capacitor")
                .inputItems(SkufItems.CAPACITOR)
                .inputFluids(SkufMaterials.puffSmoke.getFluid(2000))
                .outputItems(SkufItems.BURNT_CAPACITOR)
                .duration(120)
                .EUt(90)
                .save(provider);

        GTRecipeTypes.ARC_FURNACE_RECIPES.recipeBuilder("repair_burnt_capacitor")
                .inputItems(SkufItems.BURNT_CAPACITOR.asStack(2))
                .inputFluids(SkufMaterials.condensedSweat.getFluid(250))
                .outputItems(ingot, SkufMaterials.honestSteel)
                .duration(200)
                .EUt(90)
                .save(provider);

        // P0-A': honest fallback until Burning Pukan drops debris. Fluid required —
        // ARC recipes without fluid often fail to register / show in JEI (cf. burn_capacitor).
        GTRecipeTypes.ARC_FURNACE_RECIPES.recipeBuilder("burnt_cable_debris_from_arc")
                .inputItems(cableGtSingle, SkufMaterials.honestSteel, 2)
                .inputFluids(SkufMaterials.puffSmoke.getFluid(500))
                .outputItems(SkufItems.BURNT_CABLE_DEBRIS.asStack(2))
                .duration(120)
                .EUt(30)
                .save(provider);

        // Solid-only maceration (MACERATOR_RECIPES has 0 fluid outputs; gas recovery is in
        // centrifuge_burnt_cable_debris)
        GTRecipeTypes.MACERATOR_RECIPES.recipeBuilder("repair_burnt_cable_debris")
                .inputItems(SkufItems.BURNT_CABLE_DEBRIS.asStack(3))
                .outputItems(dust, SkufMaterials.normieDust, 2)
                .duration(180)
                .EUt(48)
                .save(provider);

        // SKU-69: defective_meaning recycling
        GTRecipeTypes.CENTRIFUGE_RECIPES.recipeBuilder("recycle_defective_meaning")
                .inputItems(dust, SkufMaterials.defectiveMeaning, 2)
                .outputItems(dust, SkufMaterials.normieDust, 1)
                .outputItems(dust, SkufMaterials.slagIgnore, 1)
                .duration(120)
                .EUt(GTValues.VA[GTValues.HV])
                .save(provider);
    }

    private static void myposhkoChain(Consumer<FinishedRecipe> provider) {
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_myposhko_script")
                .inputItems(dust, SkufMaterials.normieDust, 2)
                .inputItems(gem, SkufMaterials.correctMatter)
                .inputFluids(SkufMaterials.stabilizedVibe.getFluid(250))
                .inputItems(SkufItems.DODIK_CIRCUIT_ADVANCED)
                .outputItems(SkufItems.MYPOSHKO_SCRIPT)
                .duration(160)
                .EUt(48)
                .save(provider);

        GTRecipeTypes.CHEMICAL_RECIPES.recipeBuilder("comfort_technical_tears")
                .inputItems(dust, SkufMaterials.technicalTears, 2)
                .inputFluids(SkufMaterials.stabilizedVibe.getFluid(500))
                .outputItems(dust, SkufMaterials.normieDust)
                .outputFluids(SkufMaterials.puffSmoke.getFluid(250))
                .duration(220)
                .EUt(120)
                .save(provider);
    }

    private static void saunaChain(Consumer<FinishedRecipe> provider) {
        // EMI/JEI info recipe — base rate at EV with no Tilt machines inside; see recipe type tooltips.
        SkufRecipeTypes.SAUNA_EGORA_RECIPES.recipeBuilder("warm_vibe_steam")
                .inputFluids(GTMaterials.Water.getFluid(SaunaEgoraMachine.STEAM_BASE_MB))
                .outputFluids(SkufMaterials.warmVibeSteam.getFluid(SaunaEgoraMachine.STEAM_BASE_MB))
                .duration(20)
                .EUt(GTValues.VA[GTValues.EV])
                .save(provider);

        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_egor_core")
                .inputItems(gem, SkufMaterials.correctMatter, 2)
                .inputItems(plate, SkufMaterials.honestSteel, 4)
                .inputFluids(SkufMaterials.stabilizedVibe.getFluid(1000))
                .circuitMeta(8)
                .outputItems(SkufItems.EGOR_CORE)
                .duration(400)
                .EUt(1920)
                .save(provider);

        GTRecipeTypes.CENTRIFUGE_RECIPES.recipeBuilder("condense_warm_vibe_steam")
                .inputFluids(SkufMaterials.warmVibeSteam.getFluid(1500))
                .outputFluids(GTMaterials.Water.getFluid(1000))
                .outputFluids(SkufMaterials.ugarGas.getFluid(250))
                .duration(100)
                .EUt(GTValues.VA[GTValues.EV])
                .save(provider);

        GTRecipeTypes.CHEMICAL_RECIPES.recipeBuilder("brew_coolant_of_denial")
                .inputItems(dust, SkufMaterials.technicalTears, 2)
                .inputItems(dust, SkufMaterials.pokhuit, 1)
                .inputFluids(GTMaterials.Water.getFluid(1000))
                .outputFluids(SkufMaterials.coolantOfDenial.getFluid(1000))
                .duration(160)
                .EUt(480)
                .save(provider);

        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_sauna_egora")
                .inputItems(SkufItems.EGOR_CORE)
                .inputItems(SkufItems.NORMIS_SINGULARITY, 2)
                .inputItems(frameGt, SkufMaterials.pokhuit, 4)
                .inputFluids(SkufMaterials.stabilizedVibe.getFluid(2000))
                .circuitMeta(8)
                .outputItems(SkufMultiblockMachines.SAUNA_EGORA.asStack())
                .duration(600)
                .EUt(GTValues.VA[GTValues.EV])
                .save(provider);
    }

    private static void gameplayBreakdownChain(Consumer<FinishedRecipe> provider) {
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_capacitor")
                .inputItems(plate, SkufMaterials.honestSteel, 2)
                .inputItems(dust, SkufMaterials.pokhuit, 1)
                .circuitMeta(4)
                .outputItems(SkufItems.CAPACITOR)
                .duration(160)
                .EUt(GTValues.VA[GTValues.MV])
                .save(provider);

        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_broken_monitor_block")
                .inputItems(SkufItems.BURNT_CAPACITOR, 1)
                .inputItems(dust, SkufMaterials.normieDust, 2)
                .inputItems(plate, SkufMaterials.honestSteel, 1)
                .inputItems(gem, SkufMaterials.correctMatter)
                .inputItems(Items.GLASS, 4)
                .circuitMeta(7)
                .outputItems(SkufBlocks.brokenMonitorBlock().asStack(4))
                .duration(300)
                .EUt(GTValues.VA[GTValues.HV])
                .save(provider);

        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_charred_developer_circuit")
                .inputItems(SkufItems.DODIK_CIRCUIT_ADVANCED)
                .inputItems(dust, SkufMaterials.slagIgnore)
                .inputFluids(SkufMaterials.stabilizedVibe.getFluid(100))
                .circuitMeta(5)
                .outputItems(SkufItems.CHARRED_DEVELOPER_CIRCUIT)
                .duration(200)
                .EUt(GTValues.VA[GTValues.HV])
                .save(provider);

        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_demo")
                .inputItems(SkufItems.CHARRED_DEVELOPER_CIRCUIT)
                .inputItems(SkufItems.MYPOSHKO_SCRIPT)
                .inputItems(dust, SkufMaterials.normieDust, 2)
                .inputFluids(SkufMaterials.stabilizedVibe.getFluid(250))
                .circuitMeta(9)
                .outputItems(SkufItems.DEMO)
                .duration(160)
                .EUt(GTValues.VA[GTValues.HV])
                .save(provider);

        SkufRecipeTypes.RAZBOR_GEYMPLAYA_RECIPES.recipeBuilder("demo_to_technical_tears")
                .inputItems(SkufItems.DEMO)
                .outputFluids(SkufMaterials.technicalTears.getFluid(1000))
                .duration(240)
                .EUt(GTValues.VA[GTValues.HV])
                .save(provider);

        GTRecipeTypes.CENTRIFUGE_RECIPES.recipeBuilder("dry_technical_tears")
                .inputFluids(SkufMaterials.technicalTears.getFluid(500))
                .outputItems(dust, SkufMaterials.technicalTears)
                .outputFluids(GTMaterials.Water.getFluid(250))
                .duration(160)
                .EUt(GTValues.VA[GTValues.HV])
                .save(provider);

        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_razbor_geympleya")
                .inputItems(SkufItems.DEMO)
                .inputItems(SkufItems.MYPOSHKO_SCRIPT)
                .inputItems(SkufItems.CHARRED_DEVELOPER_CIRCUIT, 2)
                .inputItems(SkufItems.BURNT_CABLE_DEBRIS, 4)
                .inputFluids(SkufMaterials.puffSmoke.getFluid(2000))
                .circuitMeta(12)
                .outputItems(SkufMultiblockMachines.RAZBOR_GEYMPLAYA.asStack())
                .duration(600)
                .EUt(GTValues.VA[GTValues.HV])
                .save(provider);
    }

    /** SKU-30: Chelyabinsk Proval — HV sinkhole: shale + dense jizhnyak → ural isotope. */
    private static void chelyabinskProvalChain(Consumer<FinishedRecipe> provider) {
        SkufRecipeTypes.CHELYABINSK_PROVAL_RECIPES.recipeBuilder("ural_isotope_from_proval")
                .inputItems(dust, SkufMaterials.chelyabinskShale, 4)
                .inputItems(dust, SkufMaterials.normieDust)
                .inputFluids(SkufMaterials.denseJizhnyak.getFluid(1000))
                .outputItems(dust, SkufMaterials.uralIsotope, 2)
                .chancedOutput(dust, SkufMaterials.slagIgnore, 7000, 0)
                .duration(400)
                .EUt(480)
                .save(provider);

        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_chelyabinsk_proval")
                .inputItems(SkufBlocks.CASING_PROVAL_CONCRETE, 8)
                .inputItems(frameGt, SkufMaterials.pokhuit, 4)
                .inputItems(SkufItems.DODIK_CIRCUIT_ADVANCED, 2)
                .inputItems(dust, SkufMaterials.chelyabinskShale, 16)
                .inputFluids(SkufMaterials.denseJizhnyak.getFluid(2000))
                .circuitMeta(8)
                .outputItems(SkufMultiblockMachines.CHELYABINSK_PROVAL.asStack())
                .duration(600)
                .EUt(GTValues.VA[GTValues.HV])
                .save(provider);
    }

    private static void endgameChain(Consumer<FinishedRecipe> provider) {
        GTRecipeTypes.CENTRIFUGE_RECIPES.recipeBuilder("condense_dense_jizhnyak")
                .inputFluids(SkufMaterials.jizhnyak.getFluid(2000))
                .circuitMeta(3)
                .outputFluids(SkufMaterials.denseJizhnyak.getFluid(1000))
                .outputFluids(SkufMaterials.zhizhnyakLoss.getFluid(500))
                .duration(160)
                .EUt(120)
                .save(provider);

        GTRecipeTypes.CHEMICAL_RECIPES.recipeBuilder("synthesize_padik_noble_gas")
                .inputFluids(SkufMaterials.denseJizhnyak.getFluid(1000))
                .inputFluids(SkufMaterials.stabilizedVibe.getFluid(200))
                .outputFluids(SkufMaterials.padikNobleGas.getFluid(500))
                .outputItems(dust, SkufMaterials.normieDust, 1)
                .duration(200)
                .EUt(1920)
                .save(provider);

        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("compress_normis_singularity")
                .inputItems(dust, SkufMaterials.normieDust, 16)
                .inputItems(dust, SkufMaterials.slagIgnore, 4)
                .circuitMeta(16)
                .outputItems(SkufItems.NORMIS_SINGULARITY)
                .duration(400)
                .EUt(1920)
                .save(provider);

        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_antizoomer_core")
                .inputItems(gem, SkufMaterials.correctMatter, 2)
                .inputItems(plate, SkufMaterials.honestSteel, 2)
                .inputItems(dust, SkufMaterials.uralIsotope, 4)
                .circuitMeta(10)
                .outputItems(SkufItems.ANTIZOOMER_CORE)
                .duration(300)
                .EUt(GTValues.VA[GTValues.EV])
                .save(provider);

        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_absolute_pohuit")
                .inputItems(SkufItems.PRAVILNAYA_VESH)
                .inputItems(dust, SkufMaterials.uralIsotope, 2)
                .inputItems(SkufItems.ANTIZOOMER_CORE)
                .inputItems(SkufItems.CORRECT_DEVELOPER_SCHEMATIC)
                .inputFluids(SkufMaterials.stabilizedVibe.getFluid(1000))
                .circuitMeta(12)
                .outputItems(SkufItems.ABSOLUTE_POHUIT)
                .duration(600)
                .EUt(GTValues.VA[GTValues.IV])
                .save(provider);

        GTRecipeTypes.CHEMICAL_RECIPES.recipeBuilder("craft_correct_matter_microcapsule")
                .inputItems(gem, SkufMaterials.correctMatter, 1)
                .inputFluids(SkufMaterials.denseJizhnyak.getFluid(500))
                .inputFluids(SkufMaterials.padikNobleGas.getFluid(250))
                .outputItems(SkufItems.CORRECT_MATTER_MICROCAPSULE)
                .duration(200)
                .EUt(1920)
                .save(provider);

        // SKU-74: compress_vibe_singularity (AUTOCLAVE_RECIPES accepts 1 fluid input — matches quest 8.1)
        GTRecipeTypes.AUTOCLAVE_RECIPES.recipeBuilder("compress_vibe_singularity")
                .inputItems(gem, SkufMaterials.correctMatter, 2)
                .inputFluids(SkufMaterials.stabilizedVibe.getFluid(16000))
                .outputItems(SkufItems.VIBE_SINGULARITY)
                .duration(800)
                .EUt(GTValues.V[GTValues.ZPM])
                .save(provider);

        // SKU-74: craft_factory_order_core
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_factory_order_core")
                .inputItems(SkufItems.VIBE_SINGULARITY, 1)
                .inputItems(gem, SkufMaterials.correctMatter, 4)
                .inputItems(plate, SkufMaterials.honestSteel, 8)
                .inputItems(SkufItems.DODIK_CIRCUIT_EXTREME, 1)
                .outputItems(SkufItems.FACTORY_ORDER_CORE)
                .duration(600)
                .EUt(GTValues.V[GTValues.ZPM])
                .save(provider);
    }

    private static void sweatProcessing(Consumer<FinishedRecipe> provider) {
        // condensed_sweat source: concentrate raw sweat (also feeds repair_burnt_capacitor)
        GTRecipeTypes.CENTRIFUGE_RECIPES.recipeBuilder("condense_sweat")
                .inputFluids(SkufMaterials.sweat.getFluid(1000))
                .circuitMeta(1)
                .outputFluids(SkufMaterials.condensedSweat.getFluid(250))
                .outputFluids(GTMaterials.Water.getFluid(750))
                .duration(120)
                .EUt(24)
                .save(provider);

        // crystallized_dodik_sweat (HV conductor) source: crystallize condensed sweat
        // around a correct_matter seed. Gates the HV cable behind MV chemistry.
        GTRecipeTypes.CHEMICAL_RECIPES.recipeBuilder("crystallize_dodik_sweat")
                .inputItems(dust, SkufMaterials.correctMatter)
                .inputFluids(SkufMaterials.condensedSweat.getFluid(1000))
                .circuitMeta(2)
                .outputItems(dust, SkufMaterials.crystallizedDodikSweat, 2)
                .duration(200)
                .EUt(GTValues.VA[GTValues.MV])
                .save(provider);

        // ugar gas scrubber: ugar gas + water -> diluted sweat (EV+)
        GTRecipeTypes.CHEMICAL_RECIPES.recipeBuilder("ugar_gas_scrubber")
                .inputFluids(SkufMaterials.ugarGas.getFluid(1000))
                .inputFluids(GTMaterials.Water.getFluid(500))
                .outputFluids(SkufMaterials.dilutedSweat.getFluid(1500))
                .duration(160)
                .EUt(GTValues.VA[GTValues.EV])
                .save(provider);

        GTRecipeTypes.CHEMICAL_RECIPES.recipeBuilder("hide_sweat_with_denial")
                .inputFluids(SkufMaterials.sweat.getFluid(1000))
                .inputFluids(SkufMaterials.coolantOfDenial.getFluid(500))
                .outputFluids(SkufMaterials.hiddenSweat.getFluid(1000))
                .duration(240)
                .EUt(GTValues.VA[GTValues.HV])
                .save(provider);

        // SKU-18: hidden_sweat consumer -> purified into stabilized_vibe + slag_ignore
        SkufRecipeTypes.VIBE_STABILIZER_RECIPES.recipeBuilder("process_hidden_sweat")
                .inputFluids(SkufMaterials.hiddenSweat.getFluid(1000))
                .inputItems(dust, SkufMaterials.normieDust, 2)
                .outputFluids(SkufMaterials.stabilizedVibe.getFluid(2000))
                .outputItems(dust, SkufMaterials.slagIgnore, 1)
                .duration(200)
                .EUt(GTValues.VA[GTValues.HV])
                .save(provider);

        // SKU-18: ugar_gas source from centrifuging burnt cable debris (centrifuge supports fluid outputs)
        GTRecipeTypes.CENTRIFUGE_RECIPES.recipeBuilder("centrifuge_burnt_cable_debris")
                .inputItems(SkufItems.BURNT_CABLE_DEBRIS, 3)
                .outputItems(dust, SkufMaterials.normieDust, 2)
                .outputFluids(SkufMaterials.ugarGas.getFluid(500))
                .duration(120)
                .EUt(GTValues.VA[GTValues.LV])
                .save(provider);

        // SKU-18: ugar_gas source from distilling puff_smoke in Pot Distillery
        SkufRecipeTypes.POT_DISTILLERY_RECIPES.recipeBuilder("distill_puff_smoke_to_ugar_gas")
                .inputFluids(SkufMaterials.puffSmoke.getFluid(1000))
                .outputFluids(SkufMaterials.ugarGas.getFluid(500))
                .duration(160)
                .EUt(GTValues.VA[GTValues.LV])
                .save(provider);
    }

    private static void vanillaCrafting(Consumer<FinishedRecipe> provider) {
        // ── Hulls: smoldering_pukan (LV bootstrap only) ──────────────────────
        VanillaRecipeHelper.addShapedRecipe(provider, true, "hull_smoldering_pukan_lv",
                SkufComponentMachines.SMOLDERING_PUKAN[GTValues.LV].asStack(),
                "PPP", "PCP", "PPP",
                'P', ChemicalHelper.get(plate, SkufMaterials.honestSteel),
                'C', ChemicalHelper.get(cableGtSingle, SkufMaterials.honestSteel));

        // GT's 'f' is a file. Hand filing gives one bit, the CNC gives two per rod.
        VanillaRecipeHelper.addShapedRecipe(provider, "cnc_bit_by_hand",
                SkufItems.CNC_BIT.asStack(),
                "fR",
                'R', ChemicalHelper.get(rod, SkufMaterials.honestSteel));

        // ── LV Machines (Bootstrap only) ──────────────────────────────────────
        // LV CNC Machine
        VanillaRecipeHelper.addShapedRecipe(provider, true, "machine_cnc_lv",
                SkufSingleblockMachines.CNC_MACHINE[GTValues.LV].asStack(),
                " C ", "BHB", " S ",
                'C', SkufItems.DODIK_CIRCUIT_BASIC.asStack(),
                'B', ChemicalHelper.get(cableGtSingle, SkufMaterials.honestSteel),
                'H', SkufComponentMachines.SMOLDERING_PUKAN[GTValues.LV].asStack(),
                'S', SkufItems.CNC_BIT.asStack());

        // LV Normis Filtration
        VanillaRecipeHelper.addShapedRecipe(provider, true, "machine_normis_filtration_lv",
                SkufSingleblockMachines.NORMIS_FILTRATION_MACHINE[GTValues.LV].asStack(),
                " C ", "BHB", " S ",
                'C', SkufItems.DODIK_CIRCUIT_BASIC.asStack(),
                'B', ChemicalHelper.get(cableGtSingle, SkufMaterials.honestSteel),
                'H', SkufComponentMachines.SMOLDERING_PUKAN[GTValues.LV].asStack(),
                'S', ChemicalHelper.get(dust, SkufMaterials.normieDust));

        // LV Pot Distillery
        VanillaRecipeHelper.addShapedRecipe(provider, true, "machine_pot_distillery_lv",
                SkufSingleblockMachines.POT_DISTILLERY[GTValues.LV].asStack(),
                " C ", "BHB", " S ",
                'C', SkufItems.DODIK_CIRCUIT_BASIC.asStack(),
                'B', ChemicalHelper.get(cableGtSingle, SkufMaterials.honestSteel),
                'H', SkufComponentMachines.SMOLDERING_PUKAN[GTValues.LV].asStack(),
                'S', ChemicalHelper.get(frameGt, SkufMaterials.skufit));

        // LV Vibe Stabilizer
        VanillaRecipeHelper.addShapedRecipe(provider, true, "machine_vibe_stabilizer_lv",
                SkufSingleblockMachines.VIBE_STABILIZER[GTValues.LV].asStack(),
                " C ", "BHB", " S ",
                'C', SkufItems.DODIK_CIRCUIT_BASIC.asStack(),
                'B', ChemicalHelper.get(cableGtSingle, SkufMaterials.honestSteel),
                'H', SkufComponentMachines.SMOLDERING_PUKAN[GTValues.LV].asStack(),
                'S', ChemicalHelper.get(frameGt, SkufMaterials.pokhuit));
    }

    private static void skufizatorChain(Consumer<FinishedRecipe> provider) {
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("craft_skufizator")
                .inputItems(SkufItems.MYPOSHKO_SCRIPT)
                .inputItems(SkufItems.PRAVILNAYA_VESH, 2)
                .inputItems(frameGt, SkufMaterials.skufit, 4)
                .inputFluids(SkufMaterials.zhizhnyakLoss.getFluid(2000))
                .circuitMeta(6)
                .outputItems(SkufMultiblockMachines.SKUFIZATOR.asStack())
                .duration(600)
                .EUt(GTValues.VA[GTValues.MV])
                .save(provider);

        SkufRecipeTypes.SKUFIZATION_RECIPES.recipeBuilder("pokhuit_from_skufit")
                .inputItems(ingot, SkufMaterials.skufit)
                .inputFluids(SkufMaterials.sweat.getFluid(250))
                .outputItems(ingot, SkufMaterials.pokhuit, 2)
                .duration(120)
                .EUt(48)
                .save(provider);
    }
}
