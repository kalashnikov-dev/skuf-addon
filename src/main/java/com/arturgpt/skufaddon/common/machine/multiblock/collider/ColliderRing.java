package com.arturgpt.skufaddon.common.machine.multiblock.collider;

import com.arturgpt.skufaddon.common.data.SkufBlocks;

import com.gregtechceu.gtceu.api.machine.MultiblockMachineDefinition;
import com.gregtechceu.gtceu.api.machine.multiblock.PartAbility;
import com.gregtechceu.gtceu.api.pattern.BlockPattern;
import com.gregtechceu.gtceu.api.pattern.FactoryBlockPattern;
import com.gregtechceu.gtceu.api.pattern.MultiblockShapeInfo;
import com.gregtechceu.gtceu.common.data.GTBlocks;
import com.gregtechceu.gtceu.config.ConfigHolder;

import net.minecraft.core.Direction;
import net.minecraft.world.level.block.Blocks;

import java.util.List;

import static com.gregtechceu.gtceu.api.GTValues.*;
import static com.gregtechceu.gtceu.api.pattern.Predicates.*;
import static com.gregtechceu.gtceu.common.data.GTMachines.*;

public final class ColliderRing {

    private ColliderRing() {}

    // Bottom up, north to south. Dots reserve the beam path, spaces leave external corners free.
    private static final String[][] LAYERS = {
            { "   .PPP.   ", "  P.PPP.P  ", " PP.....PP ", "...........", "PP.......PP", "PP.......PP", "PP.......PP",
                    "...........", " PP.....PP ", "  P.PPP.P  ", "   .PPP.   " },
            { "   PPPPP   ", "  PPPPPPP  ", " PPP...PPP ", "PPP.....PPP", "PP.......PP", "PP.......PP", "PP.......PP",
                    "PPP.....PPP", " PPP...PPP ", "  PPPPPPP  ", "   PPCPP   " },
            { "   PHPHP   ", "  PP...PP  ", " PH.....HP ", "PP.......PP", "H.........H", "P.........P", "H.........H",
                    "PP.......PP", " PH.....HP ", "  PP...PP  ", "   PHPHP   " },
            { "   P.F.P   ", "  .......  ", " ......... ", "P.........P", "...........", "F.........F", "...........",
                    "P.........P", " ......... ", "  .......  ", "   P.F.P   " },
            { "   .PPP.   ", "  .......  ", " ......... ", "...........", "P.........P", "P.........P", "P.........P",
                    "...........", " ......... ", "  .......  ", "   .PPP.   " }
    };

    private static String[] aisle(int z) {
        String[] result = new String[LAYERS.length];
        for (int y = 0; y < result.length; y++) result[y] = LAYERS[y][z];
        return result;
    }

    public static BlockPattern pattern(MultiblockMachineDefinition definition) {
        var shell = blocks(SkufBlocks.COLLISION_CASING.get()).setMinGlobalLimited(128)
                .or(abilities(PartAbility.IMPORT_ITEMS).setMinGlobalLimited(1))
                .or(abilities(PartAbility.IMPORT_FLUIDS).setMinGlobalLimited(2))
                .or(abilities(PartAbility.EXPORT_ITEMS).setMinGlobalLimited(2))
                .or(ability(PartAbility.INPUT_ENERGY, tiersBetween(LuV, MAX)).setMinGlobalLimited(1)
                        .setMaxGlobalLimited(2));
        if (ConfigHolder.INSTANCE.machines.enableMaintenance) {
            shell = shell.or(abilities(PartAbility.MAINTENANCE).setExactLimit(1));
        }
        var pattern = FactoryBlockPattern.start();
        for (int z = 0; z < 11; z++) pattern.aisle(aisle(z));
        return pattern.where('C', controller(blocks(definition.getBlock())))
                .where('P', shell)
                .where('H', blocks(GTBlocks.COIL_HSSG.get()))
                .where('F', blocks(SkufBlocks.UGAR_FOCUS_MODULE.get()))
                .where('.', air()).where(' ', any()).build();
    }

    public static List<MultiblockShapeInfo> preview(MultiblockMachineDefinition definition) {
        var view = MultiblockShapeInfo.builder()
                .where('C', definition, Direction.SOUTH)
                .where('P', SkufBlocks.COLLISION_CASING.getDefaultState())
                .where('H', GTBlocks.COIL_HSSG.getDefaultState())
                .where('F', SkufBlocks.UGAR_FOCUS_MODULE.getDefaultState())
                .where('I', ITEM_IMPORT_BUS[LuV], Direction.SOUTH)
                .where('O', ITEM_EXPORT_BUS[LuV], Direction.SOUTH)
                .where('L', FLUID_IMPORT_HATCH[LuV], Direction.NORTH)
                .where('E', ENERGY_INPUT_HATCH[LuV], Direction.NORTH)
                .where('M', MAINTENANCE_HATCH, Direction.SOUTH)
                .where('.', Blocks.AIR.defaultBlockState()).where(' ', Blocks.AIR.defaultBlockState());
        for (int z = 0; z < 11; z++) {
            var rows = aisle(z);
            if (z == 0) rows[1] = "   PLELP   ";
            if (z == 10) rows[1] = ConfigHolder.INSTANCE.machines.enableMaintenance ? "   IMCOO   " : "   IPCOO   ";
            view.aisle(rows);
        }
        return List.of(view.build());
    }
}
