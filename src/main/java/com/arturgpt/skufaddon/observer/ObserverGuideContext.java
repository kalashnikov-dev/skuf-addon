package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;

import com.gregtechceu.gtceu.api.GTValues;
import com.gregtechceu.gtceu.api.capability.recipe.FluidRecipeCapability;
import com.gregtechceu.gtceu.api.capability.recipe.ItemRecipeCapability;
import com.gregtechceu.gtceu.api.recipe.GTRecipe;
import com.gregtechceu.gtceu.api.recipe.RecipeHelper;
import com.gregtechceu.gtceu.api.recipe.content.Content;
import com.gregtechceu.gtceu.api.recipe.ingredient.FluidIngredient;
import com.gregtechceu.gtceu.api.recipe.ingredient.SizedIngredient;

import net.minecraft.core.BlockPos;
import net.minecraft.core.RegistryAccess;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.Container;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.crafting.AbstractCookingRecipe;
import net.minecraft.world.item.crafting.CraftingRecipe;
import net.minecraft.world.item.crafting.Ingredient;
import net.minecraft.world.item.crafting.Recipe;
import net.minecraft.world.level.ClipContext;
import net.minecraft.world.level.block.ChestBlock;
import net.minecraft.world.level.block.entity.BlockEntity;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.phys.BlockHitResult;
import net.minecraft.world.phys.HitResult;
import net.minecraft.world.phys.Vec3;
import net.minecraftforge.common.capabilities.ForgeCapabilities;
import net.minecraftforge.fluids.FluidStack;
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
                    "|в\\s+сундук\\w*|зачем\\s+нуж|из\\s+чего|рецепт|крафт|квест\\w*|скуфит\\w*|похуит\\w*|жижняк\\w*" +
                    "|нормис|честн\\w*\\s+стал|чпу|jei|emi|грегтех|gtceu|вольтаж|напряжен|помоги\\b))",
            Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE);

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
        JsonObject lookingAt = captureLookingAt(player);
        if (lookingAt != null) {
            snap.add("looking_at", lookingAt);
            addFocus(focusIds, focusTokens, lookingAt);
        }

        // 3. Сжатый инвентарь игрока (агрегация по предметам, топ-20)
        JsonArray inv = captureAggregatedInventory(player);
        if (inv.size() > 0) {
            snap.add("inventory", inv);
        }

        // 4. Измерение и высота Y
        snap.addProperty("dimension", player.level().dimension().location().toString());
        snap.addProperty("y", player.blockPosition().getY());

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

    private static JsonObject captureLookingAt(ServerPlayer player) {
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

            JsonArray contents = captureBlockContents(player, pos, state);
            if (contents != null) {
                obj.add("contents", contents);
            }
            return obj;
        } catch (Throwable t) {
            SkufAddon.LOGGER.debug("[Observer] looking_at capture skipped: {}", t.toString());
            return null;
        }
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
