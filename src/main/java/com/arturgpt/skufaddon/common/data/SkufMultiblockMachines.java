package com.arturgpt.skufaddon.common.data;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.common.machine.multiblock.collider.ColliderRing;
import com.arturgpt.skufaddon.common.machine.multiblock.collider.MemeticCollider;
import com.arturgpt.skufaddon.common.machine.multiblock.endgame.CorrectThingsFactory;
import com.arturgpt.skufaddon.common.machine.multiblock.endgame.FactoryCube;
import com.arturgpt.skufaddon.common.machine.multiblock.endgame.GateArch;
import com.arturgpt.skufaddon.common.machine.multiblock.endgame.SilenceTower;
import com.arturgpt.skufaddon.common.machine.multiblock.endgame.SilenceTransmitter;
import com.arturgpt.skufaddon.common.machine.multiblock.endgame.VillageGate;
import com.arturgpt.skufaddon.common.machine.multiblock.gameplay.RazborGeympleyaPatterns;
import com.arturgpt.skufaddon.common.machine.multiblock.proval.ChelyabinskProvalMachine;
import com.arturgpt.skufaddon.common.machine.multiblock.proval.ChelyabinskProvalPatterns;
import com.arturgpt.skufaddon.common.machine.multiblock.sauna.SaunaEgoraMachine;
import com.arturgpt.skufaddon.common.machine.multiblock.sauna.SaunaEgoraPatterns;
import com.arturgpt.skufaddon.common.machine.multiblock.skufizator.SkufizatorPatterns;
import com.arturgpt.skufaddon.common.machine.multiblock.vp.VpController;
import com.arturgpt.skufaddon.common.machine.multiblock.vp.VpHand;
import com.arturgpt.skufaddon.common.machine.multiblock.vp.VpRelay;

import com.gregtechceu.gtceu.GTCEu;
import com.gregtechceu.gtceu.api.GTValues;
import com.gregtechceu.gtceu.api.data.RotationState;
import com.gregtechceu.gtceu.api.machine.MachineDefinition;
import com.gregtechceu.gtceu.api.machine.MultiblockMachineDefinition;
import com.gregtechceu.gtceu.api.machine.multiblock.WorkableElectricMultiblockMachine;
import com.gregtechceu.gtceu.api.pattern.MultiblockShapeInfo;
import com.gregtechceu.gtceu.common.data.GTBlocks;
import com.gregtechceu.gtceu.common.data.GTRecipeTypes;

import net.minecraft.core.Direction;
import net.minecraft.network.chat.Component;
import net.minecraft.world.level.block.Blocks;

import java.util.List;

import static com.gregtechceu.gtceu.common.data.GTMachines.*;
import static com.gregtechceu.gtceu.common.data.GTRecipeModifiers.BATCH_MODE;
import static com.gregtechceu.gtceu.common.data.GTRecipeModifiers.OC_NON_PERFECT_SUBTICK;

public class SkufMultiblockMachines {

    private static final net.minecraft.resources.ResourceLocation SKUFIZATOR_CASING = GTCEu
            .id("block/casings/solid/machine_casing_inert_ptfe");

    private static final net.minecraft.resources.ResourceLocation SAUNA_CASING = GTCEu
            .id("block/casings/cleanroom/plascrete");

    private static final net.minecraft.resources.ResourceLocation RAZBOR_GEYMPLAYA_CASING = GTCEu
            .id("block/casings/solid/machine_casing_inert_ptfe");

    private static final net.minecraft.resources.ResourceLocation CHELYABINSK_PROVAL_CASING = SkufAddon
            .id("block/casing_proval_concrete");

    public static MultiblockMachineDefinition SKUFIZATOR;
    public static MultiblockMachineDefinition SAUNA_EGORA;
    public static MultiblockMachineDefinition RAZBOR_GEYMPLAYA;
    public static MultiblockMachineDefinition CHELYABINSK_PROVAL;
    public static MultiblockMachineDefinition VP;
    public static MachineDefinition VP_RELAY;
    public static MultiblockMachineDefinition SINGULAR_VTYKATEL;
    public static MultiblockMachineDefinition CORRECT_THINGS_FACTORY;
    public static MultiblockMachineDefinition PGT_GATE;
    public static MultiblockMachineDefinition MEMETIC_COLLIDER;

    public static void init() {
        initSkufizator();
        initSaunaEgora();
        initRazborGeympleya();
        initChelyabinskProval();
        VP_RELAY = SkufAddon.REGISTRATE.machine("vp_relay", VpRelay::new)
                .rotationState(RotationState.NON_Y_AXIS)
                .workableCasingModel(SkufAddon.id("block/casing_pohuit_reinforced"),
                        SkufAddon.id("block/machine/vp_relay"))
                .tooltips(Component.translatable("skufaddon.vp.relay_hint"))
                .register();
        VP = SkufAddon.REGISTRATE.multiblock("vashche_pohuy", VpController::new)
                .rotationState(RotationState.NON_Y_AXIS)
                .allowExtendedFacing(false)
                .recipeType(GTRecipeTypes.DUMMY_RECIPES)
                .appearanceBlock(GTBlocks.CASING_TUNGSTENSTEEL_ROBUST)
                .pattern(VpHand::pattern)
                .shapeInfos(VpHand::preview)
                .workableCasingModel(GTCEu.id("block/casings/solid/machine_casing_robust_tungstensteel"),
                        SkufAddon.id("block/multiblock/vashche_pohuy"))
                .tooltips(Component.translatable("skufaddon.vp.lore"),
                        Component.translatable("skufaddon.vp.lore_end"),
                        Component.translatable("skufaddon.vp.tier_hint"),
                        Component.translatable("skufaddon.vp.channels"),
                        Component.translatable("skufaddon.vp.cost"),
                        Component.translatable("skufaddon.vp.scaling"))
                .register();
        MEMETIC_COLLIDER = SkufAddon.REGISTRATE.multiblock("memetic_collider", MemeticCollider::new)
                .rotationState(RotationState.NON_Y_AXIS)
                .allowExtendedFacing(false)
                .recipeType(SkufRecipeTypes.MEMETIC_COLLISION_RECIPES)
                .recipeModifiers(OC_NON_PERFECT_SUBTICK)
                .appearanceBlock(SkufBlocks.COLLISION_CASING)
                .pattern(ColliderRing::pattern)
                .shapeInfos(ColliderRing::preview)
                .hasBER(true)
                .workableCasingModel(SkufAddon.id("block/collision_casing"),
                        SkufAddon.id("block/multiblock/memetic_collider"))
                .tooltips(Component.translatable("skufaddon.collider.yield"),
                        Component.translatable("skufaddon.collider.structure"),
                        Component.translatable("skufaddon.collider.lore"))
                .register();
        SINGULAR_VTYKATEL = SkufAddon.REGISTRATE.multiblock("singular_vtykatel", SilenceTransmitter::new)
                .rotationState(RotationState.NON_Y_AXIS).allowExtendedFacing(false)
                .recipeType(SkufRecipeTypes.SILENCE_FIELD_RECIPES)
                .recipeModifiers(OC_NON_PERFECT_SUBTICK)
                .appearanceBlock(SkufBlocks.SILENCE_CASING)
                .pattern(SilenceTower.SHAPE::pattern).shapeInfos(SilenceTower.SHAPE::preview)
                .hasBER(true).workableCasingModel(SkufAddon.id("block/silence_casing"),
                        SkufAddon.id("block/multiblock/singular_vtykatel"))
                .tooltips(Component.translatable("skufaddon.end.singular_vtykatel"),
                        Component.translatable("skufaddon.end.singular_vtykatel.lore"))
                .register();
        CORRECT_THINGS_FACTORY = SkufAddon.REGISTRATE.multiblock("correct_things_factory", CorrectThingsFactory::new)
                .rotationState(RotationState.NON_Y_AXIS).allowExtendedFacing(false)
                .recipeType(SkufRecipeTypes.CORRECT_MANUFACTURING_RECIPES)
                .recipeModifiers(CorrectThingsFactory::parallel, OC_NON_PERFECT_SUBTICK)
                .appearanceBlock(SkufBlocks.FACTORY_CASING)
                .pattern(FactoryCube.SHAPE::pattern).shapeInfos(FactoryCube.SHAPE::preview)
                .hasBER(true).workableCasingModel(SkufAddon.id("block/factory_casing"),
                        SkufAddon.id("block/multiblock/correct_things_factory"))
                .tooltips(Component.translatable("skufaddon.end.correct_things_factory"),
                        Component.translatable("skufaddon.end.correct_things_factory.lore"))
                .register();
        PGT_GATE = SkufAddon.REGISTRATE.multiblock("pgt_gate", VillageGate::new)
                .rotationState(RotationState.NON_Y_AXIS).allowExtendedFacing(false)
                .recipeType(SkufRecipeTypes.VILLAGE_CROSSING_RECIPES)

                .appearanceBlock(SkufBlocks.CHECKPOINT_CASING)
                .pattern(GateArch.SHAPE::pattern).shapeInfos(GateArch.SHAPE::preview)
                .hasBER(true).workableCasingModel(SkufAddon.id("block/checkpoint_casing"),
                        SkufAddon.id("block/multiblock/pgt_gate"))
                .tooltips(Component.translatable("skufaddon.end.pgt_gate"),
                        Component.translatable("skufaddon.end.pgt_gate.lore"))
                .register();
    }

    private static void initSkufizator() {
        SKUFIZATOR = SkufAddon.REGISTRATE
                .multiblock("skufizator", WorkableElectricMultiblockMachine::new)
                .rotationState(RotationState.NON_Y_AXIS)
                .allowExtendedFacing(false)
                .recipeType(SkufRecipeTypes.SKUFIZATION_RECIPES)
                .recipeModifiers(OC_NON_PERFECT_SUBTICK, BATCH_MODE)
                .appearanceBlock(SkufBlocks.skufitFrame())
                .pattern(SkufizatorPatterns::create)
                .shapeInfos(SkufMultiblockMachines::skufizatorShapeInfos)
                .workableCasingModel(
                        SKUFIZATOR_CASING,
                        SkufAddon.id("block/multiblock/skufizator"))
                .tooltips(Component.translatable("skufaddon.multiblock.skufizator.tooltip.0"),
                        Component.translatable("skufaddon.multiblock.skufizator.tooltip.1"))
                .register();
    }

    private static void initSaunaEgora() {
        SAUNA_EGORA = SkufAddon.REGISTRATE
                .multiblock("sauna_egora", SaunaEgoraMachine::new)
                .rotationState(RotationState.NON_Y_AXIS)
                .allowExtendedFacing(false)
                .recipeType(SkufRecipeTypes.SAUNA_EGORA_RECIPES)
                .appearanceBlock(GTBlocks.PLASTCRETE)
                .pattern(SaunaEgoraPatterns::create)
                .shapeInfos(SkufMultiblockMachines::saunaShapeInfos)
                .workableCasingModel(
                        SAUNA_CASING,
                        SkufAddon.id("block/multiblock/sauna_egora"))
                .tooltips(Component.translatable("skufaddon.multiblock.sauna_egora.tooltip.0"),
                        Component.translatable("skufaddon.multiblock.sauna_egora.tooltip.1"))
                .register();
    }

    private static void initRazborGeympleya() {
        RAZBOR_GEYMPLAYA = SkufAddon.REGISTRATE
                .multiblock("razbor_geympleya", WorkableElectricMultiblockMachine::new)
                .rotationState(RotationState.NON_Y_AXIS)
                .allowExtendedFacing(false)
                .recipeType(SkufRecipeTypes.RAZBOR_GEYMPLAYA_RECIPES)
                .recipeModifiers(OC_NON_PERFECT_SUBTICK, BATCH_MODE)
                .appearanceBlock(SkufBlocks.pokhuitFrame())
                .pattern(RazborGeympleyaPatterns::create)
                .shapeInfos(RazborGeympleyaPatterns::preview)
                .hasBER(true)
                .workableCasingModel(
                        RAZBOR_GEYMPLAYA_CASING,
                        SkufAddon.id("block/multiblock/razbor_geympleya"))
                .tooltips(Component.translatable("skufaddon.multiblock.razbor_geympleya.tooltip.0"),
                        Component.translatable("skufaddon.multiblock.razbor_geympleya.tooltip.1"),
                        Component.translatable("skufaddon.multiblock.razbor_geympleya.tooltip.2"))
                .register();
    }

    private static void initChelyabinskProval() {
        CHELYABINSK_PROVAL = SkufAddon.REGISTRATE
                .multiblock("chelyabinsk_proval", ChelyabinskProvalMachine::new)
                .rotationState(RotationState.NON_Y_AXIS)
                .allowExtendedFacing(false)
                .recipeType(SkufRecipeTypes.CHELYABINSK_PROVAL_RECIPES)
                .recipeModifiers(OC_NON_PERFECT_SUBTICK, BATCH_MODE)
                .appearanceBlock(SkufBlocks.CASING_PROVAL_CONCRETE)
                .pattern(ChelyabinskProvalPatterns::create)
                .shapeInfos(SkufMultiblockMachines::chelyabinskProvalShapeInfos)
                .workableCasingModel(
                        CHELYABINSK_PROVAL_CASING,
                        SkufAddon.id("block/multiblock/chelyabinsk_proval"))
                .tooltips(Component.translatable("skufaddon.multiblock.chelyabinsk_proval.tooltip.0"),
                        Component.translatable("skufaddon.multiblock.chelyabinsk_proval.tooltip.1"))
                .register();
    }

    private static List<MultiblockShapeInfo> saunaShapeInfos(MultiblockMachineDefinition definition) {
        // ShapeInfo bakes [z][y][x]: controller is on the +X edge, so front must point EAST to show the overlay in EMI.
        return List.of(
                saunaShapeInfo(definition, Direction.EAST),
                saunaShapeInfo(definition, Direction.WEST, true),
                saunaShapeInfo(definition, Direction.SOUTH),
                saunaShapeInfo(definition, Direction.NORTH));
    }

    private static MultiblockShapeInfo saunaShapeInfo(MultiblockMachineDefinition definition,
                                                      Direction outwardFacing) {
        return saunaShapeInfo(definition, outwardFacing, false);
    }

    private static MultiblockShapeInfo saunaShapeInfo(MultiblockMachineDefinition definition,
                                                      Direction outwardFacing,
                                                      boolean mirrorWidth) {
        var base = MultiblockShapeInfo.builder()
                .where('C', definition, outwardFacing)
                .where('P', GTBlocks.PLASTCRETE.getDefaultState())
                .where('F', SkufBlocks.pokhuitFrame().getDefaultState())
                .where('E', ENERGY_INPUT_HATCH[GTValues.EV], outwardFacing)
                .where('I', FLUID_IMPORT_HATCH[GTValues.EV], outwardFacing)
                .where('D', DIODE[GTValues.EV], outwardFacing)
                .where('M', MAINTENANCE_HATCH, outwardFacing)
                .where('O', FLUID_EXPORT_HATCH[GTValues.EV], outwardFacing)
                .where('#', Blocks.AIR.defaultBlockState());

        String[] floor = mirrorWidth ? mirrorRows(SaunaEgoraPatterns.floorShapeLayer()) :
                SaunaEgoraPatterns.floorShapeLayer();
        String[] wall = mirrorWidth ? mirrorRows(SaunaEgoraPatterns.wallLayer()) : SaunaEgoraPatterns.wallLayer();
        String[] rim = mirrorWidth ? mirrorRows(SaunaEgoraPatterns.rimLayer()) : SaunaEgoraPatterns.rimLayer();

        var builder = base;
        for (int i = 0; i < SaunaEgoraPatterns.DEPTH; i++) {
            builder = builder.aisle(floor[i], wall[i], rim[i]);
        }
        return builder.build();
    }

    private static String[] mirrorRows(String[] rows) {
        String[] mirrored = new String[rows.length];
        for (int i = 0; i < rows.length; i++) {
            mirrored[i] = new StringBuilder(rows[i]).reverse().toString();
        }
        return mirrored;
    }

    private static List<MultiblockShapeInfo> skufizatorShapeInfos(MultiblockMachineDefinition definition) {
        // Same facing set as Sauna/Razbor — one hatch layout, four horizontal orientations.
        return List.of(
                skufizatorShapeInfo(definition, Direction.EAST),
                skufizatorShapeInfo(definition, Direction.WEST, true),
                skufizatorShapeInfo(definition, Direction.SOUTH),
                skufizatorShapeInfo(definition, Direction.NORTH));
    }

    private static MultiblockShapeInfo skufizatorShapeInfo(MultiblockMachineDefinition definition,
                                                           Direction outwardFacing) {
        return skufizatorShapeInfo(definition, outwardFacing, false);
    }

    private static MultiblockShapeInfo skufizatorShapeInfo(MultiblockMachineDefinition definition,
                                                           Direction outwardFacing,
                                                           boolean mirrorWidth) {
        int tier = SkufizatorPatterns.HATCH_TIER;
        var base = MultiblockShapeInfo.builder()
                .where('S', definition, outwardFacing)
                .where('C', SkufBlocks.skufitFrame().getDefaultState())
                .where('P', SkufBlocks.correctMatterBlock().getDefaultState())
                .where('#', Blocks.AIR.defaultBlockState())
                .where('E', ENERGY_INPUT_HATCH[tier], outwardFacing)
                .where('I', ITEM_IMPORT_BUS[tier], outwardFacing)
                .where('F', FLUID_IMPORT_HATCH[tier], outwardFacing)
                .where('O', ITEM_EXPORT_BUS[tier], outwardFacing)
                .where('M', MAINTENANCE_HATCH, outwardFacing);

        String[] floor = mirrorWidth ? mirrorRows(SkufizatorPatterns.floorLayer()) : SkufizatorPatterns.floorLayer();
        String[] bowl = mirrorWidth ? mirrorRows(SkufizatorPatterns.bowlShapeLayer()) :
                SkufizatorPatterns.bowlShapeLayer();
        String[] rim = mirrorWidth ? mirrorRows(SkufizatorPatterns.rimLayer()) : SkufizatorPatterns.rimLayer();
        String[] chimney = mirrorWidth ? mirrorRows(SkufizatorPatterns.chimneyTopLayer()) :
                SkufizatorPatterns.chimneyTopLayer();

        var builder = base;
        for (int i = 0; i < SkufizatorPatterns.WIDTH; i++) {
            builder = builder.aisle(
                    floor[i],
                    bowl[i],
                    rim[i],
                    chimney[i],
                    chimney[i],
                    chimney[i]);
        }
        return builder.build();
    }

    private static List<MultiblockShapeInfo> chelyabinskProvalShapeInfos(MultiblockMachineDefinition definition) {
        return List.of(
                chelyabinskProvalShapeInfo(definition, Direction.EAST),
                chelyabinskProvalShapeInfo(definition, Direction.WEST, true),
                chelyabinskProvalShapeInfo(definition, Direction.SOUTH),
                chelyabinskProvalShapeInfo(definition, Direction.NORTH));
    }

    private static MultiblockShapeInfo chelyabinskProvalShapeInfo(MultiblockMachineDefinition definition,
                                                                  Direction outwardFacing) {
        return chelyabinskProvalShapeInfo(definition, outwardFacing, false);
    }

    private static MultiblockShapeInfo chelyabinskProvalShapeInfo(MultiblockMachineDefinition definition,
                                                                  Direction outwardFacing,
                                                                  boolean mirrorWidth) {
        int tier = ChelyabinskProvalPatterns.HATCH_TIER;
        var base = MultiblockShapeInfo.builder()
                .where('S', definition, outwardFacing)
                .where('C', SkufBlocks.CASING_PROVAL_CONCRETE.getDefaultState())
                .where('G', GTBlocks.CASING_TEMPERED_GLASS.getDefaultState())
                .where('#', Blocks.AIR.defaultBlockState())
                .where('E', ENERGY_INPUT_HATCH[tier], outwardFacing)
                .where('I', ITEM_IMPORT_BUS[tier], outwardFacing)
                .where('F', FLUID_IMPORT_HATCH[tier], outwardFacing)
                .where('O', ITEM_EXPORT_BUS[tier], outwardFacing)
                .where('M', MAINTENANCE_HATCH, outwardFacing);

        String[] floor = mirrorWidth ? mirrorRows(ChelyabinskProvalPatterns.floorLayer()) :
                ChelyabinskProvalPatterns.floorLayer();
        String[] lower = mirrorWidth ? mirrorRows(ChelyabinskProvalPatterns.lowerRingLayer()) :
                ChelyabinskProvalPatterns.lowerRingLayer();
        String[] mid = mirrorWidth ? mirrorRows(ChelyabinskProvalPatterns.midRingLayer()) :
                ChelyabinskProvalPatterns.midRingLayer();
        String[] rim = mirrorWidth ? mirrorRows(ChelyabinskProvalPatterns.rimShapeLayer()) :
                ChelyabinskProvalPatterns.rimShapeLayer();

        var builder = base;
        for (int i = 0; i < ChelyabinskProvalPatterns.WIDTH; i++) {
            builder = builder.aisle(floor[i], lower[i], mid[i], rim[i]);
        }
        return builder.build();
    }
}
