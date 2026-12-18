package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.common.data.SkufSingleblockMachines;
import com.arturgpt.skufaddon.common.machine.singleblock.tilt.SkufTiltMachine;
import com.arturgpt.skufaddon.common.machine.singleblock.tilt.SkufTiltRecipeLogic;

import com.gregtechceu.gtceu.api.GTValues;
import com.gregtechceu.gtceu.api.machine.MetaMachine;

import net.minecraft.core.BlockPos;
import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.entity.LightningBolt;
import net.minecraft.world.entity.animal.goat.Goat;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.item.WrittenBookItem;
import net.minecraft.world.level.block.Blocks;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;

@PrefixGameTestTemplate(false)
@GameTestHolder(SkufAddon.MOD_ID)
public final class SkyExecutorGameTest {

    private SkyExecutorGameTest() {}

    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void coolTiltSafeLandingItemsAndWitnessPrune(GameTestHelper helper) {
        ServerLevel level = helper.getLevel();
        for (int x = 0; x < 5; x++) {
            for (int z = 0; z < 5; z++) {
                helper.setBlock(new BlockPos(x, 0, z), Blocks.STONE);
            }
        }

        // 1. cool_tilt safely reduces hiddenTilt on SkufTiltRecipeLogic
        BlockPos machRel = new BlockPos(2, 1, 2);
        helper.setBlock(machRel, SkufSingleblockMachines.CNC_MACHINE[GTValues.LV].getBlock());
        MetaMachine mm = MetaMachine.getMachine(level, helper.absolutePos(machRel));
        if (!(mm instanceof SkufTiltMachine tiltMachine)) {
            helper.fail("Expected SkufTiltMachine");
            return;
        }
        SkufTiltRecipeLogic logic = (SkufTiltRecipeLogic) tiltMachine.getRecipeLogic();
        logic.setHiddenTiltForTest(45);
        int removed = logic.reduceHiddenTilt(20);
        if (removed != 20 || logic.getHiddenTilt() != 25) {
            helper.fail("Expected reduceHiddenTilt(20) from 45 to leave 25, got " + logic.getHiddenTilt());
            return;
        }
        logic.reduceHiddenTilt(100);
        if (logic.getHiddenTilt() != 0) {
            helper.fail("Expected reduceHiddenTilt clamped at 0, got " + logic.getHiddenTilt());
            return;
        }

        // 2. Safe standing spot rejects lava floor & blocked head, accepts stone floor + 2 air blocks
        BlockPos safeAbs = helper.absolutePos(new BlockPos(1, 1, 1));
        if (!SkyExecutor.isSafeStandingSpot(level, safeAbs)) {
            helper.fail("Expected stone+2 air to be safe for afk_nudge");
            return;
        }
        BlockPos lavaFloorRel = new BlockPos(3, 0, 1);
        helper.setBlock(lavaFloorRel, Blocks.LAVA);
        if (SkyExecutor.isSafeStandingSpot(level, helper.absolutePos(new BlockPos(3, 1, 1)))) {
            helper.fail("Expected lava floor to be rejected by afk_nudge");
            return;
        }
        helper.setBlock(new BlockPos(1, 2, 1), Blocks.STONE);
        if (SkyExecutor.isSafeStandingSpot(level, safeAbs)) {
            helper.fail("Expected low ceiling to be rejected by afk_nudge");
            return;
        }

        // 3. Valid Pelmeni & WrittenBook stacks
        ItemStack pelmeni = SkyExecutor.buildPelmeniStack();
        if (!pelmeni.is(Items.COOKED_BEEF) || !pelmeni.getHoverName().getString().contains("Пельмени")) {
            helper.fail("Unexpected pelmeni stack: " + pelmeni);
            return;
        }
        ItemStack book = SkyExecutor.buildGodNoteStack("Dev", "Не тупи с кабелями.");
        if (!book.is(Items.WRITTEN_BOOK) || !WrittenBookItem.makeSureTagIsValid(book.getTag())) {
            helper.fail("Expected valid WrittenBookItem NBT for god_note");
            return;
        }

        // 4. Witness expiry tag cleanup
        Goat witness = EntityType.GOAT.create(level);
        if (witness == null) {
            helper.fail("Failed to create Goat witness");
            return;
        }
        BlockPos wAbs = helper.absolutePos(new BlockPos(4, 1, 4));
        witness.moveTo(wAbs.getX() + 0.5, wAbs.getY(), wAbs.getZ() + 0.5, 0f, 0f);
        witness.getPersistentData().putLong(SkyExecutor.WITNESS_EXPIRY_TAG, level.getGameTime() - 1L);
        level.addFreshEntity(witness);
        SkyExecutor.pruneExpiredWitnesses(level.getServer());
        if (!witness.isRemoved()) {
            helper.fail("Expected expired witness goat to be discarded");
            return;
        }

        // 5. safe_lightning spawns visual-only bolt without fire
        if (!SkyExecutor.SUPPORTED_EFFECTS.contains("safe_lightning")) {
            helper.fail("Expected safe_lightning in SkyExecutor.SUPPORTED_EFFECTS");
            return;
        }
        BlockPos boltPos = helper.absolutePos(new BlockPos(2, 1, 0));
        LightningBolt bolt = SkyExecutor.spawnSafeLightningAt(level, boltPos.getX() + 0.5, boltPos.getY(),
                boltPos.getZ() + 0.5);
        if (bolt == null) {
            helper.fail("Expected non-null visual LightningBolt");
            return;
        }
        bolt.tick();
        if (bolt.getBlocksSetOnFire() != 0 || !level.getBlockState(boltPos).isAir()) {
            helper.fail("Expected safe_lightning to set 0 blocks on fire");
            return;
        }

        helper.succeed();
    }
}
