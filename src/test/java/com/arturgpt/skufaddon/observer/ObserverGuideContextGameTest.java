package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.core.BlockPos;
import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.network.chat.Component;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.entity.ChestBlockEntity;
import net.minecraftforge.common.util.FakePlayer;
import net.minecraftforge.common.util.FakePlayerFactory;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;
import net.minecraftforge.registries.ForgeRegistries;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.mojang.authlib.GameProfile;

import java.util.UUID;

@PrefixGameTestTemplate(false)
@GameTestHolder(SkufAddon.MOD_ID)
public final class ObserverGuideContextGameTest {

    private ObserverGuideContextGameTest() {}

    /**
     * Verifies SKU-108 server-side snapshot in a real world:
     * 1) Raycasts onto a ChestBlockEntity at eye level.
     * 2) Reads anvil-renamed Stone Pickaxe ("Петухи") with BOTH base item name and custom name + 32 Jungle Logs.
     * 3) Pulls live Vanilla/GTCEu recipes from RecipeManager for held Skufit Ingot.
     */
    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void guideContextReadsChestAnvilPickaxeAndLiveRecipes(GameTestHelper helper) {
        BlockPos chestRel = new BlockPos(3, 2, 2);
        helper.setBlock(chestRel, Blocks.CHEST);

        if (!(helper.getBlockEntity(chestRel) instanceof ChestBlockEntity chest)) {
            helper.fail("Expected ChestBlockEntity at " + chestRel);
            return;
        }
        ItemStack pickaxe = new ItemStack(Items.STONE_PICKAXE);
        pickaxe.setHoverName(Component.literal("Петухи"));
        chest.setItem(0, pickaxe);
        chest.setItem(1, new ItemStack(Items.JUNGLE_LOG, 32));

        FakePlayer player = FakePlayerFactory.get(
                helper.getLevel(),
                new GameProfile(UUID.randomUUID(), "TestArtur"));
        BlockPos playerAbs = helper.absolutePos(new BlockPos(1, 1, 2));
        player.setPos(playerAbs.getX() + 0.5, playerAbs.getY(), playerAbs.getZ() + 0.5);
        // Facing +X (EAST) straight at chest at (3, 2, 2); eye Y is playerY + 1.62 = 2.62
        player.setYRot(-90.0f);
        player.setXRot(0.0f);
        player.setYHeadRot(-90.0f);

        var skufitIngot = ForgeRegistries.ITEMS.getValue(SkufAddon.id("skufit_ingot"));
        if (skufitIngot != null) {
            player.setItemInHand(InteractionHand.MAIN_HAND, new ItemStack(skufitIngot, 4));
        }

        JsonObject snap = ObserverGuideContext.captureSnapshot(player, "? че лежит в сундуке и как крафтить");
        if (!snap.has("looking_at")) {
            helper.fail("Expected looking_at in snapshot, got: " + snap);
            return;
        }
        JsonObject lookingAt = snap.getAsJsonObject("looking_at");
        if (!"minecraft:chest".equals(lookingAt.get("id").getAsString())) {
            helper.fail("Expected looking_at=minecraft:chest, got: " + lookingAt);
            return;
        }
        if (!lookingAt.has("contents")) {
            helper.fail("Expected chest contents in looking_at, got: " + lookingAt);
            return;
        }

        boolean foundPickaxe = false;
        boolean foundLogs = false;
        JsonArray contents = lookingAt.getAsJsonArray("contents");
        for (JsonElement el : contents) {
            JsonObject item = el.getAsJsonObject();
            String name = item.get("name").getAsString();
            int count = item.get("count").getAsInt();
            if (name.contains("Петухи") && (name.contains("Pickaxe") || name.contains("кирка"))) {
                foundPickaxe = true;
            }
            if ((name.contains("Jungle Log") || name.contains("Бревно")) && count == 32) {
                foundLogs = true;
            }
        }
        if (!foundPickaxe || !foundLogs) {
            helper.fail("Missing expected chest items (foundPickaxe=" + foundPickaxe +
                    ", foundLogs=" + foundLogs + ") in: " + contents);
            return;
        }
        if (!snap.has("recipes") || snap.getAsJsonArray("recipes").isEmpty()) {
            helper.fail("Expected live RecipeManager recipes for skufit_ingot, got: " + snap);
            return;
        }

        helper.succeed();
    }
}
