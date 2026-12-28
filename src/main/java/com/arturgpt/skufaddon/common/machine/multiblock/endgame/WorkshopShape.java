package com.arturgpt.skufaddon.common.machine.multiblock.endgame;

import com.arturgpt.skufaddon.common.data.SkufBlocks;

import com.gregtechceu.gtceu.api.machine.MultiblockMachineDefinition;
import com.gregtechceu.gtceu.api.machine.multiblock.PartAbility;
import com.gregtechceu.gtceu.api.pattern.BlockPattern;
import com.gregtechceu.gtceu.api.pattern.FactoryBlockPattern;
import com.gregtechceu.gtceu.api.pattern.MultiblockShapeInfo;
import com.gregtechceu.gtceu.config.ConfigHolder;

import net.minecraft.core.Direction;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.Blocks;

import java.util.List;

import static com.gregtechceu.gtceu.api.GTValues.*;
import static com.gregtechceu.gtceu.api.pattern.Predicates.*;
import static com.gregtechceu.gtceu.common.data.GTMachines.*;

/** Bottom-up layers. Port letters specify an example and minima, not fixed hatch positions. */
public record WorkshopShape(int tier, int minimum, String[][] layers) {

    private int count(char c) {
        int n = 0;
        for (var layer : layers)
            for (var row : layer) for (int i = 0; i < row.length(); i++) if (row.charAt(i) == c) n++;
        return n;
    }

    private String[] aisle(int z, boolean preview) {
        String[] result = new String[layers.length];
        for (int y = 0; y < layers.length; y++) {
            var row = layers[y][z];
            result[y] = preview ? row : row.replaceAll("[IELMO]", "P");
        }
        return result;
    }

    public Block shellBlock() {
        return switch (tier) {
            case ZPM -> SkufBlocks.SILENCE_CASING.get();
            case UV -> SkufBlocks.FACTORY_CASING.get();
            case UHV -> SkufBlocks.CHECKPOINT_CASING.get();
            default -> throw new IllegalArgumentException("Invalid workshop tier " + tier);
        };
    }

    private Block block(char c) {
        return switch (c) {
            case 'A', 'P' -> shellBlock();
            case 'R' -> tier == ZPM ? SkufBlocks.SILENCE_LATTICE.get() : SkufBlocks.HEART_CONDUIT.get();
            case 'D' -> SkufBlocks.DUSK_LANTERN.get();
            case 'G' -> SkufBlocks.GATE_SECTION.get();
            case 'B' -> SkufBlocks.CASING_PROVAL_CONCRETE.get();
            case 'T' -> SkufBlocks.FACTORY_TRUSS.get();
            case 'H' -> SkufBlocks.URAL_HEART_BLOCK.get();
            case 'S' -> SkufBlocks.SILENCE_PROJECTOR.get();
            default -> throw new IllegalArgumentException("Unknown symbol " + c);
        };
    }

    public BlockPattern pattern(MultiblockMachineDefinition def) {
        var shell = blocks(block('P')).setMinGlobalLimited(minimum)
                .or(abilities(PartAbility.IMPORT_ITEMS).setMinGlobalLimited(count('I')))
                .or(abilities(PartAbility.IMPORT_FLUIDS).setMinGlobalLimited(count('L')))
                .or(ability(PartAbility.INPUT_ENERGY, tiersBetween(tier, MAX)).setMinGlobalLimited(1)
                        .setMaxGlobalLimited(2));
        if (count('O') > 0) shell = shell.or(abilities(PartAbility.EXPORT_ITEMS).setMinGlobalLimited(count('O')));
        if (ConfigHolder.INSTANCE.machines.enableMaintenance)
            shell = shell.or(abilities(PartAbility.MAINTENANCE).setExactLimit(1));
        var b = FactoryBlockPattern.start();
        for (int z = 0; z < layers[0].length; z++) b.aisle(aisle(z, false));
        b.where('C', controller(blocks(def.getBlock()))).where('P', shell).where(' ', any()).where('.', air());
        for (char key : "ARSBTHGD".toCharArray()) if (count(key) > 0) b.where(key, blocks(block(key)));
        return b.build();
    }

    public List<MultiblockShapeInfo> preview(MultiblockMachineDefinition def) {
        int io = Math.min(tier, UV);
        var b = MultiblockShapeInfo.builder().where('C', def, Direction.SOUTH)
                .where('P', block('P').defaultBlockState()).where('.', Blocks.AIR.defaultBlockState())
                .where(' ', Blocks.AIR.defaultBlockState())
                .where('I', ITEM_IMPORT_BUS[io], Direction.SOUTH).where('L', FLUID_IMPORT_HATCH[io], Direction.SOUTH)
                .where('O', ITEM_EXPORT_BUS[io], Direction.SOUTH)
                .where('E', ENERGY_INPUT_HATCH[tier], tier == UHV ? Direction.WEST : Direction.NORTH);
        if (ConfigHolder.INSTANCE.machines.enableMaintenance) b.where('M', MAINTENANCE_HATCH, Direction.SOUTH);
        else b.where('M', block('P').defaultBlockState());
        for (char key : "ARSBTHGD".toCharArray()) if (count(key) > 0) b.where(key, block(key).defaultBlockState());
        for (int z = 0; z < layers[0].length; z++) b.aisle(aisle(z, true));
        return List.of(b.build());
    }
}
