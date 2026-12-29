package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.core.BlockPos;
import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.network.chat.Component;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.effect.MobEffectInstance;
import net.minecraft.world.effect.MobEffects;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.entity.animal.Sheep;
import net.minecraft.world.inventory.ChestMenu;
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

    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void guideContextCapturesPlayerVitalsAndEffects(GameTestHelper helper) {
        FakePlayer player = FakePlayerFactory.get(
                helper.getLevel(),
                new GameProfile(UUID.randomUUID(), "VitalsTester"));
        BlockPos playerAbs = helper.absolutePos(new BlockPos(1, 1, 2));
        player.setPos(playerAbs.getX() + 0.5, playerAbs.getY(), playerAbs.getZ() + 0.5);
        player.setHealth(8.0f);
        player.getFoodData().setFoodLevel(6);
        player.setRemainingFireTicks(100);
        player.addEffect(new MobEffectInstance(MobEffects.POISON, 200, 0));

        JsonObject light = ObserverGuideContext.captureSceneTelemetry(player);
        if (!light.has("vitals")) {
            helper.fail("Expected vitals in scene telemetry, got: " + light);
            return;
        }
        JsonObject vitals = light.getAsJsonObject("vitals");
        if (Math.abs(vitals.get("hp").getAsDouble() - 8.0) > 0.2 ||
                vitals.get("max_hp").getAsDouble() < 19.0 ||
                vitals.get("food").getAsInt() != 6 ||
                !vitals.has("on_fire") || !vitals.get("on_fire").getAsBoolean()) {
            helper.fail("Unexpected vitals payload: " + vitals);
            return;
        }
        String effStr = vitals.has("effects") ? vitals.get("effects").toString().toLowerCase() : "";
        if (!effStr.contains("poison") && !effStr.contains("отрав")) {
            helper.fail("Expected poison effect in vitals.effects, got: " + vitals);
            return;
        }

        helper.succeed();
    }

    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void guideContextCapturesOpenContainerAndGtMachineWithoutHiddenTilt(GameTestHelper helper) {
        BlockPos chestRel = new BlockPos(1, 1, 3);
        helper.setBlock(chestRel, Blocks.CHEST);
        if (!(helper.getBlockEntity(chestRel) instanceof ChestBlockEntity chest)) {
            helper.fail("Expected ChestBlockEntity");
            return;
        }
        chest.setItem(0, new ItemStack(Items.COAL, 12));

        BlockPos cncRel = new BlockPos(3, 2, 2);
        var cncBlock = ForgeRegistries.BLOCKS.getValue(SkufAddon.id("lv_cnc_machine"));
        if (cncBlock != null) {
            helper.setBlock(cncRel, cncBlock);
        }

        FakePlayer player = FakePlayerFactory.get(
                helper.getLevel(),
                new GameProfile(UUID.randomUUID(), "GuiGtTester"));
        BlockPos playerAbs = helper.absolutePos(new BlockPos(1, 1, 2));
        player.setPos(playerAbs.getX() + 0.5, playerAbs.getY(), playerAbs.getZ() + 0.5);
        player.setYRot(-90.0f);
        player.setXRot(0.0f);
        player.setYHeadRot(-90.0f);

        ChestMenu menu = ChestMenu.threeRows(1, player.getInventory(), chest);
        menu.setCarried(new ItemStack(Items.DIAMOND, 2));
        player.containerMenu = menu;

        JsonObject light = ObserverGuideContext.captureSceneTelemetry(player);
        player.containerMenu = player.inventoryMenu;

        if (!light.has("open_container")) {
            helper.fail("Expected open_container in telemetry, got: " + light);
            return;
        }
        JsonObject openCont = light.getAsJsonObject("open_container");
        String contTxt = openCont.toString().toLowerCase();
        if (!openCont.has("carried") || !contTxt.contains("diamond") && !contTxt.contains("алмаз")) {
            helper.fail("Expected carried diamond in open_container, got: " + openCont);
            return;
        }
        if (!openCont.has("slots") || openCont.getAsJsonArray("slots").isEmpty()) {
            helper.fail("Expected non-empty container slots in open_container, got: " + openCont);
            return;
        }

        if (cncBlock != null) {
            if (!light.has("looking_at") || !light.getAsJsonObject("looking_at").has("gt_machine")) {
                helper.fail("Expected looking_at.gt_machine when looking at lv_cnc_machine, got: " + light);
                return;
            }
            JsonObject gt = light.getAsJsonObject("looking_at").getAsJsonObject("gt_machine");
            if (!gt.has("tier") || !gt.has("status")) {
                helper.fail("Expected tier and status in gt_machine, got: " + gt);
                return;
            }
            String gtLower = gt.toString().toLowerCase();
            if (gtLower.contains("hidden_tilt") || gtLower.contains("hiddentilt")) {
                helper.fail("gt_machine must NEVER leak hiddenTilt: " + gt);
                return;
            }
        }

        helper.succeed();
    }

    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void guideQueryDetectsRussianChapterAliases(GameTestHelper helper) {
        if (!ObserverGuideContext.isGuideQuery("че там в стиме")) {
            helper.fail("Expected Russian Steam alias to trigger isGuideQuery");
            return;
        }
        if (!ObserverGuideContext.isGuideQuery("что в грязном дворе")) {
            helper.fail("Expected Russian chapter name alias to trigger isGuideQuery");
            return;
        }
        if (!ObserverGuideContext.isGuideQuery("что по iv тиру")) {
            helper.fail("Expected IV tier to trigger isGuideQuery");
            return;
        }
        for (String q : new String[] {
                "артур как получить дым от пыхчения?",
                "как его скрафтить артур",
                "как это добыть",
                "как это сварить",
                ServerVisionAssembler.HOVER_ASK_CAPTION
        }) {
            if (!ObserverGuideContext.isGuideQuery(q)) {
                helper.fail("Expected isGuideQuery=true for '" + q + "'");
                return;
            }
        }
        helper.succeed();
    }

    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void guideContextMatchesRussianQueriesOnDedicatedServer(GameTestHelper helper) {
        FakePlayer player = FakePlayerFactory.get(
                helper.getLevel(),
                new GameProfile(UUID.randomUUID(), "RuSearchTester"));
        BlockPos playerAbs = helper.absolutePos(new BlockPos(1, 1, 2));
        player.setPos(playerAbs.getX() + 0.5, playerAbs.getY(), playerAbs.getZ() + 0.5);
        // Empty hands looking straight up at air
        player.setXRot(-90.0f);

        assertRussianRecipeHit(helper, player, "как сделать честную сталь?", "honest steel", "честная сталь");
        assertRussianRecipeHit(helper, player, "как получить прах нормиса?", "normie", "прах нормиса");
        assertRussianRecipeHit(helper, player, "как сделать скуфит?", "skufit", "скуфит");
        helper.succeed();
    }

    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void guideContextMatchesGtFluidsAndIncludesProgrammedCircuit(GameTestHelper helper) {
        FakePlayer player = FakePlayerFactory.get(
                helper.getLevel(),
                new GameProfile(UUID.randomUUID(), "FluidCircuitTester"));
        BlockPos playerAbs = helper.absolutePos(new BlockPos(1, 1, 2));
        player.setPos(playerAbs.getX() + 0.5, playerAbs.getY(), playerAbs.getZ() + 0.5);
        player.setXRot(-90.0f);

        assertGtOutputFluidHit(helper, player, "как сварить жижняк?", "jizhnyak", "жижняк", null);
        assertGtOutputFluidHit(helper, player, "как получить дым от пыхчения?", "puff smoke", "дым от пыхчения",
                "(c5)");
        assertGtOutputFluidHit(helper, player, "как получить пот?", "sweat", "пот", null);
        helper.succeed();
    }

    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void guideContextPrioritizesOutputRecipesOverInputUses(GameTestHelper helper) {
        FakePlayer player = FakePlayerFactory.get(
                helper.getLevel(),
                new GameProfile(UUID.randomUUID(), "OutputPrioTester"));
        BlockPos playerAbs = helper.absolutePos(new BlockPos(1, 1, 2));
        player.setPos(playerAbs.getX() + 0.5, playerAbs.getY(), playerAbs.getZ() + 0.5);
        player.setXRot(-90.0f);

        var pokhuit = ForgeRegistries.ITEMS.getValue(SkufAddon.id("pokhuit_ingot"));
        if (pokhuit != null) {
            player.setItemInHand(InteractionHand.MAIN_HAND, new ItemStack(pokhuit, 1));
            assertFirstRecipeProduces(helper, player, "как скрафтить похуит?", "pokhuit", "похуит");
        }
        var honestSteel = ForgeRegistries.ITEMS.getValue(SkufAddon.id("honest_steel_ingot"));
        if (honestSteel != null) {
            player.setItemInHand(InteractionHand.MAIN_HAND, new ItemStack(honestSteel, 1));
            assertFirstRecipeProduces(helper, player, "как скрафтить честную сталь?", "honest steel", "честная сталь");
        }
        helper.succeed();
    }

    private static void assertFirstRecipeProduces(
                                                  GameTestHelper helper,
                                                  FakePlayer player,
                                                  String query,
                                                  String enNeedle,
                                                  String ruNeedle) {
        JsonObject snap = ObserverGuideContext.captureSnapshot(player, query);
        if (!snap.has("recipes") || snap.getAsJsonArray("recipes").isEmpty()) {
            helper.fail("Expected non-empty recipes for '" + query + "', got: " + snap);
            return;
        }
        JsonArray recipes = snap.getAsJsonArray("recipes");
        if (recipes.size() > 6) {
            helper.fail("Expected <= 6 recipes, got " + recipes.size() + ": " + recipes);
            return;
        }
        JsonObject first = recipes.get(0).getAsJsonObject();
        String firstOuts = first.has("outputs") ?
                first.getAsJsonArray("outputs").toString().toLowerCase(java.util.Locale.ROOT) : "";
        if (!firstOuts.contains(enNeedle) && !firstOuts.contains(ruNeedle)) {
            helper.fail("Expected FIRST recipe for '" + query + "' to produce '" + enNeedle + "/" + ruNeedle +
                    "', got first=" + first + " all=" + recipes);
        }
    }

    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void guideContextUsesClientGuiHoveredItemAndFluidForRecipes(GameTestHelper helper) {
        FakePlayer player = FakePlayerFactory.get(
                helper.getLevel(),
                new GameProfile(UUID.randomUUID(), "GuiHoverTester"));
        BlockPos playerAbs = helper.absolutePos(new BlockPos(1, 1, 2));
        player.setPos(playerAbs.getX() + 0.5, playerAbs.getY(), playerAbs.getZ() + 0.5);
        player.setXRot(-90.0f);

        // Case A: JEI hovered item
        JsonObject jeiItemGui = new JsonObject();
        JsonObject jeiItem = new JsonObject();
        JsonObject hovItem = new JsonObject();
        hovItem.addProperty("id", "skufaddon:pravilnaya_vesh");
        hovItem.addProperty("name", "Правильная Вещь");
        jeiItem.add("hovered_ingredient", hovItem);
        jeiItemGui.add("jei", jeiItem);

        JsonObject snapA = ObserverGuideContext.captureSnapshot(player, "как это скрафтить?", jeiItemGui);
        if (!snapA.has("client_gui")) {
            helper.fail("Expected client_gui attached to snapshot, got: " + snapA);
            return;
        }
        assertAnyRecipeProduces(helper, snapA, "jei item hover", "correct thing", "правильная");

        // Case B: JEI hovered fluid
        JsonObject jeiFluidGui = new JsonObject();
        JsonObject jeiFluid = new JsonObject();
        JsonObject hovFluid = new JsonObject();
        hovFluid.addProperty("id", "skufaddon:jizhnyak");
        hovFluid.addProperty("name", "Жижняк");
        hovFluid.addProperty("kind", "fluid");
        jeiFluid.add("hovered_ingredient", hovFluid);
        jeiFluidGui.add("jei", jeiFluid);

        JsonObject snapB = ObserverGuideContext.captureSnapshot(player, "как это сварить?", jeiFluidGui);
        assertAnyRecipeProduces(helper, snapB, "jei fluid hover", "jizhnyak", "жижняк");

        // Case C: Container hovered_slot
        JsonObject slotGui = new JsonObject();
        JsonObject hovSlot = new JsonObject();
        hovSlot.addProperty("id", "skufaddon:dodik_circuit_1");
        hovSlot.addProperty("name", "Плата Додика I (LV)");
        slotGui.add("hovered_slot", hovSlot);

        JsonObject snapC = ObserverGuideContext.captureSnapshot(player, "как это скрафтить?", slotGui);
        assertAnyRecipeProduces(helper, snapC, "hovered_slot", "dodik", "додика");

        // Case D: EMI hovered item and fluid
        JsonObject emiItemGui = new JsonObject();
        JsonObject emiItem = new JsonObject();
        JsonObject emiHovItem = new JsonObject();
        emiHovItem.addProperty("id", "skufaddon:pravilnaya_vesh");
        emiHovItem.addProperty("name", "Правильная Вещь");
        emiItem.add("hovered_ingredient", emiHovItem);
        emiItemGui.add("emi", emiItem);
        JsonObject snapD1 = ObserverGuideContext.captureSnapshot(player, "как это скрафтить?", emiItemGui);
        assertAnyRecipeProduces(helper, snapD1, "emi item hover", "correct thing", "правильная");

        JsonObject emiFluidGui = new JsonObject();
        JsonObject emiFluid = new JsonObject();
        JsonObject emiHovFluid = new JsonObject();
        emiHovFluid.addProperty("id", "skufaddon:jizhnyak");
        emiHovFluid.addProperty("name", "Жижняк");
        emiHovFluid.addProperty("kind", "fluid");
        emiFluid.add("hovered_ingredient", emiHovFluid);
        emiFluidGui.add("emi", emiFluid);
        JsonObject snapD2 = ObserverGuideContext.captureSnapshot(player, "как это сварить?", emiFluidGui);
        assertAnyRecipeProduces(helper, snapD2, "emi fluid hover", "jizhnyak", "жижняк");

        helper.succeed();
    }

    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void guideContextExplicitQueryAndJeiHoverBeatPassiveLookingAtSand(GameTestHelper helper) {
        BlockPos sandRel = new BlockPos(3, 2, 2);
        helper.setBlock(sandRel, Blocks.SAND);

        FakePlayer player = FakePlayerFactory.get(
                helper.getLevel(),
                new GameProfile(UUID.randomUUID(), "SandHijackTester"));
        BlockPos playerAbs = helper.absolutePos(new BlockPos(1, 1, 2));
        player.setPos(playerAbs.getX() + 0.5, playerAbs.getY(), playerAbs.getZ() + 0.5);
        player.setYRot(-90.0f);
        player.setXRot(0.0f);
        player.setYHeadRot(-90.0f);
        player.setItemInHand(InteractionHand.MAIN_HAND, new ItemStack(Items.STONE_PICKAXE, 1));

        // Case 1: explicit fluid query beats passive looking_at Sand + held Stone Pickaxe
        assertFirstRecipeProduces(helper, player, "как сварить жижняк?", "jizhnyak", "жижняк");

        // Case 2: explicit puff smoke query beats passive looking_at Sand + held Stone Pickaxe
        assertGtOutputFluidHit(helper, player, "как получить дым от пыхчения?", "puff smoke", "дым от пыхчения",
                "(c5)");

        // Case 3: JEI hover beats passive looking_at Sand + held Stone Pickaxe on deictic query
        JsonObject jeiFluidGui = new JsonObject();
        JsonObject jeiFluid = new JsonObject();
        JsonObject hovFluid = new JsonObject();
        hovFluid.addProperty("id", "skufaddon:jizhnyak");
        hovFluid.addProperty("name", "Жижняк");
        hovFluid.addProperty("kind", "fluid");
        jeiFluid.add("hovered_ingredient", hovFluid);
        jeiFluidGui.add("jei", jeiFluid);

        JsonObject snapJei = ObserverGuideContext.captureSnapshot(player, "как это сварить?", jeiFluidGui);
        if (!snapJei.has("recipes") || snapJei.getAsJsonArray("recipes").isEmpty()) {
            helper.fail("Expected non-empty recipes for JEI hover over Sand, got: " + snapJei);
            return;
        }
        JsonObject first = snapJei.getAsJsonArray("recipes").get(0).getAsJsonObject();
        String firstOuts = first.has("outputs") ?
                first.getAsJsonArray("outputs").toString().toLowerCase(java.util.Locale.ROOT) : "";
        if (!firstOuts.contains("jizhnyak") && !firstOuts.contains("жижняк")) {
            helper.fail("Expected FIRST recipe for JEI fluid hover over Sand to produce jizhnyak, got: " + first);
            return;
        }

        helper.succeed();
    }

    private static void assertAnyRecipeProduces(
                                                GameTestHelper helper,
                                                JsonObject snap,
                                                String label,
                                                String enNeedle,
                                                String ruNeedle) {
        if (!snap.has("recipes") || snap.getAsJsonArray("recipes").isEmpty()) {
            helper.fail("Expected non-empty recipes for " + label + ", got: " + snap);
            return;
        }
        JsonArray recipes = snap.getAsJsonArray("recipes");
        for (JsonElement el : recipes) {
            JsonObject rec = el.getAsJsonObject();
            String outs = rec.has("outputs") ?
                    rec.getAsJsonArray("outputs").toString().toLowerCase(java.util.Locale.ROOT) : "";
            if (outs.contains(enNeedle) || outs.contains(ruNeedle)) {
                return;
            }
        }
        helper.fail("Expected recipe producing '" + enNeedle + "/" + ruNeedle + "' for " + label + ", got: " +
                recipes);
    }

    private static void assertGtOutputFluidHit(
                                               GameTestHelper helper,
                                               FakePlayer player,
                                               String query,
                                               String enNeedle,
                                               String ruNeedle,
                                               String requiredInputNeedle) {
        JsonObject snap = ObserverGuideContext.captureSnapshot(player, query);
        if (!snap.has("recipes") || snap.getAsJsonArray("recipes").isEmpty()) {
            helper.fail("Expected non-empty recipes for fluid query '" + query + "', got: " + snap);
            return;
        }
        JsonArray recipes = snap.getAsJsonArray("recipes");
        for (JsonElement el : recipes) {
            JsonObject rec = el.getAsJsonObject();
            String outs = rec.has("outputs") ?
                    rec.getAsJsonArray("outputs").toString().toLowerCase(java.util.Locale.ROOT) : "";
            String ins = rec.has("inputs") ?
                    rec.getAsJsonArray("inputs").toString().toLowerCase(java.util.Locale.ROOT) : "";
            if ((outs.contains(enNeedle) || outs.contains(ruNeedle)) &&
                    (requiredInputNeedle == null ||
                            ins.contains(requiredInputNeedle.toLowerCase(java.util.Locale.ROOT)))) {
                return;
            }
        }
        helper.fail("No GT recipe matched query '" + query + "' with output '" + enNeedle + "/" + ruNeedle + "'" +
                (requiredInputNeedle != null ? " and input '" + requiredInputNeedle + "'" : "") +
                ", got: " + recipes);
    }

    private static void assertRussianRecipeHit(
                                               GameTestHelper helper,
                                               FakePlayer player,
                                               String query,
                                               String enNeedle,
                                               String ruNeedle) {
        JsonObject snap = ObserverGuideContext.captureSnapshot(player, query);
        if (!snap.has("recipes") || snap.getAsJsonArray("recipes").isEmpty()) {
            helper.fail("Expected non-empty recipes for RU query '" + query + "', got: " + snap);
            return;
        }
        String lower = snap.getAsJsonArray("recipes").toString().toLowerCase(java.util.Locale.ROOT);
        if (!lower.contains(enNeedle) && !lower.contains(ruNeedle)) {
            helper.fail("Expected recipes for '" + query + "' to contain '" + enNeedle + "' or '" + ruNeedle +
                    "', got: " + snap.getAsJsonArray("recipes"));
        }
    }

    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void smartSkipDecidesDataOnlyVsScreenshot(GameTestHelper helper) {
        JsonObject knownGui = new JsonObject();
        knownGui.addProperty("screen_open", true);
        knownGui.addProperty("known_gui", true);

        JsonObject unknownGui = new JsonObject();
        unknownGui.addProperty("screen_open", true);
        unknownGui.addProperty("known_gui", false);

        // Visual / build / explicit screenshot / unknown mod GUI -> SCREENSHOT_AND_DATA
        assertMode(helper, "артур зацени мою базу", null, false, ServerVisionAssembler.VisionMode.SCREENSHOT_AND_DATA);
        assertMode(helper, "посмотри какой дом построил", null, false,
                ServerVisionAssembler.VisionMode.SCREENSHOT_AND_DATA);
        assertMode(helper, "сделай скрин", null, false, ServerVisionAssembler.VisionMode.SCREENSHOT_AND_DATA);
        assertMode(helper, "артур зацени", null, false, ServerVisionAssembler.VisionMode.SCREENSHOT_AND_DATA);
        assertMode(helper, "артур посмотри почему не крафтится", unknownGui, false,
                ServerVisionAssembler.VisionMode.SCREENSHOT_AND_DATA);
        assertMode(helper, "артур что в третьем слоте", knownGui, true,
                ServerVisionAssembler.VisionMode.SCREENSHOT_AND_DATA);

        // Slot / hotbar / machine / camera / known GUI -> DATA_ONLY (Smart-Skip)
        assertMode(helper, "артур посмотри что у меня в третьем слоте", null, false,
                ServerVisionAssembler.VisionMode.DATA_ONLY);
        assertMode(helper, "глянь почему станок не работает", knownGui, false,
                ServerVisionAssembler.VisionMode.DATA_ONLY);
        assertMode(helper, "артур от какого лица ты меня видишь", null, false,
                ServerVisionAssembler.VisionMode.DATA_ONLY);

        // JEI recipe screen open -> MUST NOT Smart-Skip (no full recipe layout in client_gui text)
        JsonObject jeiRecipeGui = new JsonObject();
        jeiRecipeGui.addProperty("screen_open", true);
        jeiRecipeGui.addProperty("known_gui", true);
        JsonObject jeiOpenObj = new JsonObject();
        jeiOpenObj.addProperty("recipe_screen_open", true);
        jeiRecipeGui.add("jei", jeiOpenObj);
        assertMode(helper, "глянь что тут за рецепт", jeiRecipeGui, false,
                ServerVisionAssembler.VisionMode.SCREENSHOT_AND_DATA);
        assertMode(helper, "посмотри на экран", jeiRecipeGui, false,
                ServerVisionAssembler.VisionMode.SCREENSHOT_AND_DATA);

        // EMI recipe screen open -> MUST NOT Smart-Skip
        JsonObject emiRecipeGui = new JsonObject();
        emiRecipeGui.addProperty("screen_open", true);
        emiRecipeGui.addProperty("known_gui", true);
        JsonObject emiOpenObj = new JsonObject();
        emiOpenObj.addProperty("recipe_screen_open", true);
        emiRecipeGui.add("emi", emiOpenObj);
        assertMode(helper, "глянь что тут за рецепт", emiRecipeGui, false,
                ServerVisionAssembler.VisionMode.SCREENSHOT_AND_DATA);

        // Normal known GUI with JEI sidebar hover (recipe screen NOT open) -> keep DATA_ONLY
        JsonObject machineWithJeiSidebar = new JsonObject();
        machineWithJeiSidebar.addProperty("screen_open", true);
        machineWithJeiSidebar.addProperty("known_gui", true);
        JsonObject jeiSideObj = new JsonObject();
        JsonObject jeiSideHov = new JsonObject();
        jeiSideHov.addProperty("id", "skufaddon:skufit_ingot");
        jeiSideHov.addProperty("name", "Скуфитовый Слиток");
        jeiSideObj.add("hovered_ingredient", jeiSideHov);
        machineWithJeiSidebar.add("jei", jeiSideObj);
        assertMode(helper, "глянь почему станок не работает", machineWithJeiSidebar, false,
                ServerVisionAssembler.VisionMode.DATA_ONLY);

        // On-demand client GUI telemetry gate (0ms on plain banter)
        if (ServerVisionAssembler.shouldRequestClientGuiTelemetry("привет артур", false)) {
            helper.fail("Plain banter without open container must NOT trigger client GUI packet");
            return;
        }
        if (!ServerVisionAssembler.shouldRequestClientGuiTelemetry("привет артур", true)) {
            helper.fail("Open container MUST trigger client GUI telemetry");
            return;
        }
        if (!ServerVisionAssembler.shouldRequestClientGuiTelemetry("артур от какого лица ты меня видишь", false)) {
            helper.fail("Camera question MUST trigger client GUI telemetry");
            return;
        }
        if (!ServerVisionAssembler.shouldRequestClientGuiTelemetry("артур что это за блок", false)) {
            helper.fail("Guide/block question MUST trigger client GUI telemetry");
            return;
        }

        helper.succeed();
    }

    private static void assertMode(
                                   GameTestHelper helper,
                                   String msg,
                                   JsonObject clientGui,
                                   boolean explicitManual,
                                   ServerVisionAssembler.VisionMode expected) {
        ServerVisionAssembler.VisionMode actual = ServerVisionAssembler.decideVisionMode(msg, clientGui,
                explicitManual);
        if (actual != expected) {
            helper.fail("VisionMode mismatch for '" + msg + "' (manual=" + explicitManual + "): expected " +
                    expected + ", got " + actual);
        }
    }
}
