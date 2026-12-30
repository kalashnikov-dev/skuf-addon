package com.arturgpt.skufaddon.common.machine.singleblock.tilt;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.common.config.SkufBalanceConfig;
import com.arturgpt.skufaddon.common.data.SkufItems;
import com.arturgpt.skufaddon.common.data.SkufSingleblockMachines;

import com.gregtechceu.gtceu.api.GTValues;
import com.gregtechceu.gtceu.api.data.tag.TagPrefix;
import com.gregtechceu.gtceu.api.gui.widget.SlotWidget;
import com.gregtechceu.gtceu.api.machine.MetaMachine;
import com.gregtechceu.gtceu.common.blockentity.CableBlockEntity;
import com.gregtechceu.gtceu.common.data.GTMachines;
import com.gregtechceu.gtceu.common.data.GTMaterialBlocks;
import com.gregtechceu.gtceu.common.data.GTMaterials;
import com.gregtechceu.gtceu.common.machine.electric.BatteryBufferMachine;

import com.lowdragmc.lowdraglib.gui.widget.TankWidget;

import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.network.chat.Component;
import net.minecraft.network.chat.contents.TranslatableContents;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.Blocks;
import net.minecraftforge.common.util.FakePlayerFactory;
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

    private static SkufTiltMachine reload(GameTestHelper h, BlockPos pos) {
        var nbt = h.getBlockEntity(pos).saveWithFullMetadata();
        var state = h.getBlockState(pos);
        h.setBlock(pos, Blocks.AIR);
        h.setBlock(pos, state);
        h.getBlockEntity(pos).load(nbt);
        return (SkufTiltMachine) MetaMachine.getMachine(h.getLevel(), h.absolutePos(pos));
    }

    @GameTest(template = "empty_5x5", timeoutTicks = 100)
    public static void capacitorAbsorbsOneRealDischarge(GameTestHelper h) {
        var pos = new BlockPos(1, 1, 2);
        var cable = pos.east();
        var buffer = cable.east();
        h.setBlock(pos, SkufSingleblockMachines.CNC_MACHINE[GTValues.MV].getBlock());
        var initial = (SkufTiltMachine) MetaMachine.getMachine(h.getLevel(), h.absolutePos(pos));
        var slot = initial.fuseSlot();
        if (slot.insertItem(0, SkufItems.BURNT_CAPACITOR.asStack(), false).isEmpty() ||
                slot.insertItem(0, SkufItems.CAPACITOR.asStack(3), false).getCount() != 2)
            h.fail("Only one fresh capacitor should fit");
        var machine = reload(h, pos);
        var logic = (SkufTiltRecipeLogic) machine.getRecipeLogic();
        logic.setHiddenTiltForTest(95);
        h.runAtTickTime(15, () -> {
            if (!machine.fuseSlot().getStackInSlot(0).is(SkufItems.CAPACITOR.get()))
                h.fail("Lost a capacitor on load or without a target");
            h.setBlock(cable, GTMaterialBlocks.CABLE_BLOCKS.get(TagPrefix.cableGtSingle, GTMaterials.Tin).get());
            h.setBlock(buffer, GTMachines.BATTERY_BUFFER_4[GTValues.LV].getBlock());
            var wire = (CableBlockEntity) h.getBlockEntity(cable);
            wire.setConnection(Direction.WEST, true, false);
            wire.setConnection(Direction.EAST, true, false);
        });
        h.runAtTickTime(35, () -> {
            if (logic.getHiddenTilt() != 0 || !(h.getBlockEntity(cable) instanceof CableBlockEntity) ||
                    !(MetaMachine.getMachine(h.getLevel(), h.absolutePos(buffer)) instanceof BatteryBufferMachine))
                h.fail("Capacitor failed to absorb both effects");
            var saved = reload(h, pos);
            if (!saved.fuseSlot().getStackInSlot(0).is(SkufItems.BURNT_CAPACITOR.get()))
                h.fail("Spent capacitor must survive NBT reload");
            ((SkufTiltRecipeLogic) saved.getRecipeLogic()).setHiddenTiltForTest(65);
        });
        h.runAtTickTime(60, () -> {
            if (h.getLevel().getBlockEntity(h.absolutePos(cable)) instanceof CableBlockEntity)
                h.fail("Spent capacitor absorbed a second discharge");
            var saved = (SkufTiltMachine) MetaMachine.getMachine(h.getLevel(), h.absolutePos(pos));
            if (!saved.fuseSlot().extractItem(0, 1, false).is(SkufItems.BURNT_CAPACITOR.get()) ||
                    !saved.fuseSlot().insertItem(0, SkufItems.CAPACITOR.asStack(), false).isEmpty())
                h.fail("Spent capacitor cannot be replaced");
            h.succeed();
        });
    }

    @GameTest(template = "empty_5x5", timeoutTicks = 80)
    public static void capacitorProtectsDirectBuffer(GameTestHelper h) {
        var pos = new BlockPos(2, 1, 2);
        h.setBlock(pos, SkufSingleblockMachines.POT_DISTILLERY[GTValues.LV].getBlock());
        var machine = (SkufTiltMachine) MetaMachine.getMachine(h.getLevel(), h.absolutePos(pos));
        h.setBlock(pos.east(), GTMachines.BATTERY_BUFFER_4[GTValues.LV].getBlock());
        var logic = (SkufTiltRecipeLogic) machine.getRecipeLogic();
        machine.fuseSlot().insertItem(0, SkufItems.CAPACITOR.asStack(), false);
        logic.setHiddenTiltForTest(65);
        h.runAtTickTime(15, () -> {
            if (!machine.fuseSlot().getStackInSlot(0).is(SkufItems.CAPACITOR.get()))
                h.fail("No cable to protect at the first threshold");
            logic.setHiddenTiltForTest(95);
        });
        h.runAtTickTime(35, () -> {
            if (logic.getHiddenTilt() != 0 ||
                    !machine.fuseSlot().getStackInSlot(0).is(SkufItems.BURNT_CAPACITOR.get()) ||
                    !(MetaMachine.getMachine(h.getLevel(), h.absolutePos(pos.east())) instanceof BatteryBufferMachine))
                h.fail("Unprotected direct buffer at second threshold");
            h.succeed();
        });
    }

    @GameTest(template = "empty_5x5", timeoutTicks = 100)
    public static void capacitorSlots(GameTestHelper h) {
        var pos = new BlockPos(2, 1, 2);
        var player = FakePlayerFactory.getMinecraft(h.getLevel());
        for (var family : java.util.List.of(SkufSingleblockMachines.CNC_MACHINE,
                SkufSingleblockMachines.VIBE_STABILIZER,
                SkufSingleblockMachines.NORMIS_FILTRATION_MACHINE, SkufSingleblockMachines.POT_DISTILLERY)) {
            for (int tier = GTValues.LV; tier <= GTValues.UHV; tier++) {
                h.setBlock(pos, family[tier].getBlock());
                var machine = (SkufTiltMachine) MetaMachine.getMachine(h.getLevel(), h.absolutePos(pos));
                machine.fuseSlot().setStackInSlot(0, SkufItems.CAPACITOR.asStack());
                var ui = machine.createUI(player);
                ui.initWidgets();
                var slots = ui.getFlatWidgetCollection().stream().filter(SlotWidget.class::isInstance)
                        .map(SlotWidget.class::cast).toList();
                var fuse = slots.stream().filter(w -> w.getHandler().getItem().is(SkufItems.CAPACITOR.get()))
                        .findFirst().orElseThrow();
                if (fuse.getHandler().getMaxStackSize() != 1 || !fuse.getHandler().mayPickup(player) ||
                        fuse.getHandler().mayPlace(SkufItems.BURNT_CAPACITOR.asStack()))
                    h.fail("Invalid fuse slot");
                for (var other : ui.getFlatWidgetCollection()) {
                    if (!(other instanceof SlotWidget || other instanceof TankWidget)) continue;
                    if (other != fuse && Math.abs(other.getPosition().x - fuse.getPosition().x) < 18 &&
                            Math.abs(other.getPosition().y - fuse.getPosition().y) < 18)
                        h.fail("Overlapping fuse in " + machine.getDefinition().getId());
                }
                machine.fuseSlot().extractItem(0, 1, false);
            }
        }
        h.succeed();
    }

    @GameTest(template = "empty_5x5", timeoutTicks = 80, batch = "tilt_config_discharge")
    public static void dischargeConfigTogglesSuppressBurnAndExplode(GameTestHelper h) {
        var prevCable = com.arturgpt.skufaddon.common.config.SkufBalanceConfig.HIDDEN_TILT_ENABLE_CABLE_BURN.get();
        var prevGear = com.arturgpt.skufaddon.common.config.SkufBalanceConfig.HIDDEN_TILT_ENABLE_GEAR_EXPLODE.get();
        com.arturgpt.skufaddon.common.config.SkufBalanceConfig.HIDDEN_TILT_ENABLE_CABLE_BURN.set(false);
        com.arturgpt.skufaddon.common.config.SkufBalanceConfig.HIDDEN_TILT_ENABLE_GEAR_EXPLODE.set(false);

        for (int x = 0; x < 5; x++) {
            for (int z = 0; z < 5; z++) {
                h.setBlock(new BlockPos(x, 0, z), Blocks.STONE);
            }
        }
        BlockPos machineRel = new BlockPos(1, 1, 2);
        BlockPos cableRel = new BlockPos(2, 1, 2);
        BlockPos bufferRel = new BlockPos(3, 1, 2);
        h.setBlock(machineRel, SkufSingleblockMachines.CNC_MACHINE[GTValues.LV].getBlock());
        var machine = (SkufTiltMachine) MetaMachine.getMachine(h.getLevel(), h.absolutePos(machineRel));
        var logic = (SkufTiltRecipeLogic) machine.getRecipeLogic();
        logic.setHiddenTiltForTest(95);
        h.setBlock(cableRel, GTMaterialBlocks.CABLE_BLOCKS.get(TagPrefix.cableGtSingle, GTMaterials.Tin).get());
        h.setBlock(bufferRel, GTMachines.BATTERY_BUFFER_4[GTValues.LV].getBlock());
        if (h.getBlockEntity(cableRel) instanceof CableBlockEntity cable) {
            cable.setConnection(Direction.WEST, true, false);
            cable.setConnection(Direction.EAST, true, false);
        }

        h.runAtTickTime(30, () -> {
            try {
                boolean cableStillThere = h.getBlockEntity(cableRel) instanceof CableBlockEntity;
                MetaMachine bufferStillThere = MetaMachine.getMachine(h.getLevel(), h.absolutePos(bufferRel));
                if (!cableStillThere) {
                    h.fail("Cable melted despite enableCableBurn=false");
                    return;
                }
                if (!(bufferStillThere instanceof BatteryBufferMachine)) {
                    h.fail("Battery buffer exploded despite enableGearExplode=false");
                    return;
                }
                h.succeed();
            } finally {
                com.arturgpt.skufaddon.common.config.SkufBalanceConfig.HIDDEN_TILT_ENABLE_CABLE_BURN.set(prevCable);
                com.arturgpt.skufaddon.common.config.SkufBalanceConfig.HIDDEN_TILT_ENABLE_GEAR_EXPLODE.set(prevGear);
            }
        });
    }

    @GameTest(template = "empty_5x5", timeoutTicks = 60, batch = "tilt_config_gear_only")
    public static void gearOnlyDischargeIgnoresBareCableUntilBufferConnects(GameTestHelper h) {
        var pos = new BlockPos(1, 1, 2);
        var cable = pos.east();
        h.setBlock(pos, SkufSingleblockMachines.CNC_MACHINE[GTValues.LV].getBlock());
        var machine = (SkufTiltMachine) MetaMachine.getMachine(h.getLevel(), h.absolutePos(pos));
        var logic = (SkufTiltRecipeLogic) machine.getRecipeLogic();
        h.setBlock(cable, GTMaterialBlocks.CABLE_BLOCKS.get(TagPrefix.cableGtSingle, GTMaterials.Tin).get());
        machine.fuseSlot().insertItem(0, SkufItems.CAPACITOR.asStack(), false);
        boolean burn = SkufBalanceConfig.HIDDEN_TILT_ENABLE_CABLE_BURN.get();
        boolean explode = SkufBalanceConfig.HIDDEN_TILT_ENABLE_GEAR_EXPLODE.get();
        SkufBalanceConfig.HIDDEN_TILT_ENABLE_CABLE_BURN.set(false);
        SkufBalanceConfig.HIDDEN_TILT_ENABLE_GEAR_EXPLODE.set(true);
        logic.setHiddenTiltForTest(95);
        h.runAtTickTime(15, () -> {
            if (!machine.fuseSlot().getStackInSlot(0).is(SkufItems.CAPACITOR.get())) {
                SkufBalanceConfig.HIDDEN_TILT_ENABLE_CABLE_BURN.set(burn);
                SkufBalanceConfig.HIDDEN_TILT_ENABLE_GEAR_EXPLODE.set(explode);
                h.fail("Gear threshold consumed a capacitor for a disabled cable burn");
            }
            h.setBlock(cable.east(), GTMachines.BATTERY_BUFFER_4[GTValues.LV].getBlock());
        });
        h.runAtTickTime(30, () -> {
            try {
                var buffer = MetaMachine.getMachine(h.getLevel(), h.absolutePos(cable.east()));
                if (!machine.fuseSlot().getStackInSlot(0).is(SkufItems.BURNT_CAPACITOR.get()) ||
                        logic.getHiddenTilt() != 0 || !(buffer instanceof BatteryBufferMachine)) {
                    h.fail("A real gear discharge should still trip the capacitor");
                }
                h.succeed();
            } finally {
                SkufBalanceConfig.HIDDEN_TILT_ENABLE_CABLE_BURN.set(burn);
                SkufBalanceConfig.HIDDEN_TILT_ENABLE_GEAR_EXPLODE.set(explode);
            }
        });
    }

    @GameTest(template = "empty_5x5", timeoutTicks = 40, batch = "tilt_config_sauna")
    public static void saunaCoolingUsesSaunaDrainIntervalConfig(GameTestHelper h) {
        var prevGrow = com.arturgpt.skufaddon.common.config.SkufBalanceConfig.TILT_GROW_INTERVAL_TICKS.get();
        var prevDrain = com.arturgpt.skufaddon.common.config.SkufBalanceConfig.SAUNA_DRAIN_INTERVAL_TICKS.get();
        com.arturgpt.skufaddon.common.config.SkufBalanceConfig.TILT_GROW_INTERVAL_TICKS.set(200);
        com.arturgpt.skufaddon.common.config.SkufBalanceConfig.SAUNA_DRAIN_INTERVAL_TICKS.set(5);

        BlockPos pos = new BlockPos(2, 1, 2);
        h.setBlock(pos, SkufSingleblockMachines.CNC_MACHINE[GTValues.LV].getBlock());
        var machine = (SkufTiltMachine) MetaMachine.getMachine(h.getLevel(), h.absolutePos(pos));
        machine.setSauna(() -> true);
        var logic = (SkufTiltRecipeLogic) machine.getRecipeLogic();
        logic.setTiltLevelForTest(10);

        h.runAtTickTime(12, () -> {
            try {
                if (logic.getTiltLevel() >= 10) {
                    h.fail("Expected active sauna to cool tilt using tiltDrainIntervalTicks=5, tiltLevel=" +
                            logic.getTiltLevel());
                    return;
                }
                h.succeed();
            } finally {
                com.arturgpt.skufaddon.common.config.SkufBalanceConfig.TILT_GROW_INTERVAL_TICKS.set(prevGrow);
                com.arturgpt.skufaddon.common.config.SkufBalanceConfig.SAUNA_DRAIN_INTERVAL_TICKS.set(prevDrain);
            }
        });
    }

    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void hiddenTiltTooltipUsesLocalizedJamKey(GameTestHelper h) {
        BlockPos pos = new BlockPos(2, 1, 2);
        h.setBlock(pos, SkufSingleblockMachines.CNC_MACHINE[GTValues.LV].getBlock());
        var machine = (SkufTiltMachine) MetaMachine.getMachine(h.getLevel(), h.absolutePos(pos));
        var logic = (SkufTiltRecipeLogic) machine.getRecipeLogic();
        for (Component line : logic.getTiltStatusTooltip()) {
            if (line.getContents() instanceof TranslatableContents tc &&
                    "skufaddon.tilt.hidden_debug".equals(tc.getKey())) {
                if (tc.getArgs().length < 2 || !(tc.getArgs()[1] instanceof Component jamComp) ||
                        !(jamComp.getContents() instanceof TranslatableContents jamTc) ||
                        !jamTc.getKey().startsWith("skufaddon.tilt.jam.")) {
                    h.fail("Expected localized skufaddon.tilt.jam.* arg, got: " +
                            (tc.getArgs().length >= 2 ? tc.getArgs()[1] : "<missing>"));
                    return;
                }
                h.succeed();
                return;
            }
        }
        h.fail("skufaddon.tilt.hidden_debug line not found in tilt status tooltip");
    }
}
