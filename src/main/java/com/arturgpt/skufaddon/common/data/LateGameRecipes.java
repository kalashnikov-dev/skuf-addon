package com.arturgpt.skufaddon.common.data;

import com.arturgpt.skufaddon.common.config.SkufBalanceConfig;

import com.gregtechceu.gtceu.api.data.chemical.material.Material;
import com.gregtechceu.gtceu.common.data.GTItems;
import com.gregtechceu.gtceu.common.data.GTMaterials;
import com.gregtechceu.gtceu.common.data.GTRecipeTypes;
import com.gregtechceu.gtceu.data.recipe.CustomTags;
import com.gregtechceu.gtceu.data.recipe.builder.GTRecipeBuilder;

import net.minecraft.data.recipes.FinishedRecipe;
import net.minecraft.world.item.Item;

import java.util.Locale;
import java.util.function.Consumer;
import java.util.function.Supplier;

import static com.arturgpt.skufaddon.common.data.SkufItems.*;
import static com.arturgpt.skufaddon.common.data.SkufMaterials.*;
import static com.gregtechceu.gtceu.api.GTValues.*;
import static com.gregtechceu.gtceu.api.data.tag.TagPrefix.*;

final class LateGameRecipes {

    private LateGameRecipes() {}

    static void init(Consumer<FinishedRecipe> provider) {
        new Line(LuV, MALYAVA_BOARD, GTMaterials.NiobiumTitanium, coolantOfDenial, chifir,
                GTItems.ELECTRIC_PUMP_LuV, GTItems.ELECTRIC_MOTOR_LuV, GTItems.SENSOR_LuV).register(provider);
        new Line(ZPM, OBSHCHAK_BOARD, GTMaterials.VanadiumGallium, chifir, liquidPrime,
                GTItems.ELECTRIC_PUMP_ZPM, GTItems.ELECTRIC_MOTOR_ZPM, GTItems.SENSOR_ZPM).register(provider);
        new Line(UV, BLAT_CIRCUIT, GTMaterials.YttriumBariumCuprate, liquidPrime, strictVibe,
                GTItems.ELECTRIC_PUMP_UV, GTItems.ELECTRIC_MOTOR_UV, GTItems.SENSOR_UV).register(provider);
        new Line(UHV, LAST_SHIFT_BOARD, GTMaterials.Europium, strictVibe, villageSilence,
                GTItems.ELECTRIC_PUMP_UV, GTItems.ELECTRIC_MOTOR_UV, GTItems.SENSOR_UV).register(provider);
        EndgameRecipes.init(provider);
        meaning(provider);
        silence(provider);
        factory(provider);
        lastShift(provider);
    }

    // Only the two-board route uses this tier's fluid. The first workshop runs on the previous line.
    private record Line(int tier, Supplier<Item> board, Material cable, Material feed, Material batchFluid,
                        Supplier<? extends Item> pump, Supplier<Item> motor, Supplier<Item> sensor) {

        private void register(Consumer<FinishedRecipe> provider) {
            boardRecipe(false).save(provider);
            boardRecipe(true).save(provider);
            // Stock GT ends at UV. Double up UV components for the UHV workshop.
            int drives = tier == UHV ? 2 : 1;
            machine("normis_filtration_machine").inputItems(pump, drives).inputItems(dust, normieDust, 8)
                    .outputItems(SkufSingleblockMachines.NORMIS_FILTRATION_MACHINE[tier].asStack()).save(provider);
            machine("cnc_machine").inputItems(motor, drives).inputItems(CNC_CUTTER)
                    .outputItems(SkufSingleblockMachines.CNC_MACHINE[tier].asStack()).save(provider);
            machine("pot_distillery").inputItems(pump, drives).inputItems(frameGt, skufit, 2)
                    .outputItems(SkufSingleblockMachines.POT_DISTILLERY[tier].asStack()).save(provider);
            machine("vibe_stabilizer").inputItems(sensor, drives).inputItems(CORRECT_MATTER_MICROCAPSULE)
                    .outputItems(SkufSingleblockMachines.VIBE_STABILIZER[tier].asStack()).save(provider);
        }

        private GTRecipeBuilder machine(String model) {
            return GTRecipeTypes.ASSEMBLER_RECIPES
                    .recipeBuilder("craft_" + model + "_" + VN[tier].toLowerCase(Locale.ROOT))
                    .inputItems(SkufComponentMachines.SMOLDERING_PUKAN[tier].asStack())
                    .inputItems(board).inputItems(cableGtSingle, cable, 2).inputFluids(feed.getFluid(500))
                    .duration(300).EUt(VA[Math.min(tier, UV)]);
        }

        private GTRecipeBuilder boardRecipe(boolean batch) {
            var type = batch ? GTRecipeTypes.CIRCUIT_ASSEMBLER_RECIPES : GTRecipeTypes.ASSEMBLER_RECIPES;
            int voltage = Math.min(tier, UV);
            var recipe = type
                    .recipeBuilder(
                            "late_" + VN[tier].toLowerCase(Locale.ROOT) + (batch ? "_board_batch" : "_board"))
                    .inputItems(CustomTags.CIRCUITS_ARRAY[voltage], tier == UHV ? 2 : 1)
                    .inputFluids(batch ? batchFluid.getFluid(500) : feed.getFluid(1000))
                    .outputItems(board, batch ? 2 : 1).duration(batch ? 800 : 600).EUt(VA[voltage]);
            return switch (tier) {
                case LuV -> recipe.inputItems(ARTURIAN_MAINFRAME).inputItems(GTItems.RANDOM_ACCESS_MEMORY, 4)
                        .inputItems(gem, correctMatter, 2);
                case ZPM -> recipe.inputItems(MEANING_STABILIZER).inputItems(POSTIRONY_LENS, 2)
                        .inputItems(GTItems.RANDOM_ACCESS_MEMORY, 4);
                case UV -> recipe.inputItems(OBSHCHAK_BOARD).inputItems(PRIME_RING, 2)
                        .inputItems(CHARRED_DEVELOPER_CIRCUIT);
                case UHV -> recipe.inputItems(BLAT_CIRCUIT).inputItems(ARTURIAN_MAINFRAME).inputItems(SHIV_BLANK, 2);
                default -> throw new IllegalStateException("Unsupported board tier " + tier);
            };
        }
    }

    private static void meaning(Consumer<FinishedRecipe> provider) {
        int eu = VA[LuV];
        SkufRecipeTypes.POT_DISTILLERY_RECIPES.recipeBuilder("late_memetic_resin")
                .inputItems(DEMO).inputFluids(ugarGas.getFluid(1000))
                .outputFluids(memeticResin.getFluid(1000)).duration(240).EUt(eu).save(provider);
        SkufRecipeTypes.CNC_RECIPES.recipeBuilder("late_postirony_lens")
                .inputItems(gem, correctMatter, 2).inputFluids(memeticResin.getFluid(250)).circuitMeta(5)
                .outputItems(POSTIRONY_LENS, 2).duration(160).EUt(eu).save(provider);
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("late_ugar_focuser")
                .inputItems(POSTIRONY_LENS, 2).inputItems(SkufBlocks.CASING_POHUIT_REINFORCED, 2)
                .inputItems(GTItems.EMITTER_LuV).outputItems(UGAR_FOCUSER, 2)
                .duration(300).EUt(eu).save(provider);
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("late_ugar_focus_module")
                .inputItems(UGAR_FOCUSER).inputItems(SkufBlocks.CASING_POHUIT_REINFORCED)
                .inputItems(plate, GTMaterials.RhodiumPlatedPalladium, 2).inputFluids(memeticResin.getFluid(250))
                .outputItems(SkufBlocks.UGAR_FOCUS_MODULE).duration(200).EUt(eu).save(provider);
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("late_memetic_collider")
                .inputItems(SkufComponentMachines.SMOLDERING_PUKAN[LuV].asStack())
                .inputItems(MALYAVA_BOARD, 2).inputItems(GTItems.SENSOR_LuV, 2)
                .inputItems(frameGt, pokhuit, 4).inputItems(GTItems.EMITTER_LuV, 2)
                .inputFluids(coolantOfDenial.getFluid(1000))
                .outputItems(SkufMultiblockMachines.MEMETIC_COLLIDER.asStack()).duration(600).EUt(eu).save(provider);
        SkufRecipeTypes.MEMETIC_COLLISION_RECIPES.recipeBuilder("late_memetic_collision")
                .inputItems(ARTURIAN_MAINFRAME)
                .inputFluids(memeticResin.getFluid(1000)).inputFluids(stabilizedVibe.getFluid(4000))
                .outputItems(dust, memeticNeutron, 4).outputItems(dust, defectiveMeaning, 2)
                .duration(SkufBalanceConfig.MEMETIC_COLLISION_DURATION.get())
                .EUt(SkufBalanceConfig.MEMETIC_COLLISION_EUT.get()).save(provider);
        GTRecipeTypes.CHEMICAL_RECIPES.recipeBuilder("late_memetic_neutron")
                .inputItems(UGAR_FOCUSER).inputItems(ARTURIAN_MAINFRAME)
                .inputFluids(memeticResin.getFluid(1000)).inputFluids(stabilizedVibe.getFluid(4000))
                .outputItems(dust, memeticNeutron, 2).outputItems(dust, defectiveMeaning)
                .duration(400).EUt(eu).save(provider);
        SkufRecipeTypes.NORMIS_FILTRATION_RECIPES.recipeBuilder("late_washed_meaning")
                .inputItems(dust, defectiveMeaning).inputFluids(technicalTears.getFluid(500))
                .outputItems(dust, slagIgnore).outputFluids(washedMeaning.getFluid(500))
                .duration(120).EUt(eu).save(provider);
        SkufRecipeTypes.VIBE_STABILIZER_RECIPES.recipeBuilder("late_chifir")
                .inputItems(MYPOSHKO_SCRIPT).inputFluids(washedMeaning.getFluid(500))
                .outputFluids(chifir.getFluid(500)).duration(200).EUt(eu).save(provider);
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("late_meaning_stabilizer")
                .inputItems(dust, memeticNeutron, 2).inputItems(ABSOLUTE_POHUIT)
                .inputItems(NORMIS_SINGULARITY, 2).inputItems(POSTIRONY_LENS).inputFluids(chifir.getFluid(500))
                .outputItems(MEANING_STABILIZER).duration(600).EUt(eu).save(provider);
    }

    private static void silence(Consumer<FinishedRecipe> provider) {
        int eu = VA[ZPM];
        SkufRecipeTypes.POT_DISTILLERY_RECIPES.recipeBuilder("late_cell_brew")
                .inputItems(CORRECT_MATTER_MICROCAPSULE).inputFluids(warmVibeSteam.getFluid(2000))
                .outputFluids(cellBrew.getFluid(1000)).duration(240).EUt(eu).save(provider);
        SkufRecipeTypes.NORMIS_FILTRATION_RECIPES.recipeBuilder("late_balanda")
                .inputItems(dust, slagIgnore).inputFluids(cellBrew.getFluid(1000))
                .outputItems(SHUKHER_DUST).outputFluids(balanda.getFluid(750))
                .duration(120).EUt(eu).save(provider);
        SkufRecipeTypes.VIBE_STABILIZER_RECIPES.recipeBuilder("late_liquid_prime")
                .inputItems(SHUKHER_DUST).inputFluids(padikNobleGas.getFluid(500))
                .outputFluids(liquidPrime.getFluid(500)).duration(200).EUt(eu).save(provider);
        SkufRecipeTypes.CNC_RECIPES.recipeBuilder("late_prime_ring")
                .inputItems(plate, GTMaterials.Naquadah, 4).inputItems(POSTIRONY_LENS)
                .inputFluids(liquidPrime.getFluid(250)).circuitMeta(6)
                .outputItems(PRIME_RING, 2).duration(200).EUt(eu).save(provider);
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("late_silence_emitter")
                .inputItems(PRIME_RING).inputItems(SkufBlocks.CASING_POHUIT_REINFORCED, 2)
                .inputItems(GTItems.EMITTER_ZPM).outputItems(SILENCE_EMITTER, 2)
                .duration(240).EUt(eu).save(provider);
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("late_zoning_cassette")
                .inputItems(PRIME_RING).inputItems(SILENCE_EMITTER, 2).inputItems(VIBE_SINGULARITY)
                .inputFluids(liquidPrime.getFluid(500)).outputItems(ZONING_CASSETTE)
                .duration(240).EUt(eu).save(provider);
        SkufRecipeTypes.VIBE_STABILIZER_RECIPES.recipeBuilder("late_silence_imprint")
                .inputItems(ZONING_CASSETTE).inputFluids(balanda.getFluid(1000))
                .outputItems(SILENCE_IMPRINT).duration(1200).EUt(eu).save(provider);
    }

    private static void factory(Consumer<FinishedRecipe> provider) {
        int eu = VA[UV];
        SkufRecipeTypes.NORMIS_FILTRATION_RECIPES.recipeBuilder("late_cell_sludge")
                .inputItems(dust, slagIgnore, 4).inputFluids(zhizhnyakLoss.getFluid(2000))
                .outputItems(LATRINE_SEDIMENT, 4).outputFluids(cellSludge.getFluid(1000))
                .duration(160).EUt(eu).save(provider);
        SkufRecipeTypes.POT_DISTILLERY_RECIPES.recipeBuilder("late_ural_concentrate")
                .inputItems(dust, defectiveMeaning, 2).inputFluids(cellSludge.getFluid(1000))
                .outputItems(dust, normieDust, 2).outputFluids(uralConcentrate.getFluid(500))
                .duration(200).EUt(eu).save(provider);
        SkufRecipeTypes.VIBE_STABILIZER_RECIPES.recipeBuilder("late_strict_vibe")
                .inputItems(LATRINE_SEDIMENT, 2).inputFluids(uralConcentrate.getFluid(500))
                .outputFluids(strictVibe.getFluid(1000)).duration(240).EUt(eu).save(provider);
        SkufRecipeTypes.CNC_RECIPES.recipeBuilder("late_prison_bar")
                .inputItems(plate, GTMaterials.NaquadahAlloy, 4).inputItems(frameGt, pokhuit, 2)
                .inputFluids(strictVibe.getFluid(250)).circuitMeta(7)
                .outputItems(PRISON_BAR, 4).duration(200).EUt(eu).save(provider);
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("late_factory_frame")
                .inputItems(PRISON_BAR, 4).inputItems(SkufBlocks.CASING_PROVAL_CONCRETE, 8)
                .inputItems(SkufBlocks.CASING_POHUIT_REINFORCED, 2).outputItems(FACTORY_FRAME, 8)
                .duration(300).EUt(eu).save(provider);
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("late_ural_heart")
                .inputItems(SILENCE_IMPRINT).inputItems(FACTORY_ORDER_CORE)
                .inputItems(dust, uralIsotope, 16).inputItems(gem, correctMatter, 8)
                .inputFluids(strictVibe.getFluid(1000)).outputItems(URAL_HEART)
                .duration(1200).EUt(eu).save(provider);
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("late_shiv_blank")
                .inputItems(dust, normieDust, 32).inputItems(dust, slagIgnore, 8)
                .inputItems(dust, defectiveMeaning, 4).inputFluids(strictVibe.getFluid(1000)).circuitMeta(1)
                .outputItems(SHIV_BLANK, 8).duration(400).EUt(eu).save(provider);
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("late_matter_recovery")
                .inputItems(SHIV_BLANK, 2).inputFluids(stabilizedVibe.getFluid(500)).circuitMeta(2)
                .outputItems(dust, correctMatter, 8).duration(200).EUt(eu).save(provider);
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("late_thieves_seal")
                .inputItems(SHIV_BLANK, 8).inputItems(PRAVILNAYA_VESH).inputItems(FACTORY_ORDER_CORE)
                .inputItems(URAL_HEART).inputItems(FACTORY_FRAME, 8).circuitMeta(3)
                .outputItems(THIEVES_SEAL).duration(800).EUt(eu).save(provider);
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("late_uhv_hulls")
                .inputItems(THIEVES_SEAL).inputItems(plate, GTMaterials.Neutronium, 32)
                .inputItems(cableGtSingle, GTMaterials.Europium, 4).circuitMeta(4)
                .outputItems(SkufComponentMachines.SMOLDERING_PUKAN[UHV].asStack(4))
                .duration(1200).EUt(eu).save(provider);
    }

    private static void lastShift(Consumer<FinishedRecipe> provider) {
        int eu = VA[UHV];
        SkufRecipeTypes.NORMIS_FILTRATION_RECIPES.recipeBuilder("late_workshop_breath")
                .inputItems(SHIV_BLANK).inputFluids(strictVibe.getFluid(1000))
                .outputItems(LAST_SHIFT_DUST).outputFluids(workshopBreath.getFluid(1000))
                .duration(240).EUt(eu).save(provider);
        SkufRecipeTypes.POT_DISTILLERY_RECIPES.recipeBuilder("late_peace_ingot")
                .inputItems(LAST_SHIFT_DUST).inputFluids(workshopBreath.getFluid(1000))
                .outputItems(PEACE_INGOT).outputFluids(makhorkaSmoke.getFluid(500))
                .duration(300).EUt(eu).save(provider);
        SkufRecipeTypes.VIBE_STABILIZER_RECIPES.recipeBuilder("late_village_silence")
                .inputItems(SILENCE_IMPRINT).inputFluids(makhorkaSmoke.getFluid(500))
                .outputFluids(villageSilence.getFluid(2000)).duration(400).EUt(eu).save(provider);
        SkufRecipeTypes.CNC_RECIPES.recipeBuilder("late_settlement_crowbar")
                .inputItems(PEACE_INGOT, 2).inputItems(PRAVILNAYA_VESH)
                .inputFluids(villageSilence.getFluid(250)).circuitMeta(8)
                .outputItems(SETTLEMENT_CROWBAR, 2).duration(300).EUt(eu).save(provider);
        // Divide the final 64 buckets across four runs so the UV assembler can hold every input.
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("late_barbed_span")
                .inputItems(PEACE_INGOT, 2).inputItems(FACTORY_FRAME, 4)
                .inputItems(SkufBlocks.CASING_POHUIT_REINFORCED, 2)
                .inputItems(FACTORY_ORDER_CORE).inputItems(VIBE_SINGULARITY, 2)
                .inputFluids(stabilizedVibe.getFluid(16000)).outputItems(BARBED_SPAN)
                .duration(400).EUt(VA[UV]).save(provider);
        GTRecipeTypes.ASSEMBLER_RECIPES.recipeBuilder("late_end_stabilizer")
                .inputItems(ABSOLUTE_POHUIT).inputItems(dust, memeticNeutron, 4).inputItems(MEANING_STABILIZER)
                .inputItems(SETTLEMENT_CROWBAR, 2).inputItems(BARBED_SPAN, 4).inputItems(THIEVES_SEAL)
                .inputFluids(villageSilence.getFluid(1000)).outputItems(END_STABILIZER)
                .duration(1200).EUt(VA[UV]).save(provider);
        SkufRecipeTypes.VIBE_STABILIZER_RECIPES.recipeBuilder("late_derevenskiy_pokoy")
                .inputItems(END_STABILIZER).inputFluids(villageSilence.getFluid(2000))
                .outputItems(DEREVENSKIY_POKOY_SINGULARITY).duration(1200).EUt(eu).save(provider);
    }
}
