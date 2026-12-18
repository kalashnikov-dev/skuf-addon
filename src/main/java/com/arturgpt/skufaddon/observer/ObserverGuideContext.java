package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.common.machine.singleblock.tilt.SkufTiltRecipeLogic;

import com.gregtechceu.gtceu.api.GTValues;
import com.gregtechceu.gtceu.api.blockentity.MetaMachineBlockEntity;
import com.gregtechceu.gtceu.api.capability.forge.GTCapability;
import com.gregtechceu.gtceu.api.capability.recipe.FluidRecipeCapability;
import com.gregtechceu.gtceu.api.capability.recipe.ItemRecipeCapability;
import com.gregtechceu.gtceu.api.machine.MetaMachine;
import com.gregtechceu.gtceu.api.machine.TieredEnergyMachine;
import com.gregtechceu.gtceu.api.machine.feature.IRecipeLogicMachine;
import com.gregtechceu.gtceu.api.machine.feature.ITieredMachine;
import com.gregtechceu.gtceu.api.machine.multiblock.MultiblockControllerMachine;
import com.gregtechceu.gtceu.api.machine.trait.RecipeLogic;
import com.gregtechceu.gtceu.api.recipe.GTRecipe;
import com.gregtechceu.gtceu.api.recipe.RecipeHelper;
import com.gregtechceu.gtceu.api.recipe.content.Content;
import com.gregtechceu.gtceu.api.recipe.ingredient.FluidIngredient;
import com.gregtechceu.gtceu.api.recipe.ingredient.SizedIngredient;

import com.lowdragmc.lowdraglib.gui.modular.ModularUI;
import com.lowdragmc.lowdraglib.gui.modular.ModularUIContainer;

import net.minecraft.core.BlockPos;
import net.minecraft.core.RegistryAccess;
import net.minecraft.network.chat.Component;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.stats.Stats;
import net.minecraft.world.Container;
import net.minecraft.world.effect.MobEffectInstance;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.entity.animal.Sheep;
import net.minecraft.world.entity.projectile.ProjectileUtil;
import net.minecraft.world.inventory.AbstractContainerMenu;
import net.minecraft.world.inventory.Slot;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.crafting.AbstractCookingRecipe;
import net.minecraft.world.item.crafting.CraftingRecipe;
import net.minecraft.world.item.crafting.Ingredient;
import net.minecraft.world.item.crafting.Recipe;
import net.minecraft.world.level.ClipContext;
import net.minecraft.world.level.block.ChestBlock;
import net.minecraft.world.level.block.entity.BlockEntity;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.level.chunk.LevelChunk;
import net.minecraft.world.phys.AABB;
import net.minecraft.world.phys.BlockHitResult;
import net.minecraft.world.phys.EntityHitResult;
import net.minecraft.world.phys.HitResult;
import net.minecraft.world.phys.Vec3;
import net.minecraftforge.common.Tags;
import net.minecraftforge.common.capabilities.ForgeCapabilities;
import net.minecraftforge.fluids.FluidStack;
import net.minecraftforge.fluids.capability.IFluidHandler;
import net.minecraftforge.fml.ModList;
import net.minecraftforge.items.IItemHandler;
import net.minecraftforge.registries.ForgeRegistries;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Серверный сборщик живого игрового контекста для режима гида «Бога А» (SKU-108).
 *
 * Вызывается строго на Server thread в момент вопроса игрока (или префикса '?').
 * Не использует клиентские классы — безопасно работает на dedicated server.
 */
public final class ObserverGuideContext {

    private static final double LOOK_DISTANCE = 6.0;
    private static final int MAX_INVENTORY_ITEMS = 20;
    private static final int MAX_CONTAINER_ITEMS = 10;
    private static final int MAX_RECIPES = 6;

    private static final Pattern GUIDE_QUERY_PATTERN = Pattern.compile(
            "(?:\\?" +
                    "|\\b(?:как\\s+(?:скрафт|сделат|открыт|поставит|добыт|найти|варит|подключ|работает|пользоват|включ|убрат)" +
                    "|куда\\s+(?:нажат|идти|тыкат|деват|суват)" +
                    "|где\\s+(?:копат|найти|взят|искат|квест|рецепт|руда)" +
                    "|что\\s+(?:это|делат|дальше|нужно|такое|тут)" +
                    "|че\\s+(?:делат|тут|с\\s+этим|с\\s+этой|дальше|за\\s+блок|за\\s+штук)" +
                    "|в\\s+сундук\\w*|зачем\\s+нуж|из\\s+чего|рецепт|крафт|квест\\w*|прогресс\\w*|глав[аыеу]?|тир[аы]?" +
                    "|скуфит\\w*|похуит\\w*|жижняк\\w*|нормис|честн\\w*\\s+стал|чпу|jei|emi|грегтех|gtceu|вольтаж|напряжен" +
                    "|помоги\\b|steam\\b|стим\\w*|паров\\w*|грязн\\w*\\s+двор\\w*|lv\\b|mv\\b|hv\\b|ev\\b|iv\\b|luv\\b|zpm\\b|uhv\\b))",
            Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE | Pattern.UNICODE_CHARACTER_CLASS);

    private static final Pattern WORD_PATTERN = Pattern.compile("[A-Za-zА-ЯЁа-яё0-9_]{4,}");

    private static final Set<String> QUERY_STOP_WORDS = Set.of(
            "как", "что", "где", "куда", "этим", "этой", "делать", "сделать", "скрафтить",
            "открыть", "нажать", "найти", "копать", "квест", "квесты", "рецепт", "крафт",
            "дальше", "нужно", "такое", "помоги", "вообще", "ваще", "штукой", "штуку");

    private ObserverGuideContext() {}

    /** Быстрый фильтр: собираем тяжёлый снимок только для вопросов и команд с '?'. */
    public static boolean isGuideQuery(String message) {
        if (message == null || message.isBlank()) {
            return false;
        }
        return GUIDE_QUERY_PATTERN.matcher(message.trim()).find();
    }

    /** Собирает компактный JSON-снимок состояния игрока, рецептов и прогресса FTB Quests. */
    public static JsonObject captureSnapshot(ServerPlayer player, String message) {
        JsonObject snap = new JsonObject();
        Set<String> focusIds = new HashSet<>();
        Set<String> focusTokens = extractQueryTokens(message);

        // 1. Руки игрока
        ItemStack main = player.getMainHandItem();
        if (!main.isEmpty()) {
            JsonObject held = describeItem(main);
            snap.add("held_item", held);
            addFocus(focusIds, focusTokens, held);
        }
        ItemStack off = player.getOffhandItem();
        if (!off.isEmpty()) {
            snap.add("offhand_item", describeItem(off));
        }

        // 2. Блок под прицелом (raycast 5 блоков) + содержимое сундука/машины через IItemHandler
        JsonObject lookingAt = captureLookingAt(player, true);
        if (lookingAt != null) {
            snap.add("looking_at", lookingAt);
            addFocus(focusIds, focusTokens, lookingAt);
        }

        // 3. Сжатый инвентарь игрока (агрегация по предметам, топ-20)
        JsonArray inv = captureAggregatedInventory(player);
        if (inv.size() > 0) {
            snap.add("inventory", inv);
        }

        // 4. Окружение игрока: позиция, биом, время суток, погода, моб под прицелом, ближайшие мобы и машины
        appendSceneTelemetry(player, snap);

        // 5. Живые рецепты из server.getRecipeManager() (Vanilla + GTCEu GTRecipe)
        MinecraftServer server = player.getServer();
        if (server != null && (!focusIds.isEmpty() || !focusTokens.isEmpty())) {
            JsonArray recipes = lookupMatchingRecipes(server, focusIds, focusTokens);
            if (recipes.size() > 0) {
                snap.add("recipes", recipes);
            }
        }

        // 6. Soft-интеграция с FTB Quests (только если мод загружен)
        if (ModList.get().isLoaded("ftbquests")) {
            JsonObject ftb = FtbQuestsBridge.captureProgress(player);
            if (ftb != null) {
                snap.add("ftb_quests", ftb);
            }
        }

        return snap;
    }

    /** Лёгкая live-телеметрия сцены для каждого чата (без рецептов, инвентаря и FTB Quests). */
    public static JsonObject captureSceneTelemetry(ServerPlayer player) {
        JsonObject snap = new JsonObject();
        JsonObject lookingAt = captureLookingAt(player, false);
        if (lookingAt != null) {
            snap.add("looking_at", lookingAt);
        }
        appendSceneTelemetry(player, snap);
        return snap;
    }

    private static void appendSceneTelemetry(ServerPlayer player, JsonObject snap) {
        ItemStack mainHand = player.getMainHandItem();
        if (!mainHand.isEmpty() && !snap.has("held_item")) {
            snap.add("held_item", describeItem(mainHand));
        }
        try {
            int ticksSinceRest = player.getStats().getValue(Stats.CUSTOM.get(Stats.TIME_SINCE_REST));
            long daysSinceRest = ticksSinceRest / 24_000L;
            if (daysSinceRest >= 1L) {
                snap.addProperty("days_since_rest", daysSinceRest);
            }
        } catch (Throwable ignored) {}

        JsonArray hotbar = new JsonArray();
        for (int i = 0; i < 9; i++) {
            ItemStack st = player.getInventory().getItem(i);
            JsonObject slot = new JsonObject();
            slot.addProperty("slot", i + 1);
            if (st.isEmpty()) {
                slot.addProperty("empty", true);
            } else {
                slot.addProperty("name", formatStackLabel(st));
                slot.addProperty("count", st.getCount());
            }
            hotbar.add(slot);
        }
        snap.add("hotbar", hotbar);
        snap.addProperty("selected_slot", player.getInventory().selected + 1);

        BlockPos pPos = player.blockPosition();
        snap.addProperty("dimension", player.level().dimension().location().toString());
        snap.addProperty("y", pPos.getY());
        JsonArray posArr = new JsonArray();
        posArr.add(pPos.getX());
        posArr.add(pPos.getY());
        posArr.add(pPos.getZ());
        snap.add("pos", posArr);
        player.level().getBiome(pPos).unwrapKey().ifPresent(
                key -> snap.addProperty("biome", key.location().toString()));
        snap.addProperty("time_of_day", classifyTimeOfDay(player.level().getDayTime()));
        snap.addProperty("weather",
                player.level().isThundering() ? "thunder" : (player.level().isRaining() ? "rain" : "clear"));
        boolean skyVisible = player.level().canSeeSky(pPos);
        int lightLevel = player.level().getMaxLocalRawBrightness(pPos);
        snap.addProperty("sky_visible", skyVisible);
        snap.addProperty("light_level", lightLevel);

        JsonObject seenEntity = captureEntityInSight(player, 8.0);
        if (seenEntity != null) {
            snap.add("entity_in_sight", seenEntity);
        }
        JsonArray nearbyEntities = captureNearbyEntities(player, 24.0, 16);
        if (nearbyEntities.size() > 0) {
            snap.add("nearby_entities", nearbyEntities);
        }
        JsonArray nearbyMachines = captureNearbyMachines(player, 10, 8);
        if (nearbyMachines.size() > 0) {
            snap.add("nearby_machines", nearbyMachines);
        }
        boolean inCave = !skyVisible && pPos.getY() < 56 && nearbyMachines.size() == 0;
        snap.addProperty("in_cave", inCave);

        JsonObject vitals = captureVitals(player);
        if (vitals != null) {
            snap.add("vitals", vitals);
        }
        JsonObject openContainer = captureOpenContainer(player);
        if (openContainer != null) {
            snap.add("open_container", openContainer);
        }
    }

    private static JsonObject captureVitals(ServerPlayer player) {
        try {
            JsonObject vit = new JsonObject();
            vit.addProperty("hp", Math.round(player.getHealth() * 10.0) / 10.0);
            vit.addProperty("max_hp", Math.round(player.getMaxHealth() * 10.0) / 10.0);
            vit.addProperty("food", player.getFoodData().getFoodLevel());
            vit.addProperty("armor", player.getArmorValue());
            if (player.isOnFire()) {
                vit.addProperty("on_fire", true);
            }
            if (player.isInLava()) {
                vit.addProperty("in_lava", true);
            }
            if (player.isUnderWater()) {
                vit.addProperty("underwater", true);
            }
            if (player.isPassenger()) {
                vit.addProperty("riding", true);
            }
            if (player.isCrouching()) {
                vit.addProperty("crouching", true);
            }
            JsonArray effs = new JsonArray();
            for (MobEffectInstance inst : player.getActiveEffects()) {
                if (effs.size() >= 6) {
                    break;
                }
                JsonObject eObj = new JsonObject();
                eObj.addProperty("name", inst.getEffect().getDisplayName().getString());
                eObj.addProperty("sec", Math.max(0, inst.getDuration() / 20));
                effs.add(eObj);
            }
            if (effs.size() > 0) {
                vit.add("effects", effs);
            }
            return vit;
        } catch (Throwable t) {
            SkufAddon.LOGGER.debug("[Observer] vitals capture skipped: {}", t.toString());
            return null;
        }
    }

    private static JsonObject captureOpenContainer(ServerPlayer player) {
        try {
            AbstractContainerMenu menu = player.containerMenu;
            if (menu == null || menu == player.inventoryMenu) {
                return null;
            }
            JsonObject obj = new JsonObject();
            try {
                ResourceLocation menuKey = ForgeRegistries.MENU_TYPES.getKey(menu.getType());
                if (menuKey != null) {
                    obj.addProperty("menu_type", menuKey.toString());
                }
            } catch (Throwable ignored) {
                obj.addProperty("menu_type", menu.getClass().getSimpleName());
            }

            ItemStack carried = menu.getCarried();
            if (!carried.isEmpty()) {
                obj.add("carried", describeItem(carried));
            }

            JsonArray slots = new JsonArray();
            var playerInv = player.getInventory();
            int limit = Math.min(menu.slots.size(), 96);
            for (int i = 0; i < limit && slots.size() < 18; i++) {
                Slot slot = menu.slots.get(i);
                if (slot == null || slot.container == playerInv || !slot.hasItem()) {
                    continue;
                }
                ItemStack st = slot.getItem();
                JsonObject sObj = new JsonObject();
                sObj.addProperty("slot", i);
                sObj.addProperty("name", formatStackLabel(st));
                sObj.addProperty("count", st.getCount());
                slots.add(sObj);
            }
            if (slots.size() > 0) {
                obj.add("slots", slots);
            }

            if (menu instanceof ModularUIContainer mui) {
                ModularUI ui = mui.getModularUI();
                if (ui != null && ui.holder instanceof MetaMachine machine) {
                    JsonObject gt = captureGtMachineState(machine);
                    if (gt != null) {
                        obj.add("gt_machine", gt);
                    }
                }
            }
            return obj;
        } catch (Throwable t) {
            SkufAddon.LOGGER.debug("[Observer] open_container capture skipped: {}", t.toString());
            return null;
        }
    }

    private static JsonObject captureGtMachineState(MetaMachine machine) {
        if (machine == null) {
            return null;
        }
        try {
            JsonObject obj = new JsonObject();
            BlockState bs = machine.getBlockState();
            if (bs != null) {
                obj.addProperty("name", bs.getBlock().getName().getString());
            }
            if (machine instanceof ITieredMachine tiered) {
                int tier = tiered.getTier();
                String tierName = (tier >= 0 && tier < GTValues.VN.length) ? GTValues.VN[tier] : ("T" + tier);
                obj.addProperty("tier", tierName);
            }
            if (machine instanceof MultiblockControllerMachine multi) {
                obj.addProperty("is_formed", multi.isFormed());
            }
            if (machine instanceof IRecipeLogicMachine rlm) {
                RecipeLogic logic = rlm.getRecipeLogic();
                if (logic != null) {
                    RecipeLogic.Status status = logic.getStatus();
                    obj.addProperty("status", status != null ? status.name() : "UNKNOWN");
                    if (status == RecipeLogic.Status.WAITING) {
                        Component waiting = logic.getWaitingReason();
                        if (waiting != null && !waiting.getString().isBlank()) {
                            obj.addProperty("waiting_reason", waiting.getString());
                        }
                    }
                    if (status == RecipeLogic.Status.WORKING) {
                        obj.addProperty("progress_pct", (int) Math.round(logic.getProgressPercent() * 100.0));
                    }
                    GTRecipe lastRecipe = logic.getLastRecipe();
                    if (lastRecipe != null && lastRecipe.recipeType != null &&
                            lastRecipe.recipeType.registryName != null) {
                        List<ItemStack> outs = extractGtItems(lastRecipe.getOutputContents(ItemRecipeCapability.CAP));
                        List<String> outFluids = extractGtFluids(
                                lastRecipe.getOutputContents(FluidRecipeCapability.CAP));
                        String recipeDesc = !outs.isEmpty() ? formatStackLabel(outs.get(0)) :
                                (!outFluids.isEmpty() ? outFluids.get(0) :
                                        lastRecipe.recipeType.registryName.getPath());
                        obj.addProperty("recipe", recipeDesc);
                    }
                    // Strictly expose ONLY facade tilt (never hiddenTilt!)
                    if (logic instanceof SkufTiltRecipeLogic tiltLogic) {
                        int facadeTilt = tiltLogic.getTiltLevel();
                        if (facadeTilt > 0) {
                            obj.addProperty("facade_tilt", facadeTilt);
                        }
                    }
                }
            }

            if (machine instanceof TieredEnergyMachine tem && tem.energyContainer != null) {
                obj.addProperty("energy_stored", tem.energyContainer.getEnergyStored());
                obj.addProperty("energy_capacity", tem.energyContainer.getEnergyCapacity());
            } else if (machine.getHolder() != null) {
                machine.getHolder().self().getCapability(GTCapability.CAPABILITY_ENERGY_CONTAINER).ifPresent(ec -> {
                    obj.addProperty("energy_stored", ec.getEnergyStored());
                    obj.addProperty("energy_capacity", ec.getEnergyCapacity());
                });
            }

            if (machine.getHolder() != null) {
                machine.getHolder().self().getCapability(ForgeCapabilities.FLUID_HANDLER).ifPresent(fh -> {
                    JsonArray fluids = collectFluidTanks(fh, 6);
                    if (fluids.size() > 0) {
                        obj.add("fluids", fluids);
                    }
                });
            }
            return obj;
        } catch (Throwable t) {
            SkufAddon.LOGGER.debug("[Observer] gt_machine capture skipped: {}", t.toString());
            return null;
        }
    }

    private static JsonArray collectFluidTanks(IFluidHandler handler, int limit) {
        JsonArray arr = new JsonArray();
        int tanks = Math.min(handler.getTanks(), 16);
        for (int i = 0; i < tanks && arr.size() < limit; i++) {
            FluidStack fs = handler.getFluidInTank(i);
            if (fs != null && !fs.isEmpty()) {
                JsonObject fObj = new JsonObject();
                fObj.addProperty("name", fs.getDisplayName().getString());
                fObj.addProperty("amount_mb", fs.getAmount());
                arr.add(fObj);
            }
        }
        return arr;
    }

    private static String formatStackLabel(ItemStack stack) {
        String baseName = stack.getItem().getDescription().getString();
        if (stack.hasCustomHoverName()) {
            String custom = stack.getHoverName().getString();
            if (!custom.equals(baseName)) {
                return baseName + " «" + custom + "»";
            }
        }
        return baseName;
    }

    private static JsonObject describeItem(ItemStack stack) {
        JsonObject obj = new JsonObject();
        ResourceLocation key = ForgeRegistries.ITEMS.getKey(stack.getItem());
        if (key != null) {
            obj.addProperty("id", key.toString());
        }
        obj.addProperty("name", formatStackLabel(stack));
        obj.addProperty("count", stack.getCount());
        return obj;
    }

    private static void addFocus(Set<String> ids, Set<String> tokens, JsonObject obj) {
        if (obj.has("id")) {
            ids.add(obj.get("id").getAsString().toLowerCase(Locale.ROOT));
        }
        if (obj.has("name")) {
            tokens.addAll(extractQueryTokens(obj.get("name").getAsString()));
        }
    }

    private static Set<String> extractQueryTokens(String text) {
        Set<String> tokens = new HashSet<>();
        if (text == null || text.isBlank()) {
            return tokens;
        }
        String norm = text.toLowerCase(Locale.ROOT).replace('ё', 'е');
        Matcher m = WORD_PATTERN.matcher(norm);
        while (m.find()) {
            String w = m.group();
            if (!QUERY_STOP_WORDS.contains(w)) {
                tokens.add(w);
                if (w.length() >= 6) {
                    tokens.add(w.substring(0, 5));
                }
            }
        }
        return tokens;
    }

    private static JsonObject captureLookingAt(ServerPlayer player, boolean includeContents) {
        try {
            Vec3 eye = player.getEyePosition();
            Vec3 end = eye.add(player.getLookAngle().scale(LOOK_DISTANCE));
            BlockHitResult hit = player.level().clip(
                    new ClipContext(eye, end, ClipContext.Block.OUTLINE, ClipContext.Fluid.NONE, player));
            if (hit.getType() != HitResult.Type.BLOCK) {
                return null;
            }
            BlockPos pos = hit.getBlockPos();
            BlockState state = player.level().getBlockState(pos);
            if (state.isAir()) {
                return null;
            }

            JsonObject obj = new JsonObject();
            ResourceLocation key = ForgeRegistries.BLOCKS.getKey(state.getBlock());
            if (key != null) {
                obj.addProperty("id", key.toString());
            }
            obj.addProperty("name", state.getBlock().getName().getString());

            BlockEntity be = player.level().getBlockEntity(pos);
            if (be instanceof MetaMachineBlockEntity mmbe) {
                JsonObject gt = captureGtMachineState(mmbe.getMetaMachine());
                if (gt != null) {
                    obj.add("gt_machine", gt);
                }
            }

            if (includeContents) {
                JsonArray contents = captureBlockContents(player, pos, state);
                if (contents != null) {
                    obj.add("contents", contents);
                }
            }
            return obj;
        } catch (Throwable t) {
            SkufAddon.LOGGER.debug("[Observer] looking_at capture skipped: {}", t.toString());
            return null;
        }
    }

    private static String classifyTimeOfDay(long dayTime) {
        long t = Math.floorMod(dayTime, 24_000L);
        if (t < 1_000L || t >= 23_000L) {
            return "sunrise";
        }
        if (t < 12_000L) {
            return "day";
        }
        if (t < 13_000L) {
            return "sunset";
        }
        return "night";
    }

    private static JsonObject describeEntity(Entity e, double distance) {
        JsonObject obj = new JsonObject();
        ResourceLocation key = ForgeRegistries.ENTITY_TYPES.getKey(e.getType());
        if (key != null) {
            obj.addProperty("id", key.toString());
        }
        obj.addProperty("name", e.getDisplayName().getString());
        obj.addProperty("dist", Math.round(distance * 10.0) / 10.0);
        if (e instanceof Sheep sheep) {
            obj.addProperty("color", sheep.getColor().getName());
        }
        return obj;
    }

    private static JsonObject captureEntityInSight(ServerPlayer player, double maxDist) {
        try {
            Vec3 eye = player.getEyePosition();
            Vec3 look = player.getLookAngle();
            Vec3 end = eye.add(look.scale(maxDist));
            BlockHitResult blockHit = player.level().clip(
                    new ClipContext(eye, end, ClipContext.Block.OUTLINE, ClipContext.Fluid.NONE, player));
            double reach = maxDist;
            if (blockHit.getType() == HitResult.Type.BLOCK) {
                reach = eye.distanceTo(blockHit.getLocation());
                end = eye.add(look.scale(reach));
            }
            AABB searchBox = player.getBoundingBox().expandTowards(look.scale(reach)).inflate(1.0);
            EntityHitResult hit = ProjectileUtil.getEntityHitResult(
                    player,
                    eye,
                    end,
                    searchBox,
                    e -> (e instanceof LivingEntity || e instanceof ServerPlayer) && !e.isSpectator() && e.isAlive(),
                    reach * reach);
            if (hit == null) {
                return null;
            }
            return describeEntity(hit.getEntity(), eye.distanceTo(hit.getLocation()));
        } catch (Throwable t) {
            SkufAddon.LOGGER.debug("[Observer] entity_in_sight skipped: {}", t.toString());
            return null;
        }
    }

    private static JsonArray captureNearbyEntities(ServerPlayer player, double radius, int limit) {
        JsonArray arr = new JsonArray();
        try {
            AABB box = player.getBoundingBox().inflate(radius);
            List<Entity> found = player.level().getEntities(
                    player,
                    box,
                    e -> e instanceof LivingEntity && !e.isSpectator() && e.isAlive());
            found.sort(Comparator.comparingDouble(e -> e.distanceToSqr(player)));
            int count = 0;
            for (Entity e : found) {
                arr.add(describeEntity(e, e.distanceTo(player)));
                if (++count >= limit) {
                    break;
                }
            }
        } catch (Throwable t) {
            SkufAddon.LOGGER.debug("[Observer] nearby_entities skipped: {}", t.toString());
        }
        return arr;
    }

    private static JsonArray captureNearbyMachines(ServerPlayer player, int radius, int limit) {
        Map<String, Integer> counts = new LinkedHashMap<>();
        try {
            BlockPos pPos = player.blockPosition();
            int minCx = (pPos.getX() - radius) >> 4;
            int maxCx = (pPos.getX() + radius) >> 4;
            int minCz = (pPos.getZ() - radius) >> 4;
            int maxCz = (pPos.getZ() + radius) >> 4;
            int maxSq = radius * radius;
            for (int cx = minCx; cx <= maxCx; cx++) {
                for (int cz = minCz; cz <= maxCz; cz++) {
                    LevelChunk chunk = player.level().getChunkSource().getChunkNow(cx, cz);
                    if (chunk == null) {
                        continue;
                    }
                    for (BlockEntity be : chunk.getBlockEntities().values()) {
                        BlockPos bPos = be.getBlockPos();
                        if (bPos.distSqr(pPos) > maxSq) {
                            continue;
                        }
                        BlockState bs = be.getBlockState();
                        ResourceLocation id = ForgeRegistries.BLOCKS.getKey(bs.getBlock());
                        if (id == null) {
                            continue;
                        }
                        String ns = id.getNamespace();
                        if ("gtceu".equals(ns) || "skufaddon".equals(ns)) {
                            counts.merge(bs.getBlock().getName().getString(), 1, Integer::sum);
                        }
                    }
                }
            }
        } catch (Throwable t) {
            SkufAddon.LOGGER.debug("[Observer] nearby_machines skipped: {}", t.toString());
        }
        return toTopJsonArray(counts, limit);
    }

    /** Компактный список имён GT/SkufAddon машин рядом с игроком (для online_player_states). */
    public static JsonArray captureNearbyMachineNames(ServerPlayer player, int radius, int limit) {
        JsonArray out = new JsonArray();
        if (player == null) {
            return out;
        }
        JsonArray full = captureNearbyMachines(player, radius, limit);
        for (int i = 0; i < full.size(); i++) {
            JsonObject row = full.get(i).getAsJsonObject();
            if (row.has("name")) {
                out.add(row.get("name").getAsString());
            }
        }
        return out;
    }

    /** Список логик машин SkufAddon со скрытым тильтом > 0 в радиусе radiusBlocks. */
    public static List<SkufTiltRecipeLogic> findNearbyTiltMachines(ServerPlayer player, int radiusBlocks, int limit) {
        List<SkufTiltRecipeLogic> out = new ArrayList<>();
        if (player == null) {
            return out;
        }
        try {
            BlockPos pPos = player.blockPosition();
            int minCx = (pPos.getX() - radiusBlocks) >> 4;
            int maxCx = (pPos.getX() + radiusBlocks) >> 4;
            int minCz = (pPos.getZ() - radiusBlocks) >> 4;
            int maxCz = (pPos.getZ() + radiusBlocks) >> 4;
            double maxSq = radiusBlocks * (double) radiusBlocks;
            for (int cx = minCx; cx <= maxCx; cx++) {
                for (int cz = minCz; cz <= maxCz; cz++) {
                    LevelChunk chunk = player.level().getChunkSource().getChunkNow(cx, cz);
                    if (chunk == null) {
                        continue;
                    }
                    for (BlockEntity be : chunk.getBlockEntities().values()) {
                        if (be.getBlockPos().distSqr(pPos) > maxSq || !(be instanceof MetaMachineBlockEntity mmbe)) {
                            continue;
                        }
                        if (mmbe.getMetaMachine() instanceof IRecipeLogicMachine rlm &&
                                rlm.getRecipeLogic() instanceof SkufTiltRecipeLogic tilt &&
                                tilt.getHiddenTilt() > 0) {
                            out.add(tilt);
                            if (out.size() >= limit) {
                                return out;
                            }
                        }
                    }
                }
            }
        } catch (Throwable t) {
            SkufAddon.LOGGER.debug("[Observer] findNearbyTiltMachines skipped: {}", t.toString());
        }
        return out;
    }

    /** Ближайшие рудные блоки (#forge:ores / GT / skufit) в радиусе radiusBlocks для ore_reveal. */
    public static List<BlockPos> findNearbyOreBlocks(ServerPlayer player, int radiusBlocks, int limit) {
        List<BlockPos> found = new ArrayList<>();
        if (player == null) {
            return found;
        }
        BlockPos origin = player.blockPosition();
        int r = Math.max(2, Math.min(12, radiusBlocks));
        List<BlockPos> candidates = new ArrayList<>();
        for (int dx = -r; dx <= r; dx++) {
            for (int dy = -r; dy <= r; dy++) {
                for (int dz = -r; dz <= r; dz++) {
                    if (dx * dx + dy * dy + dz * dz > r * r) {
                        continue;
                    }
                    BlockPos pos = origin.offset(dx, dy, dz);
                    BlockState state = player.level().getBlockState(pos);
                    if (state.isAir()) {
                        continue;
                    }
                    boolean isOre = state.is(Tags.Blocks.ORES);
                    if (!isOre) {
                        ResourceLocation id = ForgeRegistries.BLOCKS.getKey(state.getBlock());
                        String path = id != null ? id.getPath() : "";
                        isOre = path.contains("_ore") || path.contains("skufit_ore");
                    }
                    if (isOre) {
                        candidates.add(pos);
                    }
                }
            }
        }
        candidates.sort(Comparator.comparingDouble(p -> p.distSqr(origin)));
        int max = Math.min(limit, candidates.size());
        for (int i = 0; i < max; i++) {
            found.add(candidates.get(i));
        }
        return found;
    }

    /** Быстрый скан уже загруженных чанков на ближайший проблемный/тильтующий GT-станок (без спавна чанков). */
    @javax.annotation.Nullable
    public static String findDistressedNearbyMachine(ServerPlayer player, int radiusBlocks) {
        if (player == null) {
            return null;
        }
        try {
            BlockPos pPos = player.blockPosition();
            int minCx = (pPos.getX() - radiusBlocks) >> 4;
            int maxCx = (pPos.getX() + radiusBlocks) >> 4;
            int minCz = (pPos.getZ() - radiusBlocks) >> 4;
            int maxCz = (pPos.getZ() + radiusBlocks) >> 4;
            double maxSq = radiusBlocks * (double) radiusBlocks;

            for (int cx = minCx; cx <= maxCx; cx++) {
                for (int cz = minCz; cz <= maxCz; cz++) {
                    LevelChunk chunk = player.level().getChunkSource().getChunkNow(cx, cz);
                    if (chunk == null) {
                        continue;
                    }
                    for (BlockEntity be : chunk.getBlockEntities().values()) {
                        if (be.getBlockPos().distSqr(pPos) > maxSq || !(be instanceof MetaMachineBlockEntity mmbe)) {
                            continue;
                        }
                        MetaMachine machine = mmbe.getMetaMachine();
                        if (!(machine instanceof IRecipeLogicMachine rlm)) {
                            continue;
                        }
                        RecipeLogic logic = rlm.getRecipeLogic();
                        if (logic == null) {
                            continue;
                        }
                        int facadeTilt = (logic instanceof SkufTiltRecipeLogic tiltLogic) ? tiltLogic.getTiltLevel() :
                                0;
                        boolean waiting = logic.getStatus() == RecipeLogic.Status.WAITING;
                        if (facadeTilt > 0 || waiting) {
                            String name = machine.getBlockState().getBlock().getName().getString();
                            if (facadeTilt > 0) {
                                return name + " (тильт=" + facadeTilt + ")";
                            }
                            Component reason = logic.getWaitingReason();
                            String rTxt = (reason != null && !reason.getString().isBlank()) ? reason.getString() :
                                    "WAITING";
                            return name + " (" + rTxt + ")";
                        }
                    }
                }
            }
        } catch (Throwable t) {
            SkufAddon.LOGGER.debug("[Observer] findDistressedNearbyMachine skipped: {}", t.toString());
        }
        return null;
    }

    private static JsonArray captureBlockContents(ServerPlayer player, BlockPos pos, BlockState state) {
        // 1. Vanilla ChestBlock (handles both single and double chests cleanly)
        if (state.getBlock() instanceof ChestBlock chestBlock) {
            Container chestInv = ChestBlock.getContainer(chestBlock, state, player.level(), pos, true);
            if (chestInv != null) {
                return aggregateContainer(chestInv, MAX_CONTAINER_ITEMS);
            }
        }
        BlockEntity be = player.level().getBlockEntity(pos);
        if (be == null) {
            return null;
        }
        // 2. Any vanilla/modded Container (barrels, furnaces, hoppers, shulkers, etc.)
        if (be instanceof Container container) {
            return aggregateContainer(container, MAX_CONTAINER_ITEMS);
        }
        // 3. Forge IItemHandler capability (GTCEu machines, modded storage)
        final JsonArray[] capResult = { null };
        be.getCapability(ForgeCapabilities.ITEM_HANDLER).ifPresent(
                handler -> capResult[0] = aggregateHandler(handler, MAX_CONTAINER_ITEMS));
        return capResult[0];
    }

    private static JsonArray aggregateContainer(Container container, int limit) {
        Map<String, Integer> counts = new LinkedHashMap<>();
        int slots = Math.min(container.getContainerSize(), 108);
        for (int i = 0; i < slots; i++) {
            ItemStack st = container.getItem(i);
            if (!st.isEmpty()) {
                counts.merge(formatStackLabel(st), st.getCount(), Integer::sum);
            }
        }
        return toTopJsonArray(counts, limit);
    }

    private static JsonArray aggregateHandler(IItemHandler handler, int limit) {
        Map<String, Integer> counts = new LinkedHashMap<>();
        int slots = Math.min(handler.getSlots(), 108);
        for (int i = 0; i < slots; i++) {
            ItemStack st = handler.getStackInSlot(i);
            if (!st.isEmpty()) {
                counts.merge(formatStackLabel(st), st.getCount(), Integer::sum);
            }
        }
        return toTopJsonArray(counts, limit);
    }

    private static JsonArray captureAggregatedInventory(ServerPlayer player) {
        Map<String, Integer> counts = new LinkedHashMap<>();
        for (ItemStack st : player.getInventory().items) {
            if (!st.isEmpty()) {
                counts.merge(formatStackLabel(st), st.getCount(), Integer::sum);
            }
        }
        return toTopJsonArray(counts, MAX_INVENTORY_ITEMS);
    }

    private static JsonArray toTopJsonArray(Map<String, Integer> counts, int limit) {
        List<Map.Entry<String, Integer>> sorted = new ArrayList<>(counts.entrySet());
        sorted.sort(Map.Entry.<String, Integer>comparingByValue(Comparator.reverseOrder()));
        JsonArray arr = new JsonArray();
        int n = Math.min(limit, sorted.size());
        for (int i = 0; i < n; i++) {
            Map.Entry<String, Integer> e = sorted.get(i);
            JsonObject row = new JsonObject();
            row.addProperty("name", e.getKey());
            row.addProperty("count", e.getValue());
            arr.add(row);
        }
        return arr;
    }

    private static JsonArray lookupMatchingRecipes(
                                                   MinecraftServer server,
                                                   Set<String> focusIds,
                                                   Set<String> focusTokens) {
        JsonArray out = new JsonArray();
        Set<String> seen = new HashSet<>();
        RegistryAccess regAccess = server.registryAccess();

        for (Recipe<?> recipe : server.getRecipeManager().getRecipes()) {
            if (out.size() >= MAX_RECIPES) {
                break;
            }
            try {
                JsonObject formatted = null;
                if (recipe instanceof GTRecipe gtRecipe) {
                    formatted = matchAndFormatGtRecipe(gtRecipe, focusIds, focusTokens);
                } else if (recipe instanceof CraftingRecipe || recipe instanceof AbstractCookingRecipe) {
                    formatted = matchAndFormatVanillaRecipe(recipe, regAccess, focusIds, focusTokens);
                }
                if (formatted != null) {
                    String dedupKey = formatted.toString();
                    if (seen.add(dedupKey)) {
                        out.add(formatted);
                    }
                }
            } catch (Throwable ignored) {
                // Skip malformed mod recipe safely
            }
        }
        return out;
    }

    private static JsonObject matchAndFormatVanillaRecipe(
                                                          Recipe<?> recipe,
                                                          RegistryAccess regAccess,
                                                          Set<String> focusIds,
                                                          Set<String> focusTokens) {
        ItemStack result = recipe.getResultItem(regAccess);
        if (result.isEmpty()) {
            return null;
        }
        boolean matched = stackMatchesFocus(result, focusIds, focusTokens);
        if (!matched) {
            for (Ingredient ing : recipe.getIngredients()) {
                for (ItemStack cand : ing.getItems()) {
                    if (stackMatchesFocus(cand, focusIds, focusTokens)) {
                        matched = true;
                        break;
                    }
                }
                if (matched) {
                    break;
                }
            }
        }
        if (!matched) {
            return null;
        }

        Map<String, Integer> inCounts = new LinkedHashMap<>();
        for (Ingredient ing : recipe.getIngredients()) {
            if (ing.isEmpty()) {
                continue;
            }
            ItemStack[] items = ing.getItems();
            if (items.length > 0) {
                inCounts.merge(items[0].getHoverName().getString(), 1, Integer::sum);
            }
        }
        if (inCounts.isEmpty()) {
            return null;
        }

        JsonObject obj = new JsonObject();
        obj.addProperty("type", recipe instanceof AbstractCookingRecipe ? "smelting" : "crafting");
        obj.addProperty("machine", recipe instanceof AbstractCookingRecipe ? "Печь" : "Верстак");
        JsonArray ins = new JsonArray();
        for (Map.Entry<String, Integer> e : inCounts.entrySet()) {
            ins.add(e.getKey() + " x" + e.getValue());
        }
        JsonArray outs = new JsonArray();
        outs.add(result.getHoverName().getString() + " x" + result.getCount());
        obj.add("inputs", ins);
        obj.add("outputs", outs);
        return obj;
    }

    private static JsonObject matchAndFormatGtRecipe(
                                                     GTRecipe recipe,
                                                     Set<String> focusIds,
                                                     Set<String> focusTokens) {
        List<ItemStack> inItems = extractGtItems(recipe.getInputContents(ItemRecipeCapability.CAP));
        List<ItemStack> outItems = extractGtItems(recipe.getOutputContents(ItemRecipeCapability.CAP));

        boolean matched = false;
        for (ItemStack st : outItems) {
            if (stackMatchesFocus(st, focusIds, focusTokens)) {
                matched = true;
                break;
            }
        }
        if (!matched) {
            for (ItemStack st : inItems) {
                if (stackMatchesFocus(st, focusIds, focusTokens)) {
                    matched = true;
                    break;
                }
            }
        }
        if (!matched) {
            return null;
        }

        JsonArray ins = new JsonArray();
        for (ItemStack st : inItems) {
            ins.add(st.getHoverName().getString() + " x" + st.getCount());
        }
        for (String fl : extractGtFluids(recipe.getInputContents(FluidRecipeCapability.CAP))) {
            ins.add(fl);
        }

        JsonArray outs = new JsonArray();
        for (ItemStack st : outItems) {
            outs.add(st.getHoverName().getString() + " x" + st.getCount());
        }
        for (String fl : extractGtFluids(recipe.getOutputContents(FluidRecipeCapability.CAP))) {
            outs.add(fl);
        }
        if (ins.size() == 0 || outs.size() == 0) {
            return null;
        }

        int tierIdx = RecipeHelper.getRecipeEUtTier(recipe);
        String tierName = (tierIdx >= 0 && tierIdx < GTValues.VN.length) ? GTValues.VN[tierIdx] : "ULV";
        long eut = recipe.getInputEUt().getTotalEU();

        JsonObject obj = new JsonObject();
        obj.addProperty("type", "gtceu");
        obj.addProperty("machine", recipe.recipeType.registryName.getPath());
        obj.addProperty("tier", tierName);
        obj.addProperty("eut", eut);
        obj.add("inputs", ins);
        obj.add("outputs", outs);
        return obj;
    }

    private static List<ItemStack> extractGtItems(List<Content> contents) {
        List<ItemStack> list = new ArrayList<>();
        if (contents == null) {
            return list;
        }
        for (Content c : contents) {
            Object raw = c.getContent();
            if (raw instanceof SizedIngredient sized) {
                ItemStack[] stacks = sized.getItems();
                if (stacks.length > 0) {
                    ItemStack copy = stacks[0].copy();
                    copy.setCount(sized.getAmount());
                    list.add(copy);
                }
            } else if (raw instanceof Ingredient ing) {
                ItemStack[] stacks = ing.getItems();
                if (stacks.length > 0) {
                    list.add(stacks[0].copy());
                }
            }
        }
        return list;
    }

    private static List<String> extractGtFluids(List<Content> contents) {
        List<String> list = new ArrayList<>();
        if (contents == null) {
            return list;
        }
        for (Content c : contents) {
            Object raw = c.getContent();
            if (raw instanceof FluidIngredient fl) {
                FluidStack[] stacks = fl.getStacks();
                if (stacks.length > 0) {
                    list.add(stacks[0].getDisplayName().getString() + " " + fl.getAmount() + "mB");
                }
            }
        }
        return list;
    }

    private static boolean stackMatchesFocus(ItemStack stack, Set<String> focusIds, Set<String> focusTokens) {
        if (stack.isEmpty()) {
            return false;
        }
        ResourceLocation key = ForgeRegistries.ITEMS.getKey(stack.getItem());
        if (key != null && focusIds.contains(key.toString().toLowerCase(Locale.ROOT))) {
            return true;
        }
        if (focusTokens.isEmpty()) {
            return false;
        }
        String name = stack.getHoverName().getString().toLowerCase(Locale.ROOT).replace('ё', 'е');
        String path = key != null ? key.getPath().toLowerCase(Locale.ROOT) : "";
        for (String tok : focusTokens) {
            if (name.contains(tok) || path.contains(tok)) {
                return true;
            }
        }
        return false;
    }
}
