package com.arturgpt.skufaddon.common.machine.multiblock.gameplay;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.common.data.SkufBlocks;
import com.arturgpt.skufaddon.common.data.SkufMultiblockMachines;
import com.arturgpt.skufaddon.common.data.SkufRecipeTypes;

import com.gregtechceu.gtceu.api.machine.MetaMachine;
import com.gregtechceu.gtceu.api.machine.multiblock.WorkableElectricMultiblockMachine;

import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.Rotation;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;

import java.util.ArrayList;

@PrefixGameTestTemplate(false)
@GameTestHolder(SkufAddon.MOD_ID)
public final class GameplayScreenGameTest {

    @GameTest(template = "gameplay_screen")
    public static void hatchesAnywhereOnFrame(GameTestHelper h) {
        var shapes = SkufMultiblockMachines.RAZBOR_GEYMPLAYA.getMatchingShapes();
        if (shapes.size() != 2) h.fail("expected front and rear hatch examples");
        var slots = new ArrayList<BlockPos>();
        var parts = new ArrayList<BlockPos>();
        var controller = new BlockPos(7, 1, 1);
        for (var shape : shapes) {
            var cells = shape.getBlocks();
            slots.clear();
            parts.clear();
            for (int x = 0; x < 15; x++) for (int y = 0; y < 7; y++) for (int z = 0; z < 2; z++) {
                var pos = new BlockPos(x, y + 1, z);
                var state = cells[x][y][z].getBlockState();
                h.setBlock(pos, state);
                if (pos.equals(controller) || state.is(SkufBlocks.brokenMonitorBlock().get())) continue;
                slots.add(pos);
                if (!state.is(SkufBlocks.pokhuitFrame().get())) parts.add(pos);
            }
            var machine = (WorkableElectricMultiblockMachine) MetaMachine.getMachine(h.getLevel(),
                    h.absolutePos(controller));
            if (slots.size() != 144 || parts.size() < 3 || machine == null || !machine.checkPatternWithLock())
                h.fail("invalid JEI hatch layout");
        }

        var machine = (WorkableElectricMultiblockMachine) MetaMachine.getMachine(h.getLevel(),
                h.absolutePos(controller));
        // Swap rather than duplicate parts so the global limits stay unchanged.
        for (var source : parts) {
            var hatch = h.getBlockState(source);
            for (var dest : slots) {
                if (source.equals(dest)) continue;
                var previous = h.getBlockState(dest);
                h.setBlock(source, previous);
                h.setBlock(dest, dest.getZ() == 0 ? hatch.rotate(Rotation.CLOCKWISE_180) : hatch);
                if (!machine.checkPatternWithLock()) h.fail(hatch + " rejected at " + dest);
                h.setBlock(dest, previous);
                h.setBlock(source, hatch);
            }
        }
        h.setBlock(controller.above(), h.getBlockState(parts.get(0)));
        if (machine.checkPatternWithLock()) h.fail("hatch accepted inside display");
        h.succeed();
    }

    @GameTest(template = "gameplay_screen")
    public static void twoLayerDisplay(GameTestHelper h) {
        var definition = SkufMultiblockMachines.RAZBOR_GEYMPLAYA;
        var cells = definition.getMatchingShapes().get(0).getBlocks();
        if (cells.length != 15 || cells[0].length != 7 || cells[0][0].length != 2) h.fail("wrong screen dimensions");
        if (!cells[7][0][1].getBlockState().is(definition.getBlock())) h.fail("controller is not centered");
        var origin = new BlockPos(8, 1, 8);
        for (var rotation : Rotation.values()) for (int mirror : new int[] { 1, -1 }) {
            var facing = rotation.rotate(Direction.SOUTH);
            var right = facing.getCounterClockWise();
            for (int x = 0; x < 15; x++) for (int y = 0; y < 7; y++) for (int z = 0; z < 2; z++) {
                var state = cells[x][y][z].getBlockState();
                boolean glass = z == 1 && x > 0 && x < 14 && y > 0 && y < 6;
                if (state.is(SkufBlocks.brokenMonitorBlock().get()) != glass) h.fail("glass outside aperture");
                var pos = origin.relative(right, mirror * (x - 7)).above(y).relative(facing, z - 1);
                h.setBlock(pos, state.rotate(rotation));
            }
            var machine = (WorkableElectricMultiblockMachine) MetaMachine.getMachine(h.getLevel(),
                    h.absolutePos(origin));
            if (machine == null || machine.getFrontFacing() != facing || !machine.checkPatternWithLock())
                h.fail("GT rejected screen facing " + facing);
            machine.onStructureFormed();
            for (int x = -6; x <= 6; x++) {
                if (!h.getBlockState(origin.relative(right, x).above(3))
                        .is(SkufBlocks.brokenMonitorBlock().get()))
                    h.fail("screen alignment " + facing);
            }
            var logic = machine.getRecipeLogic();
            if (logic.isWorking()) h.fail("screen already running");
            machine.getEnergyContainer().addEnergy(4096);
            logic.setupRecipe(SkufRecipeTypes.RAZBOR_GEYMPLAYA_RECIPES.recipeBuilder("glass_test")
                    .EUt(512).duration(8).buildRawRecipe());
            for (int i = 0; i < 4; i++) logic.handleRecipeWorking();
            if (!logic.isWorking() || logic.getProgressPercent() != 0.5) h.fail("recipe did not advance");
            machine.onStructureInvalid();
            if (logic.isWorking()) h.fail("broken screen still running");
            h.setBlock(origin.above(3), Blocks.AIR);
            if (machine.checkPatternWithLock()) h.fail("missing screen cell accepted");
            h.setBlock(origin.above(3), SkufBlocks.brokenMonitorBlock().get());
            h.setBlock(origin.above(3).relative(facing.getOpposite()), SkufBlocks.brokenMonitorBlock().get());
            if (machine.checkPatternWithLock()) h.fail("double glass accepted");
            for (int x = -7; x <= 7; x++) for (int y = 0; y < 7; y++) for (int z = -1; z <= 0; z++)
                h.setBlock(origin.relative(right, mirror * x).above(y).relative(facing, z), Blocks.AIR);
        }
        h.succeed();
    }
}
