package com.arturgpt.skufaddon.common.data;

import com.gregtechceu.gtceu.common.data.GTItems;
import com.gregtechceu.gtceu.common.data.GTMaterials;
import com.gregtechceu.gtceu.common.data.GTRecipeTypes;

import net.minecraft.data.recipes.FinishedRecipe;
import net.minecraft.world.item.Items;

import java.util.function.Consumer;

import static com.arturgpt.skufaddon.common.config.SkufBalanceConfig.*;
import static com.arturgpt.skufaddon.common.data.SkufItems.*;
import static com.arturgpt.skufaddon.common.data.SkufMaterials.*;
import static com.gregtechceu.gtceu.api.GTValues.*;
import static com.gregtechceu.gtceu.api.data.tag.TagPrefix.*;

final class EndgameRecipes {

    private EndgameRecipes() {}

    static void init(Consumer<FinishedRecipe> out) {
        var assembler = GTRecipeTypes.ASSEMBLER_RECIPES;
        assembler.recipeBuilder("late_collision_casing").inputItems(SkufBlocks.CASING_POHUIT_REINFORCED, 4)
                .inputItems(plate, GTMaterials.RhodiumPlatedPalladium, 3).inputItems(Items.GLASS_PANE, 2)
                .inputItems(dust, slagIgnore).circuitMeta(11)
                .inputFluids(memeticResin.getFluid(250)).outputItems(SkufBlocks.COLLISION_CASING, 8)
                .duration(160).EUt(VA[LuV]).save(out);
        assembler.recipeBuilder("late_silence_casing").inputItems(SkufBlocks.CASING_POHUIT_REINFORCED, 4)
                .inputItems(plate, GTMaterials.NaquadahAlloy, 3).inputItems(plate, GTMaterials.Rubber, 2)
                .inputItems(dust, normieDust, 2).circuitMeta(12)
                .inputFluids(liquidPrime.getFluid(250)).outputItems(SkufBlocks.SILENCE_CASING, 8)
                .duration(160).EUt(VA[ZPM]).save(out);
        assembler.recipeBuilder("late_silence_lattice").inputItems(frameGt, pokhuit, 4)
                .inputItems(plate, GTMaterials.TungstenSteel, 3).inputItems(wireFine, GTMaterials.Copper, 8)
                .inputItems(Items.REDSTONE, 2).circuitMeta(13)
                .inputFluids(liquidPrime.getFluid(250)).outputItems(SkufBlocks.SILENCE_LATTICE, 8)
                .duration(160).EUt(VA[ZPM]).save(out);
        assembler.recipeBuilder("late_factory_casing").inputItems(SkufBlocks.CASING_POHUIT_REINFORCED, 4)
                .inputItems(plate, GTMaterials.NaquadahAlloy, 3).inputItems(Items.IRON_BARS, 4)
                .inputItems(LATRINE_SEDIMENT, 2).circuitMeta(14)
                .inputFluids(strictVibe.getFluid(250)).outputItems(SkufBlocks.FACTORY_CASING, 8)
                .duration(160).EUt(VA[UV]).save(out);
        assembler.recipeBuilder("late_heart_conduit").inputItems(frameGt, pokhuit, 4)
                .inputItems(plate, GTMaterials.RhodiumPlatedPalladium, 2)
                .inputItems(pipeSmallFluid, GTMaterials.StainlessSteel, 2).inputItems(Items.REDSTONE, 4).circuitMeta(15)
                .inputFluids(strictVibe.getFluid(250)).outputItems(SkufBlocks.HEART_CONDUIT, 8)
                .duration(160).EUt(VA[UV]).save(out);
        assembler.recipeBuilder("late_checkpoint_casing").inputItems(SkufBlocks.CASING_POHUIT_REINFORCED, 4)
                .inputItems(plate, GTMaterials.TungstenSteel, 3).inputItems(Items.STONE_BRICKS, 4)
                .inputItems(Items.IRON_BARS, 2).circuitMeta(16)
                .inputFluids(villageSilence.getFluid(250)).outputItems(SkufBlocks.CHECKPOINT_CASING, 16)
                .duration(160).EUt(VA[UV]).save(out);
        assembler.recipeBuilder("late_dusk_lantern").inputItems(Items.GLOWSTONE, 8)
                .inputItems(plate, GTMaterials.Gold, 2).inputItems(Items.GLASS_PANE, 8)
                .inputItems(Items.REDSTONE_TORCH, 2).circuitMeta(17)
                .inputFluids(villageSilence.getFluid(250)).outputItems(SkufBlocks.DUSK_LANTERN, 8)
                .duration(160).EUt(VA[UV]).save(out);
        assembler.recipeBuilder("late_silence_projector").inputItems(SILENCE_EMITTER)
                .inputItems(frameGt, pokhuit).inputItems(plate, GTMaterials.NaquadahAlloy)
                .inputItems(Items.NOTE_BLOCK).inputFluids(liquidPrime.getFluid(125))
                .outputItems(SkufBlocks.SILENCE_PROJECTOR)
                .duration(160).EUt(VA[ZPM]).save(out);
        assembler.recipeBuilder("late_singular_vtykatel")
                .inputItems(SkufComponentMachines.SMOLDERING_PUKAN[ZPM].asStack())
                .inputItems(OBSHCHAK_BOARD).inputItems(MEANING_STABILIZER).inputItems(FACTORY_ORDER_CORE)
                .inputItems(GTItems.SENSOR_ZPM).inputFluids(liquidPrime.getFluid(1000))
                .outputItems(SkufMultiblockMachines.SINGULAR_VTYKATEL.asStack()).duration(800).EUt(VA[ZPM]).save(out);
        SkufRecipeTypes.SILENCE_FIELD_RECIPES.recipeBuilder("tower_cassettes")
                .inputItems(PRIME_RING).inputItems(SILENCE_EMITTER, 2).inputItems(VIBE_SINGULARITY)
                .inputFluids(liquidPrime.getFluid(500)).outputItems(ZONING_CASSETTE, 2)
                .duration(240).EUt(65536).save(out);
        SkufRecipeTypes.SILENCE_FIELD_RECIPES.recipeBuilder("tower_imprint")
                .inputItems(ZONING_CASSETTE).inputFluids(balanda.getFluid(1000)).outputItems(SILENCE_IMPRINT, 2)
                .duration(600).EUt(65536).save(out);
        int eu = VA[UV];
        // An unprogrammed conversion also matches the controller and barbed span inputs.
        assembler.recipeBuilder("late_factory_truss").inputItems(FACTORY_FRAME, 4)
                .inputItems(bolt, GTMaterials.Steel, 4).circuitMeta(9)
                .outputItems(SkufBlocks.FACTORY_TRUSS, 4)
                .duration(80).EUt(eu).save(out);
        assembler.recipeBuilder("late_ural_heart_block").inputItems(URAL_HEART).inputItems(Items.COMPARATOR)
                .inputItems(wireFine, GTMaterials.Gold, 4).outputItems(SkufBlocks.URAL_HEART_BLOCK)
                .duration(100).EUt(eu).save(out);
        assembler.recipeBuilder("late_correct_things_factory")
                .inputItems(SkufComponentMachines.SMOLDERING_PUKAN[UV].asStack())
                .inputItems(BLAT_CIRCUIT, 2).inputItems(FACTORY_FRAME, 4).inputItems(GTItems.EMITTER_UV, 2)
                .inputFluids(strictVibe.getFluid(1000))
                .outputItems(SkufMultiblockMachines.CORRECT_THINGS_FACTORY.asStack())
                .duration(900).EUt(eu).save(out);
        var factory = SkufRecipeTypes.CORRECT_MANUFACTURING_RECIPES;
        factory.recipeBuilder("plant_shiv_blank")
                .inputItems(dust, normieDust, 32).inputItems(dust, slagIgnore, 8)
                .inputItems(dust, defectiveMeaning, 4).inputFluids(strictVibe.getFluid(1000)).circuitMeta(1)
                .addData("program", 1)
                .outputItems(SHIV_BLANK, 16).duration(200).EUt(eu).save(out);
        factory.recipeBuilder("plant_matter_recovery")
                .inputItems(SHIV_BLANK, 2).inputFluids(stabilizedVibe.getFluid(500)).circuitMeta(2)
                .addData("program", 2)
                .outputItems(dust, correctMatter, 16).duration(100).EUt(eu).save(out);
        factory.recipeBuilder("plant_thieves_seal")
                .inputItems(SHIV_BLANK, 8).inputItems(PRAVILNAYA_VESH).inputItems(FACTORY_ORDER_CORE)
                .inputItems(FACTORY_FRAME, 8).circuitMeta(3).addData("program", 3)
                .outputItems(THIEVES_SEAL).duration(400).EUt(eu).save(out);
        factory.recipeBuilder("plant_uhv_hulls")
                .inputItems(THIEVES_SEAL).inputItems(plate, GTMaterials.Neutronium, 32)
                .inputItems(cableGtSingle, GTMaterials.Europium, 4).circuitMeta(4).addData("program", 4)
                .outputItems(SkufComponentMachines.SMOLDERING_PUKAN[UHV].asStack(8))
                .duration(600).EUt(eu).save(out);
        factory.recipeBuilder("plant_correct_things").inputItems(gem, correctMatter, 7)
                .inputItems(plate, honestSteel, 7)
                .inputItems(CNC_CUTTER, 3).inputItems(DODIK_CIRCUIT_ADVANCED, 3).inputItems(dust, slagIgnore, 4)
                .inputFluids(strictVibe.getFluid(500)).circuitMeta(5).addData("program", 5)
                .outputItems(PRAVILNAYA_VESH, 4).duration(300).EUt(eu).save(out);
        assembler.recipeBuilder("late_gate_section").inputItems(BARBED_SPAN).inputItems(Items.IRON_BARS, 4)
                .inputItems(Items.CHAIN, 2).outputItems(SkufBlocks.GATE_SECTION, 8)
                .duration(200).EUt(eu).save(out);
        assembler.recipeBuilder("late_pgt_gate").inputItems(THIEVES_SEAL).inputItems(LAST_SHIFT_BOARD, 2)
                .inputItems(GTItems.SENSOR_UV, 2).inputItems(GTItems.EMITTER_UV, 2).inputItems(ARTURIAN_MAINFRAME)
                .inputFluids(villageSilence.getFluid(1000)).outputItems(SkufMultiblockMachines.PGT_GATE.asStack())
                .duration(1200).EUt(eu).save(out);
        SkufRecipeTypes.VILLAGE_CROSSING_RECIPES.recipeBuilder("open_gate")
                .notConsumable(DEREVENSKIY_POKOY_SINGULARITY.asStack()).inputFluids(villageSilence.getFluid(2000))
                .inputFluids(stabilizedVibe.getFluid(64000)).duration(GATE_TICKS.get()).EUt(GATE_EUT.get()).save(out);
    }
}
