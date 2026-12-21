package com.arturgpt.skufaddon.common.machine.multiblock.gameplay;

import com.arturgpt.skufaddon.common.data.SkufBlocks;

import com.gregtechceu.gtceu.api.GTValues;
import com.gregtechceu.gtceu.api.machine.MultiblockMachineDefinition;
import com.gregtechceu.gtceu.api.machine.multiblock.PartAbility;
import com.gregtechceu.gtceu.api.pattern.BlockPattern;
import com.gregtechceu.gtceu.api.pattern.FactoryBlockPattern;
import com.gregtechceu.gtceu.api.pattern.MultiblockShapeInfo;
import com.gregtechceu.gtceu.api.pattern.TraceabilityPredicate;
import com.gregtechceu.gtceu.common.data.GTMachines;
import com.gregtechceu.gtceu.config.ConfigHolder;

import net.minecraft.core.Direction;

import java.util.List;

import static com.gregtechceu.gtceu.api.pattern.Predicates.abilities;
import static com.gregtechceu.gtceu.api.pattern.Predicates.ability;
import static com.gregtechceu.gtceu.api.pattern.Predicates.blocks;
import static com.gregtechceu.gtceu.api.pattern.Predicates.controller;

/** Two aisles, from the rear service wall to the screen facing the player. */
public final class RazborGeympleyaPatterns {

    public static final int WIDTH = 15;
    public static final int DEPTH = 2;
    public static final int HEIGHT = 7;
    public static final int SCREEN_WIDTH = WIDTH - 2;
    public static final int SCREEN_HEIGHT = HEIGHT - 2;
    private static final int CENTER = WIDTH / 2;
    private static final String FRAME = "P".repeat(WIDTH);
    private static final String PANEL = "P" + "X".repeat(SCREEN_WIDTH) + "P";
    private static final String[] FRONT = {
            frameRow(CENTER, "C"),
            PANEL, PANEL, PANEL, PANEL, PANEL, FRAME
    };

    private RazborGeympleyaPatterns() {}

    private static String frameRow(int start, String parts) {
        return FRAME.substring(0, start) + parts + FRAME.substring(start + parts.length());
    }

    public static BlockPattern create(MultiblockMachineDefinition definition) {
        return FactoryBlockPattern.start()
                .aisle(FRAME, FRAME, FRAME, FRAME, FRAME, FRAME, FRAME)
                .aisle(FRONT)
                .where('C', controller(blocks(definition.getBlock())))
                .where('P', frameOrHatch())
                .where('X', blocks(SkufBlocks.brokenMonitorBlock().get()))
                .build();
    }

    public static List<MultiblockShapeInfo> preview(MultiblockMachineDefinition definition) {
        return List.of(preview(definition, Direction.NORTH), preview(definition, Direction.SOUTH));
    }

    // Both examples use the same pattern. Only glass and the controller have dedicated positions.
    private static MultiblockShapeInfo preview(MultiblockMachineDefinition definition, Direction hatchFacing) {
        var builder = MultiblockShapeInfo.builder()
                .where('C', definition, Direction.SOUTH)
                .where('P', SkufBlocks.pokhuitFrame().getDefaultState())
                .where('X', SkufBlocks.brokenMonitorBlock().getDefaultState())
                .where('E', GTMachines.ENERGY_INPUT_HATCH[GTValues.HV], hatchFacing)
                .where('I', GTMachines.ITEM_IMPORT_BUS[GTValues.HV], hatchFacing)
                .where('O', GTMachines.FLUID_EXPORT_HATCH[GTValues.HV], hatchFacing);
        boolean maintenance = ConfigHolder.INSTANCE.machines.enableMaintenance;
        if (maintenance) builder.where('M', GTMachines.MAINTENANCE_HATCH, hatchFacing);
        if (hatchFacing == Direction.NORTH) {
            String serviceRow = frameRow(CENTER - 2, maintenance ? "IEPMO" : "IEPPO");
            return builder.aisle(serviceRow, FRAME, FRAME, FRAME, FRAME, FRAME, FRAME).aisle(FRONT).build();
        }
        var front = FRONT.clone();
        front[3] = "I" + "X".repeat(SCREEN_WIDTH) + "O";
        front[HEIGHT - 1] = frameRow(CENTER, "E");
        if (maintenance) front[0] = frameRow(CENTER, "CM");
        return builder.aisle(FRAME, FRAME, FRAME, FRAME, FRAME, FRAME, FRAME).aisle(front).build();
    }

    private static TraceabilityPredicate frameOrHatch() {
        return blocks(SkufBlocks.pokhuitFrame().get())
                .or(ability(PartAbility.INPUT_ENERGY, GTValues.tiersBetween(GTValues.HV, GTValues.MAX))
                        .setMinGlobalLimited(1)
                        .setMaxGlobalLimited(2))
                .or(abilities(PartAbility.MAINTENANCE)
                        .setMinGlobalLimited(ConfigHolder.INSTANCE.machines.enableMaintenance ? 1 : 0)
                        .setMaxGlobalLimited(1))
                .or(abilities(PartAbility.IMPORT_ITEMS)
                        .setMinGlobalLimited(1)
                        .setMaxGlobalLimited(2))
                .or(abilities(PartAbility.EXPORT_FLUIDS)
                        .setMinGlobalLimited(1)
                        .setMaxGlobalLimited(2));
    }
}
