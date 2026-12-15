package com.arturgpt.skufaddon.common.machine.singleblock.tilt;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.common.data.SkufSingleblockMachines;

import com.gregtechceu.gtceu.api.GTValues;
import com.gregtechceu.gtceu.api.data.tag.TagPrefix;
import com.gregtechceu.gtceu.api.machine.MetaMachine;
import com.gregtechceu.gtceu.common.blockentity.CableBlockEntity;
import com.gregtechceu.gtceu.common.data.GTMachines;
import com.gregtechceu.gtceu.common.data.GTMaterialBlocks;
import com.gregtechceu.gtceu.common.data.GTMaterials;
import com.gregtechceu.gtceu.common.machine.electric.BatteryBufferMachine;

import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.Blocks;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;

@PrefixGameTestTemplate(false)
@GameTestHolder(SkufAddon.MOD_ID)
public final class HiddenTiltGameTest {

    private HiddenTiltGameTest() {}

    /**
     * Regression test for hidden-tilt discharge latch:
     * 1) Machine climbs to hiddenTilt=95 with NO cable attached (must NOT falsely latch discharge flags).
     * 2) After 15 ticks, player connects an LV Tin Cable + LV 4A Battery Buffer.
     * 3) Within ~30 ticks, cable must melt and Battery Buffer must explode.
     */
    @GameTest(template = "empty_5x5", timeoutTicks = 100)
    public static void hiddenTiltMeltsCableAndExplodesBufferOnReconnect(GameTestHelper helper) {
        // Solid stone floor so melted cable fire can spawn cleanly
        for (int x = 0; x < 5; x++) {
            for (int z = 0; z < 5; z++) {
                helper.setBlock(new BlockPos(x, 0, z), Blocks.STONE);
            }
        }

        BlockPos machineRel = new BlockPos(1, 1, 2);
        BlockPos cableRel = new BlockPos(2, 1, 2);
        BlockPos bufferRel = new BlockPos(3, 1, 2);

        Block cncBlock = SkufSingleblockMachines.CNC_MACHINE[GTValues.LV].getBlock();
        helper.setBlock(machineRel, cncBlock);

        MetaMachine machine = MetaMachine.getMachine(helper.getLevel(), helper.absolutePos(machineRel));
        if (!(machine instanceof SkufTiltMachine tiltMachine)) {
            helper.fail("Expected SkufTiltMachine at " + machineRel);
            return;
        }
        SkufTiltRecipeLogic logic = (SkufTiltRecipeLogic) tiltMachine.getRecipeLogic();
        logic.setHiddenTiltForTest(95);

        // Wait 15 ticks with nothing attached — old buggy code would latch hiddenCableDischarged/hiddenGearDischarged
        helper.runAtTickTime(15, () -> {
            Block cableBlock = GTMaterialBlocks.CABLE_BLOCKS.get(TagPrefix.cableGtSingle, GTMaterials.Tin).get();
            Block bufferBlock = GTMachines.BATTERY_BUFFER_4[GTValues.LV].getBlock();
            helper.setBlock(cableRel, cableBlock);
            helper.setBlock(bufferRel, bufferBlock);

            if (helper.getBlockEntity(cableRel) instanceof CableBlockEntity cable) {
                cable.setConnection(Direction.WEST, true, false);
                cable.setConnection(Direction.EAST, true, false);
            }
        });

        helper.succeedWhen(() -> {
            if (helper.getTick() < 20) {
                helper.fail("Waiting for cable/buffer reconnect at tick 15");
                return;
            }
            boolean cableStillThere = helper.getBlockEntity(cableRel) instanceof CableBlockEntity;
            MetaMachine bufferStillThere = MetaMachine.getMachine(helper.getLevel(), helper.absolutePos(bufferRel));
            if (cableStillThere) {
                helper.fail("Expected LV Tin Cable at " + cableRel + " to melt from hidden tilt discharge");
            }
            if (bufferStillThere instanceof BatteryBufferMachine) {
                helper.fail("Expected LV Battery Buffer at " + bufferRel + " to explode from hidden tilt discharge");
            }
        });
    }
}
