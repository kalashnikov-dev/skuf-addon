package com.arturgpt.skufaddon.common.machine.multiblock.vp;

import com.arturgpt.skufaddon.common.data.SkufBlocks;

import com.gregtechceu.gtceu.api.GTValues;
import com.gregtechceu.gtceu.api.machine.MultiblockMachineDefinition;
import com.gregtechceu.gtceu.api.machine.multiblock.PartAbility;
import com.gregtechceu.gtceu.api.pattern.BlockPattern;
import com.gregtechceu.gtceu.api.pattern.FactoryBlockPattern;
import com.gregtechceu.gtceu.api.pattern.MultiblockShapeInfo;
import com.gregtechceu.gtceu.api.pattern.TraceabilityPredicate;
import com.gregtechceu.gtceu.common.block.CoilBlock;
import com.gregtechceu.gtceu.common.data.GTBlocks;
import com.gregtechceu.gtceu.common.data.GTMachines;

import com.lowdragmc.lowdraglib.utils.BlockInfo;

import net.minecraft.core.Direction;
import net.minecraft.network.chat.Component;
import net.minecraft.world.level.block.Blocks;

import java.util.Arrays;
import java.util.List;
import java.util.stream.IntStream;

import static com.gregtechceu.gtceu.api.pattern.Predicates.*;

/** GT's default axes: x to viewer's right, y up, z from back to front. */
public final class VpHand {

    private static final int WIDTH = 13, HEIGHT = 20, DEPTH = 7;
    private final char[][][] cells = new char[DEPTH][HEIGHT][WIDTH];

    private VpHand() {
        for (var layer : cells) for (var row : layer) Arrays.fill(row, ' ');
        // The entire plinth accepts parts. Tungsten steel finger joints remain casing-only.
        box('B', 0, 12, 0, 1, 0, 6);
        box('B', 1, 11, 2, 2, 1, 5);
        box(' ', 1, 11, 0, 1, 1, 5);
        box('C', 6, 6, 1, 1, 6, 6);
        box('K', 4, 8, 3, 3, 2, 4);
        box(' ', 5, 7, 3, 3, 3, 3);
        box('P', 4, 8, 4, 4, 2, 4);
        box('P', 3, 9, 5, 5, 2, 4);
        box('P', 2, 10, 6, 9, 2, 4);
        box(' ', 3, 9, 6, 8, 3, 3);
        // Knuckles curl forward at staggered heights. Leave grooves between fingers.
        curl(3, 12);
        curl(8, 11);
        curl(10, 10);
        box('P', 11, 11, 7, 7, 2, 4);
        // Thumb crosses the index finger in front of the palm.
        box('P', 1, 2, 7, 9, 3, 4);
        box('P', 0, 1, 8, 10, 4, 5);
        box('S', 1, 2, 10, 10, 5, 5);
        box('P', 1, 2, 11, 11, 5, 6);
        box('P', 0, 2, 10, 10, 6, 6);
        // The middle finger extends from the palm, with a tungsten steel joint and luminous band.
        box('P', 5, 7, 10, 19, 2, 4);
        box('S', 5, 7, 14, 14, 2, 4);
        box('T', 5, 7, 18, 18, 2, 4);
        box(' ', 6, 6, 10, 18, 3, 3);
    }

    private void curl(int x, int top) {
        box('P', x, x + 1, 9, top, 1, 4);
        box('P', x, x + 1, top - 3, top - 1, 5, 5);
        box('S', x, x + 1, top - 2, top - 2, 4, 5);
        box('S', x, x + 1, top - 2, top - 2, 1, 1);
    }

    private void box(char material, int left, int right, int bottom, int top, int back, int front) {
        for (int z = back; z <= front; z++) for (int y = bottom; y <= top; y++) {
            Arrays.fill(cells[z][y], left, right + 1, material);
        }
    }

    private static String[][] slices(boolean preview) {
        var hand = new VpHand();
        if (preview) {
            hand.cells[6][1][4] = 'E';
            hand.cells[6][1][8] = 'G';
        }
        return Arrays.stream(hand.cells)
                .map(plane -> Arrays.stream(plane).map(String::new).toArray(String[]::new))
                .toArray(String[][]::new);
    }

    public static BlockPattern pattern(MultiblockMachineDefinition definition) {
        var builder = FactoryBlockPattern.start();
        for (var slice : slices(false)) builder.aisle(slice);
        return builder.where('C', controller(blocks(definition.getBlock())))
                .where('S', blocks(GTBlocks.CASING_TUNGSTENSTEEL_ROBUST.get()))
                .where('B', blocks(GTBlocks.CASING_TUNGSTENSTEEL_ROBUST.get())
                        .or(blocks(GTBlocks.CASING_TUNGSTENSTEEL_GEARBOX.get())
                                .setExactLimit(1))
                        .or(ability(PartAbility.INPUT_ENERGY, GTValues.tiersBetween(GTValues.EV, GTValues.UHV))
                                .setMinGlobalLimited(1).setMaxGlobalLimited(2)))
                .where('P', blocks(SkufBlocks.CASING_POHUIT_REINFORCED.get()))
                .where('K', wristCoils())
                .where('T', blocks(SkufBlocks.VP_TRANSMITTER.get()))
                .where(' ', any()).build();
    }

    public static List<MultiblockShapeInfo> preview(MultiblockMachineDefinition definition) {
        return IntStream.rangeClosed(GTValues.IV, GTValues.UHV)
                .mapToObj(tier -> preview(definition, tier)).toList();
    }

    private static TraceabilityPredicate wristCoils() {
        // Keep GT's CoilType match context and mixed-coil check, including for automatic construction.
        var standard = heatingCoils();
        return new TraceabilityPredicate(state -> state.getBlockState().getBlock() instanceof CoilBlock coil &&
                coil.coilType.getTier() >= CoilBlock.CoilType.RTMALLOY.getTier() && standard.test(state),
                () -> IntStream.rangeClosed(GTValues.IV, GTValues.UHV)
                        .mapToObj(tier -> BlockInfo.fromBlockState(coilFor(tier).defaultBlockState()))
                        .toArray(BlockInfo[]::new))
                .addTooltips(Component.translatable("skufaddon.vp.coils"));
    }

    private static CoilBlock coilFor(int tier) {
        return (switch (tier) {
            case GTValues.IV -> GTBlocks.COIL_RTMALLOY;
            case GTValues.LuV -> GTBlocks.COIL_HSSG;
            case GTValues.ZPM -> GTBlocks.COIL_NAQUADAH;
            case GTValues.UV -> GTBlocks.COIL_TRINIUM;
            case GTValues.UHV -> GTBlocks.COIL_TRITANIUM;
            default -> throw new IllegalArgumentException("Invalid VP tier " + tier);
        }).get();
    }

    private static MultiblockShapeInfo preview(MultiblockMachineDefinition definition, int tier) {
        var builder = MultiblockShapeInfo.builder().where('C', definition, Direction.SOUTH)
                .where('B', GTBlocks.CASING_TUNGSTENSTEEL_ROBUST.get())
                .where('S', GTBlocks.CASING_TUNGSTENSTEEL_ROBUST.get())
                .where('G', GTBlocks.CASING_TUNGSTENSTEEL_GEARBOX.get())
                .where('P', SkufBlocks.CASING_POHUIT_REINFORCED.get())
                .where('K', coilFor(tier))
                .where('T', SkufBlocks.VP_TRANSMITTER.get())
                .where('E', GTMachines.ENERGY_INPUT_HATCH[tier], Direction.SOUTH)
                .where(' ', Blocks.AIR);
        for (var slice : slices(true)) builder.aisle(slice);
        return builder.build();
    }
}
