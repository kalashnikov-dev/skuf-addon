package com.arturgpt.skufaddon.common.machine.multiblock.sauna;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.common.config.SkufBalanceConfig;
import com.arturgpt.skufaddon.common.data.SkufMaterials;
import com.arturgpt.skufaddon.common.data.SkufMultiblockMachines;
import com.arturgpt.skufaddon.common.data.SkufSingleblockMachines;

import com.gregtechceu.gtceu.api.GTValues;
import com.gregtechceu.gtceu.api.capability.recipe.IO;
import com.gregtechceu.gtceu.api.machine.MetaMachine;
import com.gregtechceu.gtceu.api.machine.trait.RecipeLogic;
import com.gregtechceu.gtceu.common.data.GTBlocks;
import com.gregtechceu.gtceu.common.data.GTMaterials;
import com.gregtechceu.gtceu.common.machine.multiblock.part.DiodePartMachine;
import com.gregtechceu.gtceu.common.machine.multiblock.part.EnergyHatchPartMachine;
import com.gregtechceu.gtceu.common.machine.multiblock.part.FluidHatchPartMachine;
import com.gregtechceu.gtceu.common.machine.multiblock.part.MaintenanceHatchPartMachine;

import net.minecraft.core.BlockPos;
import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.world.level.block.Blocks;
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
        if (sauna.isCooling()) h.fail("A blocked sauna must not cool machines for free");
        int batch = sauna.getWarmVibeSteamAmountPerCycle();
        outHatch.tank.setFluidInTank(0, SkufMaterials.warmVibeSteam.getFluid(outCap - batch + 1));
        logic.serverTick();
        if (!logic.isWaiting() || inHatch.tank.getFluidInTank(0).getAmount() != inCap ||
                energyHatch.energyContainer.getEnergyStored() != initialEnergy) {
            h.fail("One mB short of a full batch must still pause the sauna");
        }
        outHatch.tank.setFluidInTank(0, SkufMaterials.warmVibeSteam.getFluid(outCap - batch));
        for (int tick = 0; tick < 19; tick++) logic.serverTick();
        if (outHatch.tank.getFluidInTank(0).getAmount() != outCap - batch) h.fail("Steam issued too early");
        outHatch.tank.setFluidInTank(0, SkufMaterials.warmVibeSteam.getFluid(outCap));
        for (int tick = 0; tick < 25; tick++) logic.serverTick();
        if (!logic.isWaiting() || sauna.isCooling()) h.fail("Blocked mid-batch sauna kept cooling");
        outHatch.tank.setFluidInTank(0, SkufMaterials.warmVibeSteam.getFluid(outCap - batch));
        logic.serverTick();
        if (!sauna.isCooling() || outHatch.tank.getFluidInTank(0).getAmount() != outCap ||
                inHatch.tank.getFluidInTank(0).getAmount() != inCap - sauna.getWaterRatePerSecond() ||
                energyHatch.energyContainer.getEnergyStored() != initialEnergy - 20 * 384) {
            h.fail("Expected one paid EV batch after freeing exactly one batch of output space");
        }
        logic.serverTick();
        if (!logic.isWaiting() || sauna.isCooling()) h.fail("Cooling continued after the hatch filled");
        h.succeed();
    }

    @GameTest(template = "gameplay_screen", timeoutTicks = 60)
    public static void noPowerOrWaterPausesBothInputsAndCooling(GameTestHelper h) {
        var sauna = formSauna(h);
        if (sauna == null) return;
        var water = sauna.getInputFluidHandlers();
        var energy = sauna.getInputEnergyContainers();
        var logic = sauna.getRecipeLogic();
        water.setFluidInTank(0, GTMaterials.Water.getFluid(1000));
        energy.changeEnergy(383);
        logic.serverTick();
        if (!logic.isWaiting() || water.getFluidInTank(0).getAmount() != 1000) {
            h.fail("Unpowered warmup drained water");
        }
        logic.adjustHeatAmount(100);
        logic.serverTick();
        if (!logic.isWaiting() || sauna.isCooling() || water.getFluidInTank(0).getAmount() != 1000 ||
                energy.getEnergyStored() != 383) {
            h.fail("Hot sauna worked without enough EU");
        }
        energy.changeEnergy(1);
        water.setFluidInTank(0, GTMaterials.Water.getFluid(1));
        logic.serverTick();
        if (!logic.isWaiting() || sauna.isCooling() || energy.getEnergyStored() != 384) {
            h.fail("Sauna spent energy without enough water");
        }
        water.setFluidInTank(0, GTMaterials.Water.getFluid(1000));
        logic.adjustHeatAmount(100);
        logic.serverTick();
        if (!sauna.isCooling() || energy.getEnergyStored() != 0 || water.getFluidInTank(0).getAmount() != 996) {
            h.fail("Expected exactly one paid tick to restart cooling");
        }
        h.succeed();
    }

    @GameTest(template = "gameplay_screen", timeoutTicks = 40, batch = "sauna_water_config")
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
            SkufBalanceConfig.SAUNA_BASE_WATER_CONSUME_MB.set(83);
            var input = sauna.getInputFluidHandlers();
            input.setFluidInTank(0, GTMaterials.Water.getFluid(1000));
            sauna.getInputEnergyContainers().changeEnergy(20 * 384);
            var logic = sauna.getRecipeLogic();
            logic.adjustHeatAmount(100);
            for (int tick = 0; tick < 20; tick++) logic.serverTick();
            if (sauna.getWaterRatePerSecond() != 83 || input.getFluidInTank(0).getAmount() != 917) {
                h.fail("Non-multiple of 20 was lost from the configured water rate");
            }
            SkufBalanceConfig.SAUNA_BASE_WATER_CONSUME_MB.set(1);
            sauna.getInputEnergyContainers().changeEnergy(20 * 384);
            for (int tick = 0; tick < 20; tick++) logic.serverTick();
            if (input.getFluidInTank(0).getAmount() != 916 || !sauna.isCooling()) {
                h.fail("Expected exactly 1 mB over 20 paid ticks at the minimum configured rate");
            }
        } finally {
            SkufBalanceConfig.SAUNA_BASE_WATER_CONSUME_MB.set(prev);
        }
        h.succeed();
    }

    @GameTest(template = "gameplay_screen", timeoutTicks = 80)
    public static void fiveMaintenanceProblemsOnEvStallsWithoutDrainingResources(GameTestHelper h) {
        var sauna = formSauna(h);
        if (sauna == null) return;

        FluidHatchPartMachine inHatch = null;
        EnergyHatchPartMachine energyHatch = null;
        MaintenanceHatchPartMachine maint = null;
        for (var part : sauna.getParts()) {
            if (part instanceof FluidHatchPartMachine fh && fh.tank.getHandlerIO() == IO.IN) inHatch = fh;
            else if (part instanceof EnergyHatchPartMachine eh) energyHatch = eh;
            else if (part instanceof MaintenanceHatchPartMachine mh) maint = mh;
        }
        if (inHatch == null || energyHatch == null || maint == null) {
            h.fail("Missing sauna hatches");
            return;
        }
        // In GTCEu maintenance bitmask, 1 = fixed and 0 = problem (bit 0 fixed, bits 1..5 broken).
        maint.setMaintenanceProblems((byte) 0b000001);
        if (maint.getNumMaintenanceProblems() != 5) {
            h.fail("Expected 5 maintenance problems, got " + maint.getNumMaintenanceProblems());
            return;
        }

        int inCap = inHatch.tank.getTankCapacity(0);
        inHatch.tank.setFluidInTank(0, GTMaterials.Water.getFluid(inCap));
        long initialEnergy = energyHatch.energyContainer.getEnergyCapacity();
        energyHatch.energyContainer.setEnergyStored(initialEnergy);

        var logic = sauna.getRecipeLogic();
        for (int t = 0; t < 25; t++) {
            logic.serverTick();
            if (logic.getStatus() == RecipeLogic.Status.WORKING) {
                h.fail("Cold sauna with 5 problems entered WORKING at tick " + t);
                return;
            }
        }
        if (!logic.isWaiting()) {
            h.fail("Expected waiting status at 5 problems, got " + logic.getStatus());
            return;
        }
        if (inHatch.tank.getFluidInTank(0).getAmount() != inCap) {
            h.fail("Expected no water drained at 5 problems");
            return;
        }
        if (energyHatch.energyContainer.getEnergyStored() != initialEnergy) {
            h.fail("Expected no EU drained at 5 problems");
            return;
        }
        h.succeed();
    }

    @GameTest(template = "gameplay_screen", timeoutTicks = 60)
    public static void formsWithoutPassthroughHatch(GameTestHelper h) {
        var def = SkufMultiblockMachines.SAUNA_EGORA;
        var cells = def.getMatchingShapes().get(0).getBlocks();
        BlockPos origin = new BlockPos(2, 1, 2);
        BlockPos controllerRel = null;
        for (int x = 0; x < cells.length; x++) {
            for (int y = 0; y < cells[x].length; y++) {
                for (int z = 0; z < cells[x][y].length; z++) {
                    var state = cells[x][y][z].getBlockState();
                    BlockPos pos = origin.offset(x, y, z);
                    if (state.is(def.getBlock())) controllerRel = pos;
                    if (!state.isAir()) {
                        h.setBlock(pos, state);
                        if (MetaMachine.getMachine(h.getLevel(), h.absolutePos(pos)) instanceof DiodePartMachine) {
                            h.setBlock(pos, GTBlocks.PLASTCRETE.getDefaultState());
                        }
                    }
                }
            }
        }
        if (controllerRel == null) {
            h.fail("Sauna shape missing controller");
            return;
        }
        var sauna = (SaunaEgoraMachine) MetaMachine.getMachine(h.getLevel(), h.absolutePos(controllerRel));
        if (sauna == null || !sauna.checkPatternWithLock()) {
            h.fail("Expected sauna to form without PASSTHROUGH_HATCH");
            return;
        }
        sauna.onStructureFormed();
        if (!sauna.isFormed()) {
            h.fail("Expected sauna.isFormed() == true without PASSTHROUGH_HATCH");
            return;
        }
        h.succeed();
    }

    @GameTest(template = "gameplay_screen", timeoutTicks = 80)
    public static void removingTiltReceiverDropsSteamRateAndUnformedVoltageIsEv(GameTestHelper h) {
        var def = SkufMultiblockMachines.SAUNA_EGORA;
        var cells = def.getMatchingShapes().get(0).getBlocks();
        BlockPos origin = new BlockPos(2, 1, 2);
        BlockPos controllerRel = null;
        BlockPos cavityAirRel = null;
        for (int x = 0; x < cells.length; x++) {
            for (int y = 0; y < cells[x].length; y++) {
                for (int z = 0; z < cells[x][y].length; z++) {
                    var state = cells[x][y][z].getBlockState();
                    BlockPos pos = origin.offset(x, y, z);
                    if (state.is(def.getBlock())) controllerRel = pos;
                    if (!state.isAir()) {
                        h.setBlock(pos, state);
                    } else if (y == 1 && cavityAirRel == null && x > 2 && z > 2) {
                        cavityAirRel = pos;
                    }
                }
            }
        }
        if (controllerRel == null || cavityAirRel == null) {
            h.fail("Missing controller or cavity cell");
            return;
        }
        var sauna = (SaunaEgoraMachine) MetaMachine.getMachine(h.getLevel(), h.absolutePos(controllerRel));
        if (sauna == null) {
            h.fail("Missing sauna controller");
            return;
        }
        if (sauna.getMaxVoltage() != GTValues.V[GTValues.EV]) {
            h.fail("Expected unformed getMaxVoltage() == " + GTValues.V[GTValues.EV] + ", got " +
                    sauna.getMaxVoltage());
            return;
        }
        h.setBlock(cavityAirRel, SkufSingleblockMachines.CNC_MACHINE[GTValues.LV].getBlock());
        if (!sauna.checkPatternWithLock()) {
            h.fail("Failed to form sauna with tilt machine inside");
            return;
        }
        sauna.onStructureFormed();
        if (sauna.getSaunaReceiverCount() != 1) {
            h.fail("Expected 1 bound receiver, got " + sauna.getSaunaReceiverCount());
            return;
        }
        int rateWithMachine = sauna.getWarmVibeSteamRatePerSecond();
        h.setBlock(cavityAirRel, Blocks.AIR);
        if (sauna.getSaunaReceiverCount() != 0) {
            h.fail("Expected 0 receivers after breaking tilt machine, got " + sauna.getSaunaReceiverCount());
            return;
        }
        if (sauna.getWarmVibeSteamRatePerSecond() >= rateWithMachine) {
            h.fail("Expected steam rate to drop after removing tilt machine, before=" + rateWithMachine + " after=" +
                    sauna.getWarmVibeSteamRatePerSecond());
            return;
        }
        sauna.onStructureInvalid();
        sauna.getRecipeLogic().serverTick();
        h.succeed();
    }
}
