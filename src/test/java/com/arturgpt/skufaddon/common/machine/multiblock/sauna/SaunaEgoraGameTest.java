package com.arturgpt.skufaddon.common.machine.multiblock.sauna;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.common.config.SkufBalanceConfig;
import com.arturgpt.skufaddon.common.data.SkufMaterials;
import com.arturgpt.skufaddon.common.data.SkufMultiblockMachines;

import com.gregtechceu.gtceu.api.capability.recipe.IO;
import com.gregtechceu.gtceu.api.machine.MetaMachine;
import com.gregtechceu.gtceu.api.machine.trait.RecipeLogic;
import com.gregtechceu.gtceu.common.data.GTMaterials;
import com.gregtechceu.gtceu.common.machine.multiblock.part.EnergyHatchPartMachine;
import com.gregtechceu.gtceu.common.machine.multiblock.part.FluidHatchPartMachine;
import com.gregtechceu.gtceu.common.machine.multiblock.part.MaintenanceHatchPartMachine;

import net.minecraft.core.BlockPos;
import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;

@PrefixGameTestTemplate(false)
@GameTestHolder(SkufAddon.MOD_ID)
public final class SaunaEgoraGameTest {

    private SaunaEgoraGameTest() {}

    private static SaunaEgoraMachine formSauna(GameTestHelper h) {
        var def = SkufMultiblockMachines.SAUNA_EGORA;
        var cells = def.getMatchingShapes().get(0).getBlocks();
        BlockPos origin = new BlockPos(2, 1, 2);
        BlockPos controllerRel = null;
        for (int x = 0; x < cells.length; x++) {
            for (int y = 0; y < cells[x].length; y++) {
                for (int z = 0; z < cells[x][y].length; z++) {
                    var state = cells[x][y][z].getBlockState();
                    BlockPos pos = origin.offset(x, y, z);
                    if (state.is(def.getBlock())) {
                        controllerRel = pos;
                    }
                    if (!state.isAir()) {
                        h.setBlock(pos, state);
                    }
                }
            }
        }
        if (controllerRel == null) {
            h.fail("Sauna shape info missing controller block");
            return null;
        }
        var machine = (SaunaEgoraMachine) MetaMachine.getMachine(h.getLevel(), h.absolutePos(controllerRel));
        if (machine == null || !machine.checkPatternWithLock()) {
            h.fail("Failed to form SaunaEgora at " + controllerRel);
            return null;
        }
        machine.onStructureFormed();
        for (var part : machine.getParts()) {
            if (part instanceof MaintenanceHatchPartMachine hatch) {
                hatch.fixAllMaintenanceProblems();
            }
        }
        return machine;
    }

    @GameTest(template = "gameplay_screen", timeoutTicks = 60)
    public static void fullOutputHatchPausesWithoutConsumingWaterOrEnergy(GameTestHelper h) {
        var sauna = formSauna(h);
        if (sauna == null) return;

        FluidHatchPartMachine inHatch = null;
        FluidHatchPartMachine outHatch = null;
        EnergyHatchPartMachine energyHatch = null;
        for (var part : sauna.getParts()) {
            if (part instanceof FluidHatchPartMachine fh) {
                if (fh.tank.getHandlerIO() == IO.IN) inHatch = fh;
                if (fh.tank.getHandlerIO() == IO.OUT) outHatch = fh;
            } else if (part instanceof EnergyHatchPartMachine eh) {
                energyHatch = eh;
            }
        }
        if (inHatch == null || outHatch == null || energyHatch == null) {
            h.fail("Missing sauna hatches: in=" + inHatch + " out=" + outHatch + " energy=" + energyHatch);
            return;
        }

        int inCap = inHatch.tank.getTankCapacity(0);
        int outCap = outHatch.tank.getTankCapacity(0);
        inHatch.tank.setFluidInTank(0, GTMaterials.Water.getFluid(inCap));
        outHatch.tank.setFluidInTank(0, SkufMaterials.warmVibeSteam.getFluid(outCap));
        long initialEnergy = energyHatch.energyContainer.getEnergyCapacity();
        energyHatch.energyContainer.setEnergyStored(initialEnergy);

        var logic = sauna.getRecipeLogic();
        logic.adjustHeatAmount(100);
        if (!sauna.isHot()) {
            h.fail("Expected sauna to be hot at 100% heat");
            return;
        }

        for (int t = 0; t < 25; t++) {
            logic.serverTick();
            if (logic.getStatus() == RecipeLogic.Status.WORKING) {
                h.fail("Sauna flickered to WORKING while output hatch was full at tick " + t);
                return;
            }
        }
        int remainingWater = inHatch.tank.getFluidInTank(0).getAmount();
        long remainingEnergy = energyHatch.energyContainer.getEnergyStored();
        if (remainingWater != inCap) {
            h.fail("Expected no water consumed when output is full, drained=" + (inCap - remainingWater) + " mB");
            return;
        }
        if (remainingEnergy != initialEnergy) {
            h.fail("Expected no EU consumed when output is full, drained=" + (initialEnergy - remainingEnergy) + " EU");
            return;
        }
        h.succeed();
    }

    @GameTest(template = "gameplay_screen", timeoutTicks = 40)
    public static void waterConsumptionHonorsBaseConfig(GameTestHelper h) {
        var sauna = formSauna(h);
        if (sauna == null) return;

        int prev = SkufBalanceConfig.SAUNA_BASE_WATER_CONSUME_MB.get();
        try {
            SkufBalanceConfig.SAUNA_BASE_WATER_CONSUME_MB.set(160);
            int perTick = sauna.getWaterAmountPerTick();
            if (perTick < 8) {
                h.fail("Expected >= 8 mB/tick when baseWaterConsumeMB=160, got " + perTick);
                return;
            }
        } finally {
            SkufBalanceConfig.SAUNA_BASE_WATER_CONSUME_MB.set(prev);
        }
        h.succeed();
    }
}
