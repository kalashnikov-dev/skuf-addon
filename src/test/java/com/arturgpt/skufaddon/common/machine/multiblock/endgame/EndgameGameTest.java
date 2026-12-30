package com.arturgpt.skufaddon.common.machine.multiblock.endgame;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.common.data.*;
import com.arturgpt.skufaddon.common.machine.singleblock.tilt.*;

import com.gregtechceu.gtceu.api.machine.*;
import com.gregtechceu.gtceu.api.machine.multiblock.WorkableElectricMultiblockMachine;
import com.gregtechceu.gtceu.api.machine.trait.RecipeLogic;
import com.gregtechceu.gtceu.api.recipe.*;
import com.gregtechceu.gtceu.api.recipe.modifier.ModifierFunction;
import com.gregtechceu.gtceu.common.item.IntCircuitBehaviour;
import com.gregtechceu.gtceu.common.machine.multiblock.part.*;

import net.minecraft.core.BlockPos;
import net.minecraft.gametest.framework.*;
import net.minecraft.network.chat.Component;
import net.minecraft.network.chat.contents.TranslatableContents;
import net.minecraft.world.item.*;
import net.minecraft.world.level.block.*;
import net.minecraftforge.gametest.*;

import java.util.ArrayList;
import java.util.List;

import static com.arturgpt.skufaddon.common.data.SkufItems.*;
import static com.arturgpt.skufaddon.common.data.SkufMaterials.*;
import static com.arturgpt.skufaddon.common.data.SkufMultiblockMachines.*;
import static com.gregtechceu.gtceu.api.GTValues.*;

@PrefixGameTestTemplate(false)
@GameTestHolder(SkufAddon.MOD_ID)
public final class EndgameGameTest {

    private static final BlockPos BASE = new BlockPos(7, 2, 7);

    private static MetaMachine at(GameTestHelper h, BlockPos p) {
        return MetaMachine.getMachine(h.getLevel(), h.absolutePos(p));
    }

    private static WorkableElectricMultiblockMachine form(GameTestHelper h, MultiblockMachineDefinition def,
                                                          Rotation rot) {
        return formAt(h, def, rot, BASE);
    }

    private static WorkableElectricMultiblockMachine formAt(GameTestHelper h, MultiblockMachineDefinition def,
                                                            Rotation rot, BlockPos center) {
        var cells = def.getMatchingShapes().get(0).getBlocks();
        BlockPos at = null;
        for (int x = 0; x < cells.length; x++)
            for (int y = 0; y < cells[x].length; y++) for (int z = 0; z < cells[x][y].length; z++) {
                var state = cells[x][y][z].getBlockState();
                var pos = center.offset(new BlockPos(x - cells.length / 2, y, z - cells[x][y].length / 2).rotate(rot));
                if (state.is(def.getBlock())) at = pos;
                if (!state.isAir()) h.setBlock(pos, state.rotate(rot));
            }
        var c = (WorkableElectricMultiblockMachine) at(h, at);
        if (c == null || !c.checkPatternWithLock()) h.fail(
                "Preview " + def.getId() + " " + rot + " " + at + " " + (c == null ? "null" : c.getMultiblockState()));
        c.onStructureFormed();
        for (var part : c.getParts())
            if (part instanceof MaintenanceHatchPartMachine hatch) hatch.fixAllMaintenanceProblems();
        return c;
    }

    private static WorkableElectricMultiblockMachine reload(GameTestHelper h, WorkableElectricMultiblockMachine c) {
        var pos = c.getPos().subtract(h.absolutePos(BlockPos.ZERO));
        var saved = h.getLevel().getBlockEntity(c.getPos()).saveWithFullMetadata();
        var state = h.getBlockState(pos);
        c.onStructureInvalid();
        h.setBlock(pos, Blocks.AIR);
        h.setBlock(pos, state);
        var replacement = (WorkableElectricMultiblockMachine) at(h, pos);
        h.getLevel().getBlockEntity(replacement.getPos()).load(saved);
        if (!replacement.checkPatternWithLock()) h.fail("reload");
        replacement.onStructureFormed();
        return replacement;
    }

    private static void structure(GameTestHelper h, MultiblockMachineDefinition def, BlockPos critical) {
        for (var rot : Rotation.values()) {
            var c = form(h, def, rot);
            var positions = new java.util.ArrayList<BlockPos>();
            positions.add(BASE.offset(critical.rotate(rot)));
            for (var part : c.getParts()) positions.add(part.self().getPos().subtract(h.absolutePos(BlockPos.ZERO)));
            c.onStructureInvalid();
            for (var pos : positions) {
                var state = h.getBlockState(pos);
                // A missing hatch must fail even with a perfectly sealed casing in its place.
                h.setBlock(pos, (def == PGT_GATE ? GateArch.SHAPE :
                        def == SINGULAR_VTYKATEL ? SilenceTower.SHAPE : FactoryCube.SHAPE).shellBlock());
                if (c.checkPatternWithLock()) h.fail("missing " + pos);
                h.setBlock(pos, state);
                if (!c.checkPatternWithLock()) h.fail("repair " + pos);
            }
            c.onStructureFormed();
            c.onStructureInvalid();
            h.setBlock(c.getPos().subtract(h.absolutePos(BlockPos.ZERO)), Blocks.AIR);
        }
        h.succeed();
    }

    @GameTest(template = "gameplay_screen")
    public static void mast(GameTestHelper h) {
        structure(h, SINGULAR_VTYKATEL, new BlockPos(4, 3, 0));
    }

    @GameTest(template = "gameplay_screen")
    public static void cube(GameTestHelper h) {
        structure(h, CORRECT_THINGS_FACTORY, new BlockPos(0, 7, 0));
    }

    @GameTest(template = "gameplay_screen")
    public static void arch(GameTestHelper h) {
        structure(h, PGT_GATE, new BlockPos(0, 10, 0));
    }

    private static SkufTiltRecipeLogic link(GameTestHelper h, LinkedStation station, int i) {
        var pos = BASE.offset(i % 7 - 3, 1, 6 + i / 7);
        h.setBlock(pos, SkufSingleblockMachines.VIBE_STABILIZER[LV + i % 8].getBlock());
        var machine = (SkufTiltMachine) at(h, pos);
        station.toggle(machine.getPos());
        return LinkedStation.tilt(machine);
    }

    @GameTest(template = "gameplay_screen")
    public static void cassette(GameTestHelper h) {
        var c = (SilenceTransmitter) form(h, SINGULAR_VTYKATEL, Rotation.NONE);
        var face = BASE.above().south(4);
        var in = ((ItemBusPartMachine) at(h, face.west(2))).getInventory();
        var out = ((ItemBusPartMachine) at(h, face.east())).getInventory();
        var tank = ((FluidHatchPartMachine) at(h, face.west())).tank;
        c.getRecipeLogic().setStatus(RecipeLogic.Status.WORKING);
        c = (SilenceTransmitter) reload(h, c);
        if (!c.getRecipeLogic().isIdle()) h.fail("phantom recipe from a legacy tower");
        var fields = VtykanieFields.of(h.getLevel());
        var power = c.getEnergyContainer();
        power.addEnergy(32768);
        fields.tick(h.getLevel());
        if (!c.fieldActive() || power.getEnergyStored() != 0) h.fail("empty field");
        in.setStackInSlot(0, PRIME_RING.asStack());
        in.setStackInSlot(1, SILENCE_EMITTER.asStack(2));
        in.setStackInSlot(2, VIBE_SINGULARITY.asStack());
        tank.setFluidInTank(0, liquidPrime.getFluid(500));
        power.addEnergy(65536);
        var logic = c.getRecipeLogic();
        logic.serverTick();
        if (logic.getDuration() != 240) h.fail("cassette recipe " + logic.getDuration());
        long initial = power.getEnergyStored();
        for (int i = 0; i < 240; i++) {
            power.addEnergy(98304);
            fields.tick(h.getLevel());
            logic.serverTick();
        }
        if (initial != power.getEnergyStored() || !out.getStackInSlot(0).is(ZONING_CASSETTE.get()) ||
                out.getStackInSlot(0).getCount() != 2)
            h.fail("industrial cassette " + power.getEnergyStored() + " " + out.getStackInSlot(0) + " " +
                    logic.getProgress());
        in.setStackInSlot(0, out.getStackInSlot(0).copy());
        for (int i = 0; i < out.getSlots(); i++) out.setStackInSlot(i, new ItemStack(Items.STONE, 64));
        tank.setFluidInTank(0, balanda.getFluid(1000));
        fields.tick(h.getLevel());
        logic.serverTick();
        if (!c.fieldActive() || in.getStackInSlot(0).getCount() != 2 || tank.getFluidInTank(0).isEmpty())
            h.fail("blocked before start");
        out.setStackInSlot(0, ItemStack.EMPTY);
        power.addEnergy(65536 * 3);
        logic.serverTick();
        logic.serverTick();
        if (logic.getDuration() != 600 || logic.getProgress() != 1) h.fail("imprint " + logic.getProgress());
        power.removeEnergy(power.getEnergyStored());
        power.addEnergy(65536);
        fields.tick(h.getLevel());
        logic.serverTick();
        for (int i = 0; i < 1300; i++) logic.serverTick();
        if (!c.fieldActive() || power.getEnergyStored() != 32768 || logic.getProgress() != 1 || logic.isSuspend())
            h.fail("field priority");
        power.removeEnergy(32768);
        fields.tick(h.getLevel());
        if (c.fieldActive()) h.fail("blackout");
        c.onPartUnload();
        if (!c.checkPatternWithLock()) h.fail("tower part unload");
        c.onStructureFormed();
        c = (SilenceTransmitter) reload(h, c);
        if (c.getRecipeLogic().getDuration() != 600) h.fail("lost paid batch");
        out.setStackInSlot(0, new ItemStack(Items.STONE, 64));
        for (int i = 0; i < 630; i++) {
            c.getEnergyContainer().addEnergy(98304);
            fields.tick(h.getLevel());
            c.getRecipeLogic().serverTick();
        }
        if (c.getRecipeLogic().getProgress() != 600 || !c.fieldActive())
            h.fail("pending " + c.getRecipeLogic().getProgress());
        out.setStackInSlot(0, ItemStack.EMPTY);
        c.getRecipeLogic().serverTick();
        c.getRecipeLogic().serverTick();
        if (!out.getStackInSlot(0).is(SILENCE_IMPRINT.get()) || out.getStackInSlot(0).getCount() != 2 ||
                in.getStackInSlot(0).getCount() != 1 || !tank.getFluidInTank(0).isEmpty())
            h.fail("stamp");
        c.onStructureInvalid();
        h.succeed();
    }

    // Separate dimension tick window: the batch/overlap fixtures also drive this level's field index.
    @GameTest(template = "gameplay_screen", batch = "vtykanie_lifecycle")
    public static void automaticField(GameTestHelper h) {
        var c = (SilenceTransmitter) form(h, SINGULAR_VTYKATEL, Rotation.NONE);
        var pos = BASE.offset(0, 1, 6);
        h.setBlock(pos, SkufSingleblockMachines.VIBE_STABILIZER[LV].getBlock());
        var logic = LinkedStation.tilt((SkufTiltMachine) at(h, pos));
        c.getRecipeLogic().setWorkingEnabled(false);
        c.getEnergyContainer().addEnergy(32768 * 12);
        h.runAfterDelay(5, () -> {
            if (!c.fieldActive() || !logic.vtykanie() || c.targets() < 1)
                h.fail("automatic coverage receiver=" + logic.vtykanie() + " source=" + c.fieldActive() + " stored=" +
                        c.getEnergyContainer().getEnergyStored());
            c.getEnergyContainer().removeEnergy(c.getEnergyContainer().getEnergyStored());
            h.runAfterDelay(2, () -> {
                if (logic.vtykanie() || c.fieldActive()) h.fail("automatic shutdown receiver=" + logic.vtykanie() +
                        " source=" + c.fieldActive() + " stored=" + c.getEnergyContainer().getEnergyStored());
                c.onStructureInvalid();
                h.succeed();
            });
        });
    }

    @GameTest(template = "gameplay_screen")
    public static void overlappingFields(GameTestHelper h) throws Exception {
        var tower = (SilenceTransmitter) form(h, SINGULAR_VTYKATEL, Rotation.NONE);
        var other = (SilenceTransmitter) formAt(h, SINGULAR_VTYKATEL, Rotation.NONE, BASE.above(16));
        var index = VtykanieFields.of(h.getLevel());
        if (!tower.covers(tower.getPos().east(64).above(200)) || tower.covers(tower.getPos().east(64).north()))
            h.fail("cylinder");
        var forced = new java.util.HashSet<>(h.getLevel().getForcedChunks());
        for (int i = 0; i < 14; i++) {
            var pos = BASE.offset(i % 7 - 3, 1, 6 + i / 7);
            h.setBlock(pos, SkufSingleblockMachines.VIBE_STABILIZER[LV].getBlock());
            VtykanieFields.register(LinkedStation.tilt((SkufTiltMachine) at(h, pos)));
        }
        var machine = (SkufTiltMachine) at(h, BASE.offset(-3, 1, 6));
        var logic = LinkedStation.tilt(machine);
        logic.setStatus(RecipeLogic.Status.WAITING);
        tower.getEnergyContainer().addEnergy(32768);
        other.getEnergyContainer().addEnergy(32768);
        index.tick(h.getLevel());
        if (!logic.vtykanie() || tower.targets() < 14 || tower.jams() < 1 ||
                !forced.equals(h.getLevel().getForcedChunks()))
            h.fail("coverage " + tower.targets());
        var add = SkufTiltRecipeLogic.class.getDeclaredMethod("addHiddenTilt", int.class);
        add.setAccessible(true);
        add.invoke(logic, 10);
        if (logic.getHiddenTilt() != 5) h.fail("stacked");
        tower.onStructureInvalid();
        if (!logic.vtykanie()) h.fail("lost second field");
        other.onPartUnload();
        if (logic.vtykanie()) h.fail("unloaded field");
        h.succeed();
    }

    @GameTest(template = "gameplay_screen")
    public static void deepReserve(GameTestHelper h) throws Exception {
        h.setBlock(BASE, SkufSingleblockMachines.VIBE_STABILIZER[LV].getBlock());
        var machine = (SkufTiltMachine) at(h, BASE);
        var logic = LinkedStation.tilt(machine);
        var hidden = SkufTiltRecipeLogic.class.getDeclaredMethod("tickHiddenTilt");
        var refill = SkufTiltRecipeLogic.class.getDeclaredMethod("updateReserve", int.class);
        var reserve = SkufTiltRecipeLogic.class.getDeclaredField("reserveHundredths");
        hidden.setAccessible(true);
        refill.setAccessible(true);
        reserve.setAccessible(true);
        logic.setHiddenTiltForTest(10);
        logic.setVtykanie(true);
        for (int i = 0; i < 1250; i++) refill.invoke(logic, 50);
        for (int i = 0; i < 10; i++) hidden.invoke(logic);
        if (logic.getHiddenTilt() != 9 || reserve.getInt(logic) != 60000) h.fail("recovery or idle");
        logic.setWaiting(net.minecraft.network.chat.Component.translatable("gtceu.insufficient_out"));
        for (int i = 0; i < 400; i++) hidden.invoke(logic);
        if (logic.getHiddenTilt() != 16 || reserve.getInt(logic) != 20000)
            h.fail("burst or protected drip " + logic.getHiddenTilt());
        logic.setVtykanie(false);
        for (int i = 0; i < 40; i++) hidden.invoke(logic);
        if (logic.getHiddenTilt() != 17 || reserve.getInt(logic) != 20000) h.fail("freeze");
        var nbt = h.getLevel().getBlockEntity(machine.getPos()).saveWithFullMetadata();
        refill.invoke(logic, 50);
        h.getLevel().getBlockEntity(machine.getPos()).load(nbt);
        logic.setVtykanie(true);
        for (int i = 0; i < 200; i++) hidden.invoke(logic);
        if (logic.getHiddenTilt() != 17 || reserve.getInt(logic) != 0) h.fail("reserve reload");
        for (int i = 0; i < 40; i++) hidden.invoke(logic);
        if (logic.getHiddenTilt() != 18) h.fail("half drip + saved half");
        logic.setStatus(RecipeLogic.Status.IDLE);
        logic.setVtykanie(false);
        for (int i = 0; i < 36; i++) hidden.invoke(logic);
        if (logic.getHiddenTilt() != 18) h.fail("unpowered recovery");
        logic.setVtykanie(true);
        hidden.invoke(logic);
        if (logic.getHiddenTilt() != 17) h.fail("recovery progress lost on switch");
        h.succeed();
    }

    // Stop at the connection boundary. This exercises the real dimension, return data and
    // spawn search without creating a socket for a fake player.
    private static final class Rider extends net.minecraftforge.common.util.FakePlayer {

        net.minecraft.server.level.ServerLevel destination;
        BlockPos landing;

        Rider(net.minecraft.server.level.ServerLevel level, String name) {
            super(level, new com.mojang.authlib.GameProfile(java.util.UUID.randomUUID(), name));
        }

        @Override
        public void teleportTo(net.minecraft.server.level.ServerLevel level, double x, double y, double z, float yaw,
                               float pitch) {
            destination = level;
            landing = BlockPos.containing(x, y, z);
        }
    }

    @GameTest(template = "gameplay_screen", timeoutTicks = 300)
    public static void lastBus(GameTestHelper h) throws Exception {
        var c = (VillageGate) form(h, PGT_GATE, Rotation.NONE);
        var f = VillageGate.class.getDeclaredField("open");
        f.setAccessible(true);
        f.setBoolean(c, true);
        var pgt = h.getLevel().getServer().getLevel(VillageTravel.PGT);
        if (pgt == null) h.fail("dimension absent");
        var world = h.getLevel();
        var original = world.getSharedSpawnPos();
        float angle = world.getSharedSpawnAngle();
        var platform = c.getPos().above();
        var dry = BASE.offset(-6, 1, -6);
        h.setBlock(dry.below(), Blocks.STONE);
        h.setBlock(dry, Blocks.AIR);
        h.setBlock(dry.above(), Blocks.AIR);
        if (!Novokopiyskoe.seed(pgt.getServer()) || !Novokopiyskoe.seed(pgt.getServer())) h.fail("failed town install");
        pgt.getChunkAt(VillageTravel.STOP);
        if (!pgt.getBlockState(VillageTravel.STOP.below()).is(Blocks.YELLOW_CONCRETE)) h.fail("missing town stop");
        var riders = new Rider[3];
        for (int i = 0; i < riders.length; i++) {
            var player = new Rider(world, "visitor" + i);
            VillageTravel.enter(player, c);
            if (player.destination != pgt || !player.landing.equals(VillageTravel.ARRIVAL)) h.fail("arrival");
            riders[i] = new Rider(pgt, "return" + i);
            riders[i].getPersistentData().merge(player.getPersistentData().copy());
        }
        try {
            // Provide an explicit, dry spawn in the template. The test server's own
            // spawn can be on an ocean floor, depending on the world seed.
            world.setDefaultSpawnPos(h.absolutePos(dry), angle);
            VillageTravel.back(riders[0]);
            if (riders[0].destination != world || !platform.equals(riders[0].landing)) h.fail("original gate");
            h.setBlock(c.getPos().subtract(h.absolutePos(BlockPos.ZERO)), Blocks.AIR);
            VillageTravel.back(riders[1]);
            if (riders[1].destination != world || !h.absolutePos(dry).equals(riders[1].landing))
                h.fail("spawn fallback");
        } finally {
            world.setDefaultSpawnPos(original, angle);
        }
        VillageTravel.back(riders[2]);
        var end = riders[2].landing;
        if (riders[2].destination != world || end == null ||
                !(end.closerThan(platform, 6) || end.closerThan(original, 20)) ||
                !world.getFluidState(end.below()).isEmpty() || !world.isEmptyBlock(end) ||
                !world.isEmptyBlock(end.above()))
            h.fail("unsafe fallback " + end + " spawn " + original);
        h.succeed();
    }

    @GameTest(template = "gameplay_screen")
    public static void lastMinute(GameTestHelper h) throws Exception {
        var c = (VillageGate) form(h, PGT_GATE, Rotation.NONE);
        var face = BASE.south(4);
        var in = ((ItemBusPartMachine) at(h, face.west(3))).getInventory();
        var a = ((FluidHatchPartMachine) at(h, face.west(2))).tank;
        var b = ((FluidHatchPartMachine) at(h, face.east(2))).tank;
        if (b.getTankCapacity(0) < 64000) h.fail("undersized preview");
        a.setFluidInTank(0, villageSilence.getFluid(4000));
        b.setFluidInTank(0, stabilizedVibe.getFluid(64000));
        in.setStackInSlot(0, DEREVENSKIY_POKOY_SINGULARITY.asStack());
        var l = link(h, c, 0);
        link(h, c, 1);
        link(h, c, 2);
        if (c.links().length != 3) h.fail("links " + c.links().length);
        c.getRecipeLogic().serverTick();
        if (c.elapsed() != 0) h.fail("blackout");
        c.getEnergyContainer().addEnergy(4L * VA[UHV]);
        var visible = SkufTiltRecipeLogic.class.getDeclaredField("tiltLevel");
        visible.setAccessible(true);
        visible.setInt(l, 1);
        c.getRecipeLogic().serverTick();
        if (c.elapsed() != 0 || !"tilt".equals(c.reason)) h.fail("tilt ignored");
        visible.setInt(l, 0);
        var target = (SkufTiltMachine) l.getMachine();
        target.setSauna(() -> true);
        l.setVtykanie(true);
        var cool = SkufTiltRecipeLogic.class.getDeclaredMethod("tiltServerTick");
        cool.setAccessible(true);
        visible.setInt(l, 5);
        cool.invoke(l);
        int expected = target.getOffsetTimer() % 40 == 0 ? 4 : 5;
        if (l.getTiltLevel() != expected) h.fail("stacked sauna cooling");
        visible.setInt(l, 0);
        l.setHiddenTiltForTest(1);
        c.getRecipeLogic().serverTick();
        if (c.elapsed() != 0 || !"hidden".equals(c.reason)) h.fail("hidden " + c.reason);
        l.setHiddenTiltForTest(0);
        c.getRecipeLogic().serverTick();
        if (c.elapsed() != 1) h.fail("start " + c.reason);
        c.onPartUnload();
        if (!c.checkPatternWithLock()) h.fail("gate part unload");
        c.onStructureFormed();
        if (c.elapsed() != 1) h.fail("lost activation");
        l.setStatus(RecipeLogic.Status.WAITING);
        c.getRecipeLogic().serverTick();
        if (c.elapsed() != 1 || !"jam".equals(c.reason)) h.fail("jam ignored");
        l.setStatus(RecipeLogic.Status.IDLE);
        var p = BlockPos.of(c.links()[0]);
        c.toggle(p);
        if (c.elapsed() != 0 || c.links().length != 2) h.fail("changed roster");
        c.toggle(p);
        for (int i = 0; i < 1180; i++) {
            c.getEnergyContainer().addEnergy(VA[UHV]);
            c.getRecipeLogic().serverTick();
        }
        c = (VillageGate) reload(h, c);
        if (c.elapsed() != 1180 || c.locked()) h.fail("59 seconds " + c.elapsed());
        for (int i = 0; i < 20; i++) {
            c.getEnergyContainer().addEnergy(VA[UHV]);
            c.getRecipeLogic().serverTick();
        }
        c = (VillageGate) reload(h, c);
        c.getRecipeLogic().serverTick();
        if (!c.locked() || a.getFluidInTank(0).getAmount() != 2000 || !b.getFluidInTank(0).isEmpty() ||
                in.getStackInSlot(0).isEmpty())
            h.fail("activation " + c.reason);
        h.succeed();
    }

    @GameTest(template = "gameplay_screen")
    public static void parallelFactory(GameTestHelper h) {
        var c = (CorrectThingsFactory) form(h, CORRECT_THINGS_FACTORY, Rotation.NONE);
        var face = BASE.above().south(6);
        var bus = (ItemBusPartMachine) at(h, face.west(3));
        var input = bus.getInventory();
        var tank = ((FluidHatchPartMachine) at(h, face.west(2))).tank;
        var out = ((ItemBusPartMachine) at(h, face.east(2))).getInventory();
        bus.getCircuitInventory().setStackInSlot(0, IntCircuitBehaviour.stack(2));
        input.setStackInSlot(0, SHIV_BLANK.asStack(8));
        tank.setFluidInTank(0, stabilizedVibe.getFluid(2000));
        var r = h.getLevel().getRecipeManager().getAllRecipesFor(c.getRecipeType()).stream()
                .filter(x -> x.data.getInt("program") == 2).findFirst().orElseThrow();
        if (c.fullModifyRecipe(r).parallels != 1) h.fail("exceeded UV");
        c.onStructureInvalid();
        h.setBlock(BASE.above().north(6),
                com.gregtechceu.gtceu.common.data.GTMachines.ENERGY_INPUT_HATCH[UHV].getBlock());
        if (!c.checkPatternWithLock()) h.fail("UHV upgrade");
        c.onStructureFormed();
        var logic = c.getRecipeLogic();
        var multi = c.fullModifyRecipe(r);
        if (multi == null || multi.parallels != 4 || multi.getInputEUt().getTotalEU() != 4L * VA[UV] ||
                multi.duration != 100)
            h.fail("bad UHV parallels " + (multi == null ? "null" :
                    multi.parallels + " cost " + multi.getInputEUt().getTotalEU() + " time " + multi.duration));
        c.getEnergyContainer().addEnergy(10L * VA[UHV]);
        for (int i = 0; i < out.getSlots(); i++) out.setStackInSlot(i, new ItemStack(Items.STONE, 64));
        logic.serverTick();
        if (input.getStackInSlot(0).getCount() != 8) h.fail("wasted inputs");
        out.setStackInSlot(0, ItemStack.EMPTY);
        logic.serverTick();
        logic.serverTick();
        if (!tank.getFluidInTank(0).isEmpty() || !input.getStackInSlot(0).isEmpty() || logic.getProgress() != 1)
            h.fail("parallel inputs");
        h.setBlock(BASE.above(7), Blocks.AIR);
        if (c.checkPatternWithLock()) h.fail("no heart");
        c.onStructureInvalid();
        logic.serverTick();
        if (logic.getProgress() != 1) h.fail("lost cycle on removal");
        h.setBlock(BASE.above(7), SkufBlocks.URAL_HEART_BLOCK.get());
        if (!c.checkPatternWithLock()) h.fail("cannot repair");
        c.onStructureFormed();
        c = (CorrectThingsFactory) reload(h, c);
        logic = c.getRecipeLogic();
        out.setStackInSlot(0, new ItemStack(Items.STONE, 64));
        for (int i = 0; i < 103; i++) {
            c.getEnergyContainer().addEnergy(VA[UHV]);
            logic.serverTick();
        }
        if (!logic.isWaiting()) h.fail("output not held");
        var waitReason = logic.getWaitingReason();
        if (waitReason == null || !(waitReason.getContents() instanceof TranslatableContents tc) ||
                !"skufaddon.end.output".equals(tc.getKey()))
            h.fail("wrong waitingReason: " + waitReason);
        out.setStackInSlot(0, ItemStack.EMPTY);
        logic.serverTick();
        logic.serverTick();
        if (out.getStackInSlot(0).getCount() != 64 ||
                !h.getBlockState(BASE.above(7)).is(SkufBlocks.URAL_HEART_BLOCK.get()))
            h.fail("heart or delivery");
        h.succeed();
    }

    @GameTest(template = "gameplay_screen", timeoutTicks = 40)
    public static void factoryCancelReasonAndDisplayText(GameTestHelper h) {
        var c = (CorrectThingsFactory) form(h, CORRECT_THINGS_FACTORY, Rotation.NONE);
        var face = BASE.above().south(6);
        var bus = (ItemBusPartMachine) at(h, face.west(3));
        bus.getCircuitInventory().setStackInSlot(0, IntCircuitBehaviour.stack(2));
        c.getEnergyContainer().addEnergy(1L);
        var r = h.getLevel().getRecipeManager().getAllRecipesFor(c.getRecipeType()).stream()
                .filter(x -> x.data.getInt("program") == 2).findFirst().orElseThrow();
        ModifierFunction fn = CorrectThingsFactory.parallel(c, r);
        if (fn == ModifierFunction.NULL || fn.apply(r) != null)
            h.fail("expected cancel ModifierFunction with reason, got " + fn);
        if (c.fullModifyRecipe(r) != null) h.fail("expected fullModifyRecipe to cancel");
        h.runAfterDelay(10, () -> {
            List<Component> lines = new ArrayList<>();
            c.addDisplayText(lines);
            boolean sawPower = false;
            boolean sawHeart = false;
            String circuitName = IntCircuitBehaviour.stack(2).getHoverName().getString();
            for (var line : lines) {
                if (line.getContents() instanceof TranslatableContents tc) {
                    if ("skufaddon.end.power".equals(tc.getKey())) sawPower = true;
                    if ("skufaddon.end.heart".equals(tc.getKey())) sawHeart = true;
                    if ("skufaddon.end.missing".equals(tc.getKey()) && tc.getArgs().length > 0 &&
                            tc.getArgs()[0] instanceof Component arg &&
                            arg.getString().equals(circuitName)) {
                        h.fail("integrated circuit shown as missing: " + line.getString());
                        return;
                    }
                }
            }
            if (sawHeart || !sawPower) {
                h.fail("expected skufaddon.end.power when energy=1L, sawPower=" + sawPower + " sawHeart=" + sawHeart);
                return;
            }
            h.succeed();
        });
    }

    @GameTest(template = "gameplay_screen")
    public static void programs(GameTestHelper h) {
        var c = (CorrectThingsFactory) form(h, CORRECT_THINGS_FACTORY, Rotation.NONE);
        var face = BASE.above().south(6);
        var bus = (ItemBusPartMachine) at(h, face.west(3));
        var input = bus.getInventory();
        var tank = ((FluidHatchPartMachine) at(h, face.west(2))).tank;
        var out = ((ItemBusPartMachine) at(h, face.east(2))).getInventory();
        var recipes = h.getLevel().getRecipeManager().getAllRecipesFor(c.getRecipeType());
        if (recipes.size() != 5) h.fail("factory index " + recipes.size());
        for (var r : recipes) {
            int n = r.data.getInt("program");
            if (r.duration != new int[] { 0, 200, 100, 400, 600, 300 }[n] || r.getInputEUt().getTotalEU() != VA[UV])
                h.fail("base " + n);
            int i = 0;
            for (var stack : RecipeHelper.getInputItems(r)) {
                if (stack.is(URAL_HEART.get())) h.fail("heart consumed");
                if (!IntCircuitBehaviour.isIntegratedCircuit(stack)) input.setStackInSlot(i++, stack.copy());
            }
            bus.getCircuitInventory().setStackInSlot(0, IntCircuitBehaviour.stack(n));
            for (var f : RecipeHelper.getInputFluids(r)) tank.setFluidInTank(0, f.copy());
            c.getEnergyContainer().addEnergy(4L * VA[UV]);
            var logic = c.getRecipeLogic();
            if (!logic.searchRecipe().hasNext()) h.fail("no program " + n);
            logic.serverTick();
            if (!logic.isWorking()) h.fail("start " + n);
            for (int k = 0; k < r.duration + 1; k++) {
                c.getEnergyContainer().addEnergy(VA[UV]);
                logic.serverTick();
            }
            var result = out.getStackInSlot(0);
            if (result.getCount() != new int[] { 0, 16, 16, 1, 8, 4 }[n] ||
                    !result.is(RecipeHelper.getOutputItems(r).get(0).getItem()))
                h.fail("result " + n + " " + result);
            out.setStackInSlot(0, ItemStack.EMPTY);
        }
        h.succeed();
    }

    @GameTest(template = "gameplay_screen")
    public static void silenceTransmitterPersistsBoundary(GameTestHelper h) {
        var c = (SilenceTransmitter) form(h, SINGULAR_VTYKATEL, Rotation.NONE);
        c.setBoundary(true);
        c = (SilenceTransmitter) reload(h, c);
        if (!c.boundary()) {
            h.fail("Expected SilenceTransmitter.boundary to persist across NBT reload");
            return;
        }
        h.succeed();
    }
}
