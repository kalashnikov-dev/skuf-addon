package com.arturgpt.skufaddon.common.machine.multiblock.collider;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.common.data.SkufBlocks;
import com.arturgpt.skufaddon.common.data.SkufItems;
import com.arturgpt.skufaddon.common.data.SkufMaterials;
import com.arturgpt.skufaddon.common.data.SkufMultiblockMachines;

import com.gregtechceu.gtceu.api.GTValues;
import com.gregtechceu.gtceu.api.machine.MetaMachine;
import com.gregtechceu.gtceu.api.machine.WorkableTieredMachine;
import com.gregtechceu.gtceu.api.machine.trait.NotifiableItemStackHandler;
import com.gregtechceu.gtceu.api.recipe.GTRecipe;
import com.gregtechceu.gtceu.api.recipe.RecipeHelper;
import com.gregtechceu.gtceu.common.data.GTBlocks;
import com.gregtechceu.gtceu.common.data.GTMachines;
import com.gregtechceu.gtceu.common.machine.multiblock.part.FluidHatchPartMachine;
import com.gregtechceu.gtceu.common.machine.multiblock.part.ItemBusPartMachine;
import com.gregtechceu.gtceu.common.machine.multiblock.part.MaintenanceHatchPartMachine;

import net.minecraft.core.BlockPos;
import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.Rotation;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;
import net.minecraftforge.registries.ForgeRegistries;

@PrefixGameTestTemplate(false)
@GameTestHolder(SkufAddon.MOD_ID)
public final class ColliderGameTest {

    private static final BlockPos CENTER = new BlockPos(7, 2, 7);
    private static final BlockPos FRONT = CENTER.south(5);
    private static final BlockPos BACK = CENTER.north(5);

    private static MetaMachine at(GameTestHelper h, BlockPos pos) {
        return MetaMachine.getMachine(h.getLevel(), h.absolutePos(pos));
    }

    private static MemeticCollider assemble(GameTestHelper h, Rotation rotation) {
        var cells = SkufMultiblockMachines.MEMETIC_COLLIDER.getMatchingShapes().get(0).getBlocks();
        int modules = 0, coils = 0;
        for (int x = 0; x < 11; x++) for (int y = 0; y < 5; y++) for (int z = 0; z < 11; z++) {
            var state = cells[x][y][z].getBlockState();
            if (state.is(SkufBlocks.UGAR_FOCUS_MODULE.get())) modules++;
            if (state.is(GTBlocks.COIL_HSSG.get())) coils++;
            h.setBlock(CENTER.offset(new BlockPos(x - 5, y - 1, z - 5).rotate(rotation)), state.rotate(rotation));
        }
        var c = (MemeticCollider) at(h, CENTER.offset(new BlockPos(0, 0, 5).rotate(rotation)));
        if (modules != 4 || coils != 12 || !c.checkPatternWithLock()) h.fail("Invalid preview " + rotation);
        c.onStructureFormed();
        return c;
    }

    @GameTest(template = "gameplay_screen")
    public static void ring(GameTestHelper h) {
        var sample = assemble(h, Rotation.NONE);
        for (var port : new BlockPos[] { FRONT.west(2), FRONT.east(), BACK.west(), BACK }) {
            var state = h.getBlockState(port);
            h.setBlock(port, SkufBlocks.COLLISION_CASING.get());
            if (sample.checkPatternWithLock()) h.fail("Missing port accepted at " + port);
            h.setBlock(port, state);
        }
        sample.onStructureInvalid();
        for (var rotation : Rotation.values()) {
            var c = assemble(h, rotation);
            h.setBlock(CENTER, Blocks.STONE);
            if (c.checkPatternWithLock()) h.fail("Beam obstruction accepted");
            h.setBlock(CENTER, Blocks.AIR);
            h.setBlock(FRONT.above(2), Blocks.AIR);
            if (c.checkPatternWithLock()) h.fail("Missing focus module accepted");
            c.onStructureInvalid();
            if (c.isFormed()) h.fail("Still formed");
        }
        h.succeed();
    }

    private static MemeticCollider reload(GameTestHelper h, MemeticCollider c) {
        var saved = h.getLevel().getBlockEntity(c.getPos()).saveWithFullMetadata();
        var state = h.getBlockState(FRONT);
        c.onStructureInvalid();
        h.setBlock(FRONT, Blocks.AIR);
        h.setBlock(FRONT, state);
        var replacement = (MemeticCollider) at(h, FRONT);
        if (replacement == c) h.fail("Did not create a fresh controller");
        h.getLevel().getBlockEntity(replacement.getPos()).load(saved);
        if (!replacement.checkPatternWithLock()) h.fail("Restart pattern");
        replacement.onStructureFormed();
        return replacement;
    }

    @GameTest(template = "empty_5x5")
    public static void chemicalStart(GameTestHelper h) {
        var pos = new BlockPos(2, 1, 2);
        h.setBlock(pos, GTMachines.CHEMICAL_REACTOR[GTValues.LuV].getBlock());
        var reactor = (WorkableTieredMachine) at(h, pos);
        reactor.importItems.setStackInSlot(0, SkufItems.UGAR_FOCUSER.asStack());
        reactor.importItems.setStackInSlot(1, SkufItems.ARTURIAN_MAINFRAME.asStack());
        reactor.importFluids.setFluidInTank(0, SkufMaterials.memeticResin.getFluid(1000));
        reactor.importFluids.setFluidInTank(1, SkufMaterials.stabilizedVibe.getFluid(4000));
        int eu = GTValues.VA[GTValues.LuV];
        for (int i = 0; i <= 400; i++) {
            reactor.energyContainer.setEnergyStored(eu);
            reactor.recipeLogic.serverTick();
        }
        if (!reactor.importItems.isEmpty() || !reactor.importFluids.getFluidInTank(0).isEmpty() ||
                !reactor.importFluids.getFluidInTank(1).isEmpty())
            h.fail("Chemical inputs not consumed");
        checkDust(h, reactor.exportItems.getStackInSlot(0), reactor.exportItems.getStackInSlot(1), 2, 1);
        h.succeed();
    }

    private static MemeticCollider replaceFromDrop(GameTestHelper h, MemeticCollider c) {
        var state = h.getBlockState(FRONT);
        var drops = Block.getDrops(state, h.getLevel(), c.getPos(),
                h.getLevel().getBlockEntity(c.getPos()));
        if (drops.size() != 1 || !drops.get(0).hasTag()) h.fail("Missing controller data " + drops + " " +
                h.getLevel().getBlockEntity(c.getPos()).saveWithoutMetadata());
        c.onStructureInvalid();
        h.setBlock(FRONT, Blocks.AIR);
        h.setBlock(FRONT, state);
        var placed = (MemeticCollider) at(h, FRONT);
        placed.loadFromItem(drops.get(0).getTag());
        if (placed.isFormed() || placed.getRecipeLogic().getDuration() != 400 || !placed.checkPatternWithLock())
            h.fail("Invalid controller drop " + drops.get(0).getTag());
        placed.onStructureFormed();
        return placed;
    }

    @GameTest(template = "gameplay_screen")
    public static void production(GameTestHelper h) {
        var c = assemble(h, Rotation.NONE);
        if (at(h, FRONT
                .west()) instanceof MaintenanceHatchPartMachine hatch)
            hatch.fixAllMaintenanceProblems();
        var logic = c.getRecipeLogic();
        var input = ((ItemBusPartMachine) at(h, FRONT.west(2))).getInventory();
        var resin = ((FluidHatchPartMachine) at(h, BACK.west())).tank;
        var vibe = ((FluidHatchPartMachine) at(h, BACK.east())).tank;
        var a = ((ItemBusPartMachine) at(h, FRONT.east())).getInventory();
        var b = ((ItemBusPartMachine) at(h, FRONT.east(2))).getInventory();
        input.setStackInSlot(0, new ItemStack(SkufItems.ARTURIAN_MAINFRAME.get()));
        resin.setFluidInTank(0, SkufMaterials.memeticResin.getFluid(1000));
        vibe.setFluidInTank(0, SkufMaterials.stabilizedVibe.getFluid(4000));
        int eu = GTValues.VA[GTValues.LuV];
        c.getEnergyContainer().addEnergy(2L * eu);
        for (var bus : new NotifiableItemStackHandler[] { a, b }) {
            for (int i = 0; i < bus.getSlots(); i++) bus.setStackInSlot(i, new ItemStack(Items.STONE, 64));
        }
        a.setStackInSlot(0, ItemStack.EMPTY);
        logic.serverTick();
        if (logic.isWorking() || input.getStackInSlot(0).isEmpty() || resin.getFluidInTank(0).getAmount() != 1000 ||
                vibe.getFluidInTank(0).getAmount() != 4000)
            h.fail("Charged with only one free slot");
        b.setStackInSlot(0, ItemStack.EMPTY);
        var probe = (GTRecipe) h.getLevel().getServer().getRecipeManager().byKey(
                new ResourceLocation("gtceu", "memetic_collision/late_memetic_collision")).orElseThrow();
        var modified = c.fullModifyRecipe(probe);
        if (modified == null) h.fail("Cannot modify " + c.getTier() + " " + c.getParts());
        var check = RecipeHelper.matchContents(c, modified);
        if (!check.isSuccess()) h.fail("Match " + check + " energy " + c.getEnergyContainer().getEnergyStored());
        if (!logic.searchRecipe().hasNext()) h.fail("No index result");
        logic.serverTick();
        if (!logic.isWorking() || logic.getDuration() != 400 || !input.getStackInSlot(0).isEmpty() ||
                !resin.getFluidInTank(0).isEmpty() || !vibe.getFluidInTank(0).isEmpty())
            h.fail("Start failed " + logic.getDuration());
        logic.serverTick();
        if (logic.getProgress() != 1 || c.getEnergyContainer().getEnergyStored() != eu) h.fail("Wrong EU/t");
        logic.serverTick();
        logic.serverTick();
        if (!logic.isWaiting() || c.collisionTick() != -1) h.fail("Power loss");
        c.onPartUnload();
        if (!c.checkPatternWithLock()) h.fail("Unload");
        c.onStructureFormed();
        h.setBlock(FRONT.above(2), Blocks.AIR);
        c.onStructureInvalid();
        h.setBlock(FRONT.above(2), SkufBlocks.UGAR_FOCUS_MODULE.get());
        if (!c.checkPatternWithLock()) h.fail("Reassembly");
        c.onStructureFormed();
        if (logic.getDuration() != 400 || logic.getLastRecipe() == null) h.fail("Lost paid recipe");
        c = reload(h, c);
        logic = c.getRecipeLogic();
        if (logic.getDuration() != 400 || logic.getLastRecipe() == null) h.fail("Lost cycle on restart");
        c = replaceFromDrop(h, c);
        logic = c.getRecipeLogic();
        b.setStackInSlot(0, new ItemStack(Items.STONE, 64));
        for (int i = 0; i < 470; i++) {
            c.getEnergyContainer().addEnergy(eu);
            logic.serverTick();
        }
        if (!logic.isWaiting() || logic.getProgress() != 400 || !a.getStackInSlot(0).isEmpty() ||
                c.collisionTick() != -1)
            h.fail("Partial output or early flash " + logic.getProgress());
        c = reload(h, c);
        logic = c.getRecipeLogic();
        if (logic.getProgress() != 400) h.fail("Lost pending output on restart");
        b.setStackInSlot(0, ItemStack.EMPTY);
        for (int i = 0; i < 10; i++) logic.serverTick();
        if (c.collisionTick() < 0 || !logic.isIdle()) h.fail("Did not finish");
        checkDust(h, a.getStackInSlot(0), b.getStackInSlot(0), 4, 2);
        c = reload(h, c);
        for (int i = 0; i < 10; i++) c.getRecipeLogic().serverTick();
        if (c.collisionTick() != -1) h.fail("Repeated completion on restart");
        checkDust(h, a.getStackInSlot(0), b.getStackInSlot(0), 4, 2);
        var chemical = (GTRecipe) h.getLevel().getServer().getRecipeManager().byKey(
                new ResourceLocation("gtceu", "chemical_reactor/late_memetic_neutron")).orElseThrow();
        var products = RecipeHelper.getOutputItems(chemical);
        if (chemical.duration != 400 || chemical.getInputEUt().getTotalEU() != eu) h.fail("Chemical cost");
        checkDust(h, products.get(0), products.get(1), 2, 1);
        c.onStructureInvalid();
        h.setBlock(BACK, GTMachines.ENERGY_INPUT_HATCH[GTValues.ZPM].getBlock());
        if (!c.checkPatternWithLock()) h.fail("ZPM hatch");
        c.onStructureFormed();
        var oc = c.fullModifyRecipe(probe);
        if (oc == null || oc.duration != 200 || oc.getInputEUt().getTotalEU() != 4L * eu) h.fail("ZPM overclock");
        h.succeed();
    }

    private static void checkDust(GameTestHelper h, ItemStack a, ItemStack b, int n, int d) {
        for (var stack : new ItemStack[] { a, b }) {
            String id = ForgeRegistries.ITEMS.getKey(stack.getItem()).getPath();
            if (id.equals("memetic_neutron_dust") && stack.getCount() == n) n = 0;
            else if (id.equals("defective_meaning_dust") && stack.getCount() == d) d = 0;
            else h.fail("Unexpected output " + stack);
        }
        if (n + d != 0) h.fail("Missing dust");
    }
}
