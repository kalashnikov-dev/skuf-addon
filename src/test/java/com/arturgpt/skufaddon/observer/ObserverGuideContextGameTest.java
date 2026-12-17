package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.core.BlockPos;
import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.network.chat.Component;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.entity.animal.Sheep;
import net.minecraft.world.item.DyeColor;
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

    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void guideContextCapturesSceneBiomeEntityInSightNearbyMobsAndMachines(GameTestHelper helper) {
        FakePlayer player = FakePlayerFactory.get(
                helper.getLevel(),
                new GameProfile(UUID.randomUUID(), "SceneTester"));
        BlockPos playerAbs = helper.absolutePos(new BlockPos(1, 1, 2));
        player.setPos(playerAbs.getX() + 0.5, playerAbs.getY(), playerAbs.getZ() + 0.5);
        player.setYRot(-90.0f);
        player.setXRot(15.0f);
        player.setYHeadRot(-90.0f);

        Sheep sheep = helper.spawnWithNoFreeWill(EntityType.SHEEP, 3, 1, 2);
        sheep.setColor(DyeColor.PINK);

        var cncBlock = ForgeRegistries.BLOCKS.getValue(SkufAddon.id("lv_cnc_machine"));
        if (cncBlock != null) {
            helper.setBlock(new BlockPos(1, 1, 4), cncBlock);
        }

        JsonObject snap = ObserverGuideContext.captureSnapshot(player, "артур смотри");
        if (!snap.has("pos") || !snap.has("biome") || !snap.has("time_of_day") || !snap.has("weather")) {
            helper.fail("Expected pos/biome/time_of_day/weather in scene snapshot, got: " + snap);
            return;
        }
        if (!snap.has("nearby_entities") || snap.getAsJsonArray("nearby_entities").isEmpty()) {
            helper.fail("Expected nearby_entities with spawned sheep, got: " + snap);
            return;
        }
        if (!snap.has("entity_in_sight")) {
            helper.fail("Expected entity_in_sight for sheep ahead of player, got: " + snap);
            return;
        }
        String seen = snap.getAsJsonObject("entity_in_sight").toString().toLowerCase();
        if (!seen.contains("sheep") || !seen.contains("pink")) {
            helper.fail("Expected pink sheep in entity_in_sight, got: " + seen);
            return;
        }
        if (cncBlock != null && (!snap.has("nearby_machines") || snap.getAsJsonArray("nearby_machines").isEmpty())) {
            helper.fail("Expected nearby_machines with skufaddon:lv_cnc_machine, got: " + snap);
            return;
        }

        JsonObject light = ObserverGuideContext.captureSceneTelemetry(player);
        if (!light.has("pos") || !light.has("dimension") || !light.has("biome") ||
                !light.has("time_of_day") || !light.has("weather") || !light.has("entity_in_sight")) {
            helper.fail("Expected lightweight scene telemetry fields, got: " + light);
            return;
        }
        if (light.has("recipes") || light.has("ftb_quests") || light.has("inventory")) {
            helper.fail("Lightweight captureSceneTelemetry must NOT pack heavy recipes/ftb_quests/inventory: " + light);
            return;
        }

        // Far entity 18 blocks away (>12 block old radius, <=24 block new radius) must appear in nearby_entities
        var cow = helper.spawnWithNoFreeWill(EntityType.COW, 19, 1, 2);
        JsonObject lightFar = ObserverGuideContext.captureSceneTelemetry(player);
        String farEntities = lightFar.has("nearby_entities") ?
                lightFar.getAsJsonArray("nearby_entities").toString().toLowerCase() : "";
        if (!farEntities.contains("cow") && !farEntities.contains("корова") || cow.isRemoved()) {
            helper.fail("Expected cow at 18m in nearby_entities (24m radius), got: " + farEntities);
            return;
        }

        // Hotbar with explicit slot numbers (1..9) + selected slot, so voice/chat never guess slots from the picture
        player.getInventory().setItem(2, new ItemStack(Items.SHEARS));
        player.getInventory().setItem(7, new ItemStack(Items.IRON_INGOT, 64));
        player.getInventory().selected = 2;
        JsonObject hot = ObserverGuideContext.captureSceneTelemetry(player);
        if (!hot.has("hotbar") || hot.getAsJsonArray("hotbar").size() != 9 ||
                hot.get("selected_slot").getAsInt() != 3) {
            helper.fail("Expected 9-slot hotbar and selected_slot=3, got: " + hot);
            return;
        }
        JsonObject slot3 = hot.getAsJsonArray("hotbar").get(2).getAsJsonObject();
        JsonObject slot9 = hot.getAsJsonArray("hotbar").get(8).getAsJsonObject();
        if (slot3.get("slot").getAsInt() != 3 || slot3.has("empty") ||
                !slot9.has("empty") || slot9.get("slot").getAsInt() != 9) {
            helper.fail("Hotbar slot 3 must hold shears and slot 9 must be empty, got: " + hot.get("hotbar"));
            return;
        }
        JsonObject slot8 = hot.getAsJsonArray("hotbar").get(7).getAsJsonObject();
        if (slot8.get("count").getAsInt() != 64) {
            helper.fail("Hotbar slot 8 must carry count=64, got: " + slot8);
            return;
        }

        helper.succeed();
    }
}
