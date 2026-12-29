package com.arturgpt.skufaddon.common.machine.multiblock.vp;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.common.data.SkufItems;
import com.arturgpt.skufaddon.common.data.SkufMultiblockMachines;
import com.arturgpt.skufaddon.common.data.SkufRecipeTypes;
import com.arturgpt.skufaddon.common.data.SkufSingleblockMachines;
import com.arturgpt.skufaddon.common.machine.singleblock.tilt.SkufTiltMachine;
import com.arturgpt.skufaddon.common.machine.singleblock.tilt.SkufTiltRecipeLogic;
import com.arturgpt.skufaddon.common.machine.singleblock.tilt.SkufTiltUtils;

import com.gregtechceu.gtceu.api.GTValues;
import com.gregtechceu.gtceu.api.block.property.GTBlockStateProperties;
import com.gregtechceu.gtceu.api.machine.MetaMachine;
import com.gregtechceu.gtceu.common.data.GTBlocks;
import com.gregtechceu.gtceu.common.data.GTMachines;

import com.lowdragmc.lowdraglib.gui.widget.SwitchWidget;
import com.lowdragmc.lowdraglib.utils.BlockInfo;

import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.nbt.CompoundTag;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.item.context.UseOnContext;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.phys.BlockHitResult;
import net.minecraftforge.common.util.FakePlayerFactory;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;

@PrefixGameTestTemplate(false)
@GameTestHolder(SkufAddon.MOD_ID)
public final class VpGameTest {

    @GameTest(template = "empty_5x5")
    public static void linksAndBalance(GameTestHelper h) {
        var net = new VpNetwork();
        var vp = BlockPos.ZERO;
        var a = net.at(vp.east(64));
        var b = net.at(vp.north());
        var c = net.at(vp.south());
        if (!net.connect(a, vp, 2) || !net.connect(b, vp, 2) || net.connect(c, vp, 2) || net.connect(a, vp.west(), 4) ||
                !vp.equals(a.controller))
            h.fail("range or capacity");
        if (!net.bind(a, vp.above(), "machine") || net.bind(b, vp.above(), "duplicate")) h.fail("stacking");
        net.toggle(a);
        net = VpNetwork.load(net.save(new CompoundTag()));
        if (net.members(vp).size() != 2 || net.at(a.relay).enabled || !vp.above().equals(net.at(a.relay).target))
            h.fail("NBT");
        net.removeRelay(a.relay);
        if (!net.connect(net.at(c.relay), vp, 2) || !net.bind(net.at(b.relay), vp.above(), "new"))
            h.fail("released slot");
        if (VpController.limit(GTValues.EV) != 0 || VpController.cost(GTValues.EV, 2) != 0) h.fail("early tier");
        int[] limits = { 4, 8, 12, 20, 32 };
        for (int i = 0; i < limits.length; i++)
            if (VpController.limit(GTValues.IV + i) != limits[i]) h.fail("hatch tier");
        double[] expected = { 2, 3.5, 4, 4, 4 };
        for (int i = 0; i < 5; i++) {
            double tilt = SkufTiltUtils.getTiltMultiplier(25 * i);
            if (SkufTiltUtils.powerMultiplier(tilt, true) != expected[i] ||
                    SkufTiltUtils.powerMultiplier(tilt, false) != tilt)
                h.fail("power");
        }
        long one = SkufTiltUtils.hiddenIncrease(1, true, false);
        long pause = SkufTiltUtils.hiddenIncrease(4, false, one % 2 == 1);
        long two = SkufTiltUtils.hiddenIncrease(1, true, pause % 2 == 1);
        if (one / 2 + pause / 2 + two / 2 != 7 || two % 2 != 0) h.fail("lost half");
        h.succeed();
    }

    private static void placePreview(GameTestHelper h, BlockInfo[][][] cells) {
        for (int x = 0; x < cells.length; x++)
            for (int y = 0; y < cells[x].length; y++) for (int z = 0; z < cells[x][y].length; z++) {
                var state = cells[x][y][z].getBlockState();
                if (!state.isAir()) h.setBlock(new BlockPos(x, y + 1, z), state);
            }
    }

    private static void checkTier(GameTestHelper h, VpController vp, int input, int effective) {
        if (!vp.checkPatternWithLock()) h.fail("formation failed at tier " + input);
        vp.onStructureFormed();
        if (vp.getTier() != input || vp.networkTier() != effective ||
                vp.capacity() != VpController.limit(effective)) {
            h.fail("expected input/network " + input + "/" + effective + ", got " + vp.getTier() + "/" +
                    vp.networkTier());
        }
        vp.onStructureInvalid();
    }

    @GameTest(template = "vp_empty", timeoutTicks = 150)
    public static void tiersAndIdleDraw(GameTestHelper h) {
        var shapes = SkufMultiblockMachines.VP.getMatchingShapes();
        if (shapes.size() != 5) h.fail("expected IV to UHV");
        var first = shapes.get(0).getBlocks();
        var controller = h.absolutePos(new BlockPos(6, 2, 6));
        var level = h.getLevel();
        int[] full = { 512, 1536, 4096, 12288, 36864 };
        int[] bases = { 256, 512, 1024, 2048, 4096 };
        for (int i = 4; i >= 0; --i) {
            int tier = GTValues.IV + i;
            placePreview(h, shapes.get(i).getBlocks());
            checkTier(h, (VpController) MetaMachine.getMachine(level, controller), tier, tier);
            for (int n = 0; n <= VpController.limit(tier); n++) {
                if (VpController.cost(tier, n) != bases[i] + n * (bases[i] / 4))
                    h.fail("incorrect draw at tier " + tier + " with " + n + " relays");
            }
            if (VpController.cost(tier, 32) != full[i]) h.fail("incorrect cost for " + tier);
        }
        var vp = (VpController) MetaMachine.getMachine(level, controller);
        var side = new BlockPos(12, 2, 3);
        var front = new BlockPos(4, 2, 6);
        var ev = GTMachines.ENERGY_INPUT_HATCH[GTValues.EV].getBlock();
        h.setBlock(front, GTMachines.ENERGY_INPUT_HATCH[GTValues.HV].getBlock());
        if (vp.checkPatternWithLock()) h.fail("HV accepted");
        h.setBlock(front, ev);
        if (vp.checkPatternWithLock()) h.fail("single EV accepted");
        h.setBlock(side, ev);
        checkTier(h, vp, GTValues.IV, GTValues.IV);
        h.setBlock(front, first[4][1][6].getBlockState());
        checkTier(h, vp, GTValues.IV, GTValues.IV);
        h.setBlock(side, first[4][1][6].getBlockState());
        checkTier(h, vp, GTValues.LuV, GTValues.IV);
        var luv = shapes.get(1).getBlocks();
        h.setBlock(new BlockPos(4, 4, 2), luv[4][3][2].getBlockState());
        if (vp.checkPatternWithLock()) h.fail("mixed coils accepted");
        placePreview(h, luv);
        h.setBlock(front, first[4][1][6].getBlockState());
        checkTier(h, vp, GTValues.IV, GTValues.IV);
        h.setBlock(side, first[4][1][6].getBlockState());
        checkTier(h, vp, GTValues.LuV, GTValues.LuV);
        for (int x = 4; x <= 8; x++) for (int z = 2; z <= 4; z++)
            if (x == 4 || x == 8 || z != 3) h.setBlock(new BlockPos(x, 4, z), GTBlocks.COIL_NICHROME.get());
        if (vp.checkPatternWithLock()) h.fail("all nichrome accepted");
        placePreview(h, first);
        h.setBlock(side, GTBlocks.CASING_STEEL_SOLID.get());
        if (vp.checkPatternWithLock()) h.fail("legacy steel accepted");
        h.setBlock(side, first[12][1][3].getBlockState());
        h.setBlock(new BlockPos(8, 2, 6), GTBlocks.CASING_STEEL_GEARBOX.get());
        if (vp.checkPatternWithLock()) h.fail("legacy gearbox accepted");
        h.setBlock(new BlockPos(8, 2, 6), first[8][1][6].getBlockState());
        if (!vp.checkPatternWithLock()) h.fail("failed to restore IV");
        vp.onStructureFormed();
        vp.getEnergyContainer().addEnergy(4096);
        vp.getRecipeLogic().serverTick();
        var lamp = controller.north(3).east().above(17);
        if (vp.usage() != 256 || vp.getEnergyContainer().getEnergyStored() != 3840 || !vp.stateKey().equals("active") ||
                !level.getBlockState(lamp).getValue(GTBlockStateProperties.ACTIVE))
            h.fail("idle tower is dark or free");
        var relay = new BlockPos(3, 2, 9);
        h.setBlock(relay, SkufMultiblockMachines.VP_RELAY.getBlock());
        var net = VpNetwork.get(level);
        var link = net.at(h.absolutePos(relay));
        net.connect(link, controller, vp.capacity());
        net.toggle(link);
        h.runAfterDelay(3, () -> {
            if (vp.usage() != 256 || vp.requiredDraw(level) != 256 || !vp.stateKey().equals("active"))
                h.fail("disabled relay charged");
            net.toggle(link);
        });
        h.runAfterDelay(6, () -> {
            if (vp.usage() != 320 || vp.requiredDraw(level) != 320) h.fail("enabled relay without station not billed");
            h.setBlock(relay.above(), Blocks.REDSTONE_BLOCK);
        });
        h.runAfterDelay(9, () -> {
            if (vp.usage() != 256 || vp.requiredDraw(level) != 256) h.fail("redstone-blocked relay charged");
            h.setBlock(relay.above(), Blocks.AIR);
            net.disconnect(link);
        });
        h.runAfterDelay(12, () -> {
            if (vp.usage() != 256 || vp.requiredDraw(level) != 256) h.fail("disconnected relay charged");
            vp.setWorkingEnabled(false);
            if (vp.usage() != 0 || !vp.stateKey().equals("off") ||
                    level.getBlockState(lamp).getValue(GTBlockStateProperties.ACTIVE))
                h.fail("off state");
            vp.onStructureInvalid();
            h.setBlock(relay, Blocks.AIR);
            h.succeed();
        });
    }

    @GameTest(template = "vp_empty")
    public static void legacyChannelsSurviveRebuild(GameTestHelper h) {
        var level = h.getLevel();
        var controller = h.absolutePos(new BlockPos(6, 2, 6));
        var shapes = SkufMultiblockMachines.VP.getMatchingShapes();
        placePreview(h, shapes.get(0).getBlocks());
        var vp = (VpController) MetaMachine.getMachine(level, controller);
        var net = VpNetwork.get(level);
        var start = new BlockPos(3, 2, 9);
        // Existing IV saves could have eight links before the four-channel limit.
        for (int i = 0; i < 8; i++) {
            var pos = start.east(i);
            h.setBlock(pos, SkufMultiblockMachines.VP_RELAY.getBlock());
            var link = net.at(h.absolutePos(pos));
            if (!net.connect(link, controller, 8) || !net.bind(link, link.relay.above(), "legacy"))
                h.fail("legacy binding");
        }
        var last = net.members(controller).get(7);
        net.toggle(net.members(controller).get(0));
        if (!vp.checkPatternWithLock()) h.fail("IV rebuild");
        vp.onStructureFormed();
        if (vp.requiredDraw(level) != 448 || !VpNetwork.status(level, last).equals("reserve"))
            h.fail("reserved relay charged");
        vp.setWorkingEnabled(false);
        vp.onStructureInvalid();
        var saved = VpNetwork.load(net.save(new CompoundTag())).members(controller);
        if (saved.size() != 8 || saved.get(0).enabled || !last.target.equals(saved.get(7).target) ||
                !last.relay.equals(saved.get(7).relay))
            h.fail("rebuild lost saved connections");
        placePreview(h, shapes.get(1).getBlocks());
        if (!vp.checkPatternWithLock()) h.fail("LuV rebuild");
        vp.onStructureFormed();
        if (vp.isWorkingEnabled()) h.fail("rebuild reset the tower switch");
        vp.setWorkingEnabled(true);
        if (vp.requiredDraw(level) != 1408 || VpNetwork.status(level, last).equals("reserve"))
            h.fail("reserved channels did not resume");
        vp.onStructureInvalid();
        for (int i = 0; i < 8; i++) h.setBlock(start.east(i), Blocks.AIR);
        h.succeed();
    }

    @GameTest(template = "vp_empty", timeoutTicks = 150)
    public static void luvRelayDraw(GameTestHelper h) {
        var level = h.getLevel();
        var controller = h.absolutePos(new BlockPos(6, 2, 6));
        placePreview(h, VpHand.preview(SkufMultiblockMachines.VP).get(1).getBlocks());
        var vp = (VpController) MetaMachine.getMachine(level, controller);
        if (!vp.checkPatternWithLock()) h.fail("LuV hand did not form");
        vp.onStructureFormed();
        vp.getEnergyContainer().addEnergy(4096);
        var net = VpNetwork.get(level);
        var left = new BlockPos(3, 2, 9);
        var right = new BlockPos(5, 2, 9);
        for (var pos : new BlockPos[] { left, right }) {
            h.setBlock(pos, SkufMultiblockMachines.VP_RELAY.getBlock());
            var link = net.at(h.absolutePos(pos));
            if (!net.connect(link, controller, vp.capacity())) h.fail("LuV relay connection");
            net.toggle(link);
        }
        checkLuvDraw(h, vp, 512, 3584);
        net.toggle(net.at(h.absolutePos(left)));
        h.runAfterDelay(1, () -> {
            checkLuvDraw(h, vp, 640, 2944);
            net.toggle(net.at(h.absolutePos(right)));
        });
        h.runAfterDelay(2, () -> {
            checkLuvDraw(h, vp, 768, 2176);
            if (vp.commissioned(level)) h.fail("empty relays credited");
            for (var relay : new BlockPos[] { left, right }) {
                h.setBlock(relay.south(), SkufSingleblockMachines.CNC_MACHINE[GTValues.LV].getBlock());
                if (!net.bind(net.at(h.absolutePos(relay)), h.absolutePos(relay.south()), "CNC"))
                    h.fail("station binding");
                if (vp.commissioned(level) != relay.equals(right)) h.fail("two live channels required");
            }
            h.setBlock(left.above(), Blocks.REDSTONE_BLOCK);
            if (vp.commissioned(level)) h.fail("blocked relay credited");
            h.setBlock(left.above(), Blocks.AIR);
            vp.setWorkingEnabled(false);
            if (vp.commissioned(level)) h.fail("disabled controller credited");
            vp.onStructureInvalid();
            h.setBlock(left, Blocks.AIR);
            h.setBlock(right, Blocks.AIR);
            h.succeed();
        });
    }

    private static void checkLuvDraw(GameTestHelper h, VpController vp, int expected, int remaining) {
        vp.getRecipeLogic().serverTick();
        if (vp.usage() != expected || vp.requiredDraw(h.getLevel()) != expected ||
                vp.getEnergyContainer().getEnergyStored() != remaining) {
            h.fail("expected LuV draw " + expected + ", got " + vp.usage() +
                    " with " + vp.getEnergyContainer().getEnergyStored() + " EU left");
        }
    }

    @GameTest(template = "vp_empty", timeoutTicks = 150)
    public static void powerAndProgress(GameTestHelper h) {
        var level = h.getLevel();
        var cells = VpHand.preview(SkufMultiblockMachines.VP).get(0).getBlocks();
        placePreview(h, cells);
        var controller = h.absolutePos(new BlockPos(6, 2, 6));
        var vp = (VpController) MetaMachine.getMachine(level, controller);
        if (!vp.checkPatternWithLock()) {
            var state = vp.getMultiblockState();
            vp.getPattern().checkPatternAt(state, controller, vp.getFrontFacing(), vp.getUpwardsFacing(), false, false);
            h.fail("GT rejected JEI shape, facing " + vp.getFrontFacing() + "/" + vp.getUpwardsFacing() +
                    " at " + state.getPos().subtract(controller) + " got " + state.getBlockState() + " expected " +
                    state.error.getErrorInfo().getString());
        }
        var steel = cells[0][0][0].getBlockState();
        var hatch = cells[4][1][6].getBlockState();
        var gearbox = cells[8][1][6].getBlockState();
        h.setBlock(new BlockPos(4, 2, 6), steel);
        if (vp.checkPatternWithLock()) h.fail("missing energy hatch accepted");
        h.setBlock(new BlockPos(0, 1, 0), hatch);
        h.setBlock(new BlockPos(8, 2, 6), steel);
        if (vp.checkPatternWithLock()) h.fail("missing gearbox accepted");
        h.setBlock(new BlockPos(10, 3, 5), gearbox);
        if (!vp.checkPatternWithLock()) h.fail("moved hatch and gearbox rejected");
        h.setBlock(new BlockPos(12, 2, 3), hatch);
        if (!vp.checkPatternWithLock()) h.fail("second hatch rejected");
        h.setBlock(new BlockPos(4, 2, 6), hatch);
        if (vp.checkPatternWithLock()) h.fail("third hatch accepted");
        h.setBlock(new BlockPos(4, 2, 6), steel);
        h.setBlock(new BlockPos(12, 2, 3), steel);
        if (!vp.checkPatternWithLock()) h.fail("side casing rejected");
        vp.onStructureFormed();
        if (vp.capacity() != 4) h.fail("missing IV input, tier " + vp.getTier());
        vp.getEnergyContainer().addEnergy(4096);
        var r = new BlockPos(3, 2, 9);
        var t = new BlockPos(4, 2, 9);
        h.setBlock(r, SkufMultiblockMachines.VP_RELAY.getBlock());
        h.setBlock(t, SkufSingleblockMachines.CNC_MACHINE[GTValues.LV].getBlock());
        var machine = (SkufTiltMachine) MetaMachine.getMachine(level, h.absolutePos(t));
        var net = VpNetwork.get(level);
        var link = net.at(h.absolutePos(r));
        var player = FakePlayerFactory.getMinecraft(level);
        var tool = SkufItems.VP_SYNCHRONIZER.asStack();
        player.setItemInHand(InteractionHand.MAIN_HAND, tool);
        for (var pos : new BlockPos[] { controller, link.relay, machine.getPos(), link.relay }) {
            player.setShiftKeyDown(!pos.equals(link.relay));
            tool.onItemUseFirst(new UseOnContext(player, InteractionHand.MAIN_HAND,
                    new BlockHitResult(pos.getCenter(), Direction.UP, pos, false)));
        }
        if (!controller.equals(link.controller) || !machine.getPos().equals(link.target)) h.fail("synchronizer");
        var ui = vp.createUI(player);
        ui.initWidgets();
        var toggle = ui.getFlatWidgetCollection().stream().filter(SwitchWidget.class::isInstance)
                .map(SwitchWidget.class::cast).findFirst().orElseThrow();
        if (!toggle.isPressed()) h.fail("controller switch did not open enabled");
        ((VpRelay) MetaMachine.getMachine(level, link.relay)).createUI(player).initWidgets();
        machine.energyContainer.setEnergyStored(1000);
        var logic = machine.getRecipeLogic();
        var recipe = SkufRecipeTypes.CNC_RECIPES.recipeBuilder("vp_test").EUt(30).duration(100).buildRawRecipe();
        logic.setupRecipe(recipe);
        logic.handleRecipeWorking();
        var higher = SkufRecipeTypes.CNC_RECIPES.recipeBuilder("vp_higher").EUt(120).duration(100).buildRawRecipe();
        if (machine.fullModifyRecipe(higher) != null) h.fail("LV machine accepted MV recipe");
        if (!level.getBlockState(controller.north(3).east().above(17)).getValue(GTBlockStateProperties.ACTIVE))
            h.fail("dark antenna");
        if (logic.getProgress() != 3 || machine.energyContainer.getEnergyStored() != 940 || vp.usage() != 320 ||
                recipe.getInputEUt().getTotalEU() != 30)
            h.fail("boost, charge or original recipe");
        if (!VpNetwork.boosted(machine) || vp.getEnergyContainer().getEnergyStored() != 3776) h.fail("double charge");
        h.setBlock(r.above(), Blocks.REDSTONE_BLOCK);
        logic.handleRecipeWorking();
        if (logic.getProgress() != 4 || machine.energyContainer.getEnergyStored() != 910) h.fail("relay redstone");
        h.setBlock(r.above(), Blocks.AIR);
        h.setBlock(new BlockPos(6, 2, 7), Blocks.REDSTONE_BLOCK);
        if (VpNetwork.boosted(machine)) h.fail("central redstone");
        h.setBlock(new BlockPos(6, 2, 7), Blocks.AIR);
        vp.setWorkingEnabled(false);
        toggle.detectAndSendChanges();
        if (toggle.isPressed()) h.fail("switch still on after disable");
        logic.handleRecipeWorking();
        if (logic.getProgress() != 5 || machine.energyContainer.getEnergyStored() != 880) h.fail("mid-recipe disable");
        vp.setWorkingEnabled(true);
        toggle.detectAndSendChanges();
        if (!toggle.isPressed()) h.fail("switch still off after enable");
        vp.getEnergyContainer().removeEnergy(4096);
        h.runAfterDelay(3, () -> {
            if (VpNetwork.boosted(machine) || vp.usage() != 0 || !vp.stateKey().equals("off") ||
                    level.getBlockState(controller.north(3).east().above(17)).getValue(GTBlockStateProperties.ACTIVE))
                h.fail("unpowered tower still running");
            vp.getEnergyContainer().addEnergy(4096);
        });
        h.runAfterDelay(6, () -> {
            if (!VpNetwork.boosted(machine)) h.fail("no recovery");
            verifyTilt(h, machine, net, link);
            vp.onStructureInvalid();
            if (VpNetwork.boosted(machine)) h.fail("broken structure");
            h.setBlock(r, Blocks.AIR);
            if (!net.members(controller).isEmpty()) h.fail("leaked slot");
            h.succeed();
        });
    }

    // Prime the counters without waiting several minutes or exposing any game commands.
    private static void verifyTilt(GameTestHelper h, SkufTiltMachine machine, VpNetwork net, VpNetwork.Link link) {
        var logic = (SkufTiltRecipeLogic) machine.getRecipeLogic();
        try {
            var tilt = SkufTiltRecipeLogic.class.getDeclaredField("tiltLevel");
            var add = SkufTiltRecipeLogic.class.getDeclaredMethod("addHiddenTilt", int.class);
            tilt.setAccessible(true);
            add.setAccessible(true);
            // A nearby field can already have charged this machine during runAfterDelay.
            var reserve = SkufTiltRecipeLogic.class.getDeclaredField("reserveHundredths");
            reserve.setAccessible(true);
            int initialReserve = reserve.getInt(logic);
            logic.setVtykanie(true);
            if (!logic.vtykanie() || !VpNetwork.boosted(machine)) h.fail("silence disabled boost");
            tilt.setInt(logic, 25);
            machine.energyContainer.setEnergyStored(1800);
            int before = logic.getProgress();
            logic.handleRecipeWorking();
            if (machine.energyContainer.getEnergyStored() != 1695 || machine.energyContainer.getInputAmperage() != 4 ||
                    machine.energyContainer.getInputVoltage() != 32 || logic.getProgress() != before + 3)
                h.fail("3.5x EU/t on LV");
            tilt.setInt(logic, 100);
            machine.setSauna(() -> true);
            logic.handleRecipeWorking();
            if (machine.energyContainer.getEnergyStored() != 1575 || logic.getProgress() != before + 6)
                h.fail("cap or sauna");
            if (reserve.getInt(logic) - initialReserve != 100) h.fail("VP multiplied reserve");
            add.invoke(logic, 10);
            if (logic.getHiddenTilt() != 7) h.fail("VP + field");
            add.invoke(logic, 1);
            logic.setVtykanie(false);
            logic.setVtykanie(true);
            add.invoke(logic, 1);
            if (logic.getHiddenTilt() != 9) h.fail("lost quarter");
            logic.setVtykanie(false);
            logic.setHiddenTiltForTest(0);
            add.invoke(logic, 1);
            if (logic.getHiddenTilt() != 1) h.fail("first half");
            var save = h.getLevel().getBlockEntity(machine.getPos()).saveWithFullMetadata();
            if (!save.toString().contains("hiddenHalf:1b")) h.fail("missing saved half point " + save);
            net.toggle(link);
            add.invoke(logic, 4);
            net.toggle(link);
            add.invoke(logic, 1);
            if (logic.getHiddenTilt() != 7) h.fail("half lost during toggle");
            for (int burst : new int[] { 4, 8, 10 }) add.invoke(logic, burst);
            if (logic.getHiddenTilt() != 40) h.fail("boosted bursts");
            machine.energyContainer.setEnergyStored(0);
            logic.setProgress(0);
            logic.handleRecipeWorking();
            if (logic.getProgress() != 0 || !logic.isWaiting()) h.fail("unpaid progress");
        } catch (ReflectiveOperationException e) {
            throw new AssertionError(e);
        }
    }
}
