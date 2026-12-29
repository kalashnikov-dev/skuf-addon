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
import com.gregtechceu.gtceu.common.item.IntCircuitBehaviour;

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
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import javax.annotation.Nullable;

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
                    "|\\b(?:как\\s+(?:(?:это|его|е[её]|их|тут|здесь|мне|нам)\\s+){0,2}(?:скрафт|крафт|сделат|получ|сварит|варит|выплав|достат|открыт|поставит|добыт|найти|подключ|работает|пользоват|включ|убрат|фарм)" +
                    "|куда\\s+(?:нажат|идти|тыкат|деват|суват)" +
                    "|где\\s+(?:копат|найти|взят|искат|квест|рецепт|руда)" +
                    "|что\\s+(?:это|делат|дальше|нужно|такое|тут)" +
                    "|че\\s+(?:делат|тут|с\\s+этим|с\\s+этой|дальше|за\\s+блок|за\\s+штук)" +
                    "|в\\s+сундук\\w*|зачем\\s+нуж|из\\s+чего|рецепт|крафт|квест\\w*|прогресс\\w*|глав[аыеу]?|тир[аы]?" +
                    "|скуфит\\w*|похуит\\w*|жижняк\\w*|нормис|честн\\w*\\s+стал|чпу|jei|emi|грегтех|gtceu|вольтаж|напряжен" +
                    "|помоги\\b|steam\\b|стим\\w*|паров\\w*|грязн\\w*\\s+двор\\w*|lv\\b|mv\\b|hv\\b|ev\\b|iv\\b|luv\\b|zpm\\b|uhv\\b))",
            Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE | Pattern.UNICODE_CHARACTER_CLASS);

    private static final Pattern WORD_PATTERN = Pattern.compile("[A-Za-zА-ЯЁа-яё0-9_]{3,}");

    private static final Pattern COLOR_CODE_PATTERN = Pattern.compile("§[0-9a-fk-or]", Pattern.CASE_INSENSITIVE);

    private static final Set<String> QUERY_STOP_WORDS = Set.of(
            "как", "что", "где", "куда", "этим", "этой", "этот", "этого", "делать", "сделать", "скрафтить",
            "получить", "сварить", "открыть", "нажать", "найти", "копать", "квест", "квесты", "рецепт", "крафт",
            "дальше", "нужно", "такое", "помоги", "вообще", "ваще", "штукой", "штуку",
            "для", "или", "тут", "там", "мне", "про", "бог", "его", "она", "они", "оно",
            "при", "под", "над", "без", "чем", "кто", "все", "уже", "еще", "так", "вот", "нет",
            "ingot", "plate", "dust", "rod", "gear", "bolt", "foil", "wire", "cable", "block", "bucket",
            "fluid", "liquid", "gas", "raw", "gem", "single", "double", "small", "tiny",
            "слиток", "слитка", "слитков", "слитк", "плита", "плиты", "плит", "пыль", "пыли", "стержень",
            "блок", "ведро", "баллон", "кабель", "провод", "кристалл", "сырой", "сырая", "порция");

    private static final Set<Character> CYRILLIC_CASE_VOWELS = Set.of('а', 'у', 'е', 'ы', 'и', 'о', 'я', 'ю');

    private static volatile RuLangIndex ruLangIndex;

    private record RuLangIndex(Map<String, String> byKey, List<Map.Entry<String, String>> materialByPathDesc) {

        static final RuLangIndex EMPTY = new RuLangIndex(Map.of(), List.of());

        static RuLangIndex get() {
            RuLangIndex idx = ruLangIndex;
            if (idx != null) {
                return idx;
            }
            synchronized (ObserverGuideContext.class) {
                if (ruLangIndex != null) {
                    return ruLangIndex;
                }
                ruLangIndex = load();
                return ruLangIndex;
            }
        }

        private static RuLangIndex load() {
            try (InputStream in = ObserverGuideContext.class.getResourceAsStream("/assets/skufaddon/lang/ru_ru.json")) {
                if (in == null) {
                    return EMPTY;
                }
                JsonObject obj = JsonParser.parseReader(new InputStreamReader(in, StandardCharsets.UTF_8))
                        .getAsJsonObject();
                Map<String, String> byKey = new HashMap<>();
                Map<String, String> mats = new HashMap<>();
                for (Map.Entry<String, JsonElement> e : obj.entrySet()) {
                    if (!e.getValue().isJsonPrimitive()) {
                        continue;
                    }
                    String k = e.getKey();
                    if (k.startsWith("item.") || k.startsWith("block.") || k.startsWith("fluid.") ||
                            k.startsWith("material.")) {
                        String norm = normalizeRu(e.getValue().getAsString());
                        if (!norm.isEmpty()) {
                            byKey.put(k, norm);
                            if (k.startsWith("material.skufaddon.")) {
                                mats.put(k.substring("material.skufaddon.".length()), norm);
                            }
                        }
                    }
                }
                List<Map.Entry<String, String>> sortedMats = new ArrayList<>(mats.entrySet());
                sortedMats.sort((a, b) -> Integer.compare(b.getKey().length(), a.getKey().length()));
                return new RuLangIndex(byKey, sortedMats);
            } catch (Throwable t) {
                SkufAddon.LOGGER.debug("[Observer] Failed to load ru_ru.json for guide lookup: {}", t.toString());
                return EMPTY;
            }
        }

        @Nullable
        String resolveItemLabel(ItemStack stack, @Nullable ResourceLocation key) {
            String direct = byKey.get(stack.getItem().getDescriptionId());
            if (direct != null) {
                return direct;
            }
            if (key != null && "skufaddon".equals(key.getNamespace())) {
                String path = key.getPath().toLowerCase(Locale.ROOT);
                for (Map.Entry<String, String> mat : materialByPathDesc) {
                    String mp = mat.getKey();
                    if (path.equals(mp) || path.startsWith(mp + "_") || path.endsWith("_" + mp) ||
                            path.contains("_" + mp + "_")) {
                        return mat.getValue();
                    }
                }
            }
            return null;
        }

        @Nullable
        String resolveFluidLabel(FluidStack stack, @Nullable ResourceLocation key) {
            String tKey = stack.getTranslationKey();
            String direct = byKey.get(tKey);
            if (direct != null) {
                return direct;
            }
            if (key != null) {
                String byFluid = byKey.get("fluid." + key.getNamespace() + "." + key.getPath());
                if (byFluid != null) {
                    return byFluid;
                }
                if ("skufaddon".equals(key.getNamespace())) {
                    String path = key.getPath().toLowerCase(Locale.ROOT);
                    String exact = byKey.get("material.skufaddon." + path);
                    if (exact != null) {
                        return exact;
                    }
                    for (Map.Entry<String, String> mat : materialByPathDesc) {
                        String mp = mat.getKey();
                        if (path.equals(mp) || path.startsWith(mp + "_") || path.endsWith("_" + mp) ||
                                path.contains("_" + mp + "_")) {
                            return mat.getValue();
                        }
                    }
                }
            }
            return null;
        }
    }

    private static String normalizeRu(String text) {
        if (text == null || text.isBlank()) {
            return "";
        }
        return COLOR_CODE_PATTERN.matcher(text).replaceAll("").toLowerCase(Locale.ROOT).replace('ё', 'е').trim();
    }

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
        return captureSnapshot(player, message, null);
    }

    /** Собирает компактный JSON-снимок с учётом клиентского hover (JEI / контейнер) до поиска рецептов. */
    public static JsonObject captureSnapshot(ServerPlayer player, String message, @Nullable JsonObject clientGui) {
        JsonObject snap = new JsonObject();
        Set<String> queryTokens = extractQueryTokens(message);
        Set<String> activeIds = new HashSet<>();
        Set<String> passiveIds = new HashSet<>();
        Set<String> activeTokens = new HashSet<>(queryTokens);

        // 0. Явный фокус с клиента (наведённый слот / ингредиент JEI) — всегда active
        addClientGuiFocus(activeIds, activeTokens, queryTokens.isEmpty(), clientGui);
        if (clientGui != null && !clientGui.entrySet().isEmpty()) {
            snap.add("client_gui", clientGui);
        }

        // 1. Руки игрока (active только если запрос дейктический или совпадает с предметом в руке)
        ItemStack main = player.getMainHandItem();
        if (!main.isEmpty()) {
            JsonObject held = describeItem(main);
            snap.add("held_item", held);
            String hid = held.has("id") ? held.get("id").getAsString().toLowerCase(Locale.ROOT) : "";
            if (!hid.isEmpty()) {
                if (queryTokens.isEmpty() || stackMatchesQueryTokens(main, queryTokens)) {
                    activeIds.add(hid);
                } else {
                    passiveIds.add(hid);
                }
            }
        }
        ItemStack off = player.getOffhandItem();
        if (!off.isEmpty()) {
            snap.add("offhand_item", describeItem(off));
        }

        // 2. Блок под прицелом (passive, если не упомянут в вопросе и есть более явный фокус)
        JsonObject lookingAt = captureLookingAt(player, true);
        if (lookingAt != null) {
            snap.add("looking_at", lookingAt);
            String lid = lookingAt.has("id") ? lookingAt.get("id").getAsString().toLowerCase(Locale.ROOT) : "";
            if (!lid.isEmpty()) {
                if ((!queryTokens.isEmpty() && lookingAtMatchesQuery(lookingAt, queryTokens)) ||
                        (queryTokens.isEmpty() && activeIds.isEmpty())) {
                    activeIds.add(lid);
                } else {
                    passiveIds.add(lid);
                }
            }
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
        if (server != null && (!activeIds.isEmpty() || !activeTokens.isEmpty() || !passiveIds.isEmpty())) {
            JsonArray recipes = lookupMatchingRecipes(server, activeIds, activeTokens, passiveIds);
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

    private static void addClientGuiFocus(
                                          Set<String> activeIds,
                                          Set<String> activeTokens,
                                          boolean includeNameTokens,
                                          @Nullable JsonObject clientGui) {
        if (clientGui == null) {
            return;
        }
        if (clientGui.has("hovered_slot") && clientGui.get("hovered_slot").isJsonObject()) {
            addExplicitFocus(activeIds, activeTokens, includeNameTokens, clientGui.getAsJsonObject("hovered_slot"));
        }
        if (clientGui.has("jei") && clientGui.get("jei").isJsonObject()) {
            JsonObject jei = clientGui.getAsJsonObject("jei");
            if (jei.has("hovered_ingredient") && jei.get("hovered_ingredient").isJsonObject()) {
                addExplicitFocus(
                        activeIds,
                        activeTokens,
                        includeNameTokens,
                        jei.getAsJsonObject("hovered_ingredient"));
            }
        }
        if (clientGui.has("emi") && clientGui.get("emi").isJsonObject()) {
            JsonObject emi = clientGui.getAsJsonObject("emi");
            if (emi.has("hovered_ingredient") && emi.get("hovered_ingredient").isJsonObject()) {
                addExplicitFocus(
                        activeIds,
                        activeTokens,
                        includeNameTokens,
                        emi.getAsJsonObject("hovered_ingredient"));
            }
        }
    }

    private static void addExplicitFocus(
                                         Set<String> activeIds,
                                         Set<String> activeTokens,
                                         boolean includeNameTokens,
                                         JsonObject obj) {
        if (obj.has("id")) {
            activeIds.add(obj.get("id").getAsString().toLowerCase(Locale.ROOT));
        }
        if (includeNameTokens && obj.has("name")) {
            activeTokens.addAll(extractQueryTokens(obj.get("name").getAsString()));
        }
    }

    private static boolean stackMatchesQueryTokens(ItemStack stack, Set<String> queryTokens) {
        if (stack.isEmpty() || queryTokens.isEmpty()) {
            return false;
        }
        ResourceLocation key = ForgeRegistries.ITEMS.getKey(stack.getItem());
        String name = normalizeRu(stack.getHoverName().getString());
        String path = key != null ? key.getPath().toLowerCase(Locale.ROOT) : "";
        String ruLabel = RuLangIndex.get().resolveItemLabel(stack, key);
        for (String tok : queryTokens) {
            if (matchesToken(name, tok) || matchesToken(path, tok) ||
                    (ruLabel != null && matchesToken(ruLabel, tok))) {
                return true;
            }
        }
        return false;
    }

    private static boolean lookingAtMatchesQuery(JsonObject lookingAt, Set<String> queryTokens) {
        if (lookingAt == null || queryTokens.isEmpty()) {
            return false;
        }
        String name = lookingAt.has("name") ? normalizeRu(lookingAt.get("name").getAsString()) : "";
        String id = lookingAt.has("id") ? lookingAt.get("id").getAsString().toLowerCase(Locale.ROOT) : "";
        String path = id.contains(":") ? id.substring(id.indexOf(':') + 1) : id;
        String ruLabel = null;
        if (id.contains(":")) {
            String keySuffix = id.replace(':', '.');
            RuLangIndex idx = RuLangIndex.get();
            ruLabel = idx.byKey().get("block." + keySuffix);
            if (ruLabel == null) {
                ruLabel = idx.byKey().get("item." + keySuffix);
            }
        }
        for (String tok : queryTokens) {
            if (matchesToken(name, tok) || matchesToken(path, tok) ||
                    (ruLabel != null && matchesToken(ruLabel, tok))) {
                return true;
            }
        }
        return false;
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
                if (w.length() >= 4 && CYRILLIC_CASE_VOWELS.contains(w.charAt(w.length() - 1))) {
                    String stem = w.substring(0, w.length() - 1);
                    if (stem.length() >= 3 && !QUERY_STOP_WORDS.contains(stem)) {
                        tokens.add(stem);
                    }
                }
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

    private record RecipeMatch(JsonObject json, int priority) {}

    private static final int PRIO_OUTPUT_ACTIVE_ID = 0;
    private static final int PRIO_OUTPUT_QUERY = 1;
    private static final int PRIO_OUTPUT_PASSIVE_ID = 2;
    private static final int PRIO_INPUT_ACTIVE_ID = 3;
    private static final int PRIO_INPUT_QUERY = 4;
    private static final int PRIO_INPUT_PASSIVE_ID = 5;

    private static JsonArray lookupMatchingRecipes(
                                                   MinecraftServer server,
                                                   Set<String> activeIds,
                                                   Set<String> activeTokens,
                                                   Set<String> passiveIds) {
        List<List<JsonObject>> buckets = List.of(
                new ArrayList<>(MAX_RECIPES),
                new ArrayList<>(MAX_RECIPES),
                new ArrayList<>(MAX_RECIPES),
                new ArrayList<>(MAX_RECIPES),
                new ArrayList<>(MAX_RECIPES),
                new ArrayList<>(MAX_RECIPES));
        Set<String> seen = new HashSet<>();
        RegistryAccess regAccess = server.registryAccess();

        for (Recipe<?> recipe : server.getRecipeManager().getRecipes()) {
            if (buckets.get(PRIO_OUTPUT_ACTIVE_ID).size() >= MAX_RECIPES ||
                    (activeIds.isEmpty() && buckets.get(PRIO_OUTPUT_QUERY).size() >= MAX_RECIPES)) {
                break;
            }
            try {
                RecipeMatch match = null;
                if (recipe instanceof GTRecipe gtRecipe) {
                    match = matchAndFormatGtRecipe(gtRecipe, activeIds, activeTokens, passiveIds);
                } else if (recipe instanceof CraftingRecipe || recipe instanceof AbstractCookingRecipe) {
                    match = matchAndFormatVanillaRecipe(recipe, regAccess, activeIds, activeTokens, passiveIds);
                }
                if (match != null) {
                    int prio = match.priority();
                    List<JsonObject> bucket = buckets.get(prio);
                    if (bucket.size() < MAX_RECIPES && seen.add(match.json().toString())) {
                        bucket.add(match.json());
                    }
                }
            } catch (Throwable ignored) {
                // Skip malformed mod recipe safely
            }
        }

        JsonArray out = new JsonArray();
        for (List<JsonObject> bucket : buckets) {
            for (JsonObject obj : bucket) {
                if (out.size() >= MAX_RECIPES) {
                    return out;
                }
                out.add(obj);
            }
        }
        return out;
    }

    private static RecipeMatch matchAndFormatVanillaRecipe(
                                                           Recipe<?> recipe,
                                                           RegistryAccess regAccess,
                                                           Set<String> activeIds,
                                                           Set<String> activeTokens,
                                                           Set<String> passiveIds) {
        ItemStack result = recipe.getResultItem(regAccess);
        if (result.isEmpty()) {
            return null;
        }
        int bestPrio = scoreStackMatch(result, activeIds, activeTokens, passiveIds, true);
        if (bestPrio < 0) {
            for (Ingredient ing : recipe.getIngredients()) {
                for (ItemStack cand : ing.getItems()) {
                    int inScore = scoreStackMatch(cand, activeIds, activeTokens, passiveIds, false);
                    if (inScore >= 0 && (bestPrio < 0 || inScore < bestPrio)) {
                        bestPrio = inScore;
                    }
                }
                if (bestPrio == PRIO_INPUT_ACTIVE_ID) {
                    break;
                }
            }
        }
        if (bestPrio < 0) {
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
        return new RecipeMatch(obj, bestPrio);
    }

    private static RecipeMatch matchAndFormatGtRecipe(
                                                      GTRecipe recipe,
                                                      Set<String> activeIds,
                                                      Set<String> activeTokens,
                                                      Set<String> passiveIds) {
        List<ItemStack> inItems = extractGtItems(recipe.getInputContents(ItemRecipeCapability.CAP));
        List<ItemStack> outItems = extractGtItems(recipe.getOutputContents(ItemRecipeCapability.CAP));
        List<FluidStack> inFluids = extractGtFluidStacks(recipe.getInputContents(FluidRecipeCapability.CAP));
        List<FluidStack> outFluids = extractGtFluidStacks(recipe.getOutputContents(FluidRecipeCapability.CAP));

        int bestPrio = -1;
        for (ItemStack st : outItems) {
            int s = scoreStackMatch(st, activeIds, activeTokens, passiveIds, true);
            if (s >= 0 && (bestPrio < 0 || s < bestPrio)) {
                bestPrio = s;
            }
        }
        for (FluidStack fs : outFluids) {
            int s = scoreFluidMatch(fs, activeIds, activeTokens, passiveIds, true);
            if (s >= 0 && (bestPrio < 0 || s < bestPrio)) {
                bestPrio = s;
            }
        }
        if (bestPrio < 0) {
            for (ItemStack st : inItems) {
                int s = scoreStackMatch(st, activeIds, activeTokens, passiveIds, false);
                if (s >= 0 && (bestPrio < 0 || s < bestPrio)) {
                    bestPrio = s;
                }
            }
            for (FluidStack fs : inFluids) {
                int s = scoreFluidMatch(fs, activeIds, activeTokens, passiveIds, false);
                if (s >= 0 && (bestPrio < 0 || s < bestPrio)) {
                    bestPrio = s;
                }
            }
        }
        if (bestPrio < 0) {
            return null;
        }

        JsonArray ins = new JsonArray();
        for (ItemStack st : inItems) {
            ins.add(formatGtInputItem(st));
        }
        for (FluidStack fs : inFluids) {
            ins.add(formatFluidStack(fs));
        }

        JsonArray outs = new JsonArray();
        for (ItemStack st : outItems) {
            outs.add(st.getHoverName().getString() + " x" + st.getCount());
        }
        for (FluidStack fs : outFluids) {
            outs.add(formatFluidStack(fs));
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
        return new RecipeMatch(obj, bestPrio);
    }

    private static String formatGtInputItem(ItemStack stack) {
        if (IntCircuitBehaviour.isIntegratedCircuit(stack)) {
            int cfg = IntCircuitBehaviour.getCircuitConfiguration(stack);
            return stack.getHoverName().getString() + " (c" + cfg + ")";
        }
        return stack.getHoverName().getString() + " x" + stack.getCount();
    }

    private static String formatFluidStack(FluidStack stack) {
        return stack.getDisplayName().getString() + " " + stack.getAmount() + "mB";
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

    private static List<FluidStack> extractGtFluidStacks(List<Content> contents) {
        List<FluidStack> list = new ArrayList<>();
        if (contents == null) {
            return list;
        }
        for (Content c : contents) {
            Object raw = c.getContent();
            if (raw instanceof FluidIngredient fl) {
                FluidStack[] stacks = fl.getStacks();
                if (stacks.length > 0 && !stacks[0].isEmpty()) {
                    FluidStack copy = stacks[0].copy();
                    copy.setAmount(fl.getAmount());
                    list.add(copy);
                }
            }
        }
        return list;
    }

    private static List<String> extractGtFluids(List<Content> contents) {
        List<String> list = new ArrayList<>();
        for (FluidStack fs : extractGtFluidStacks(contents)) {
            list.add(formatFluidStack(fs));
        }
        return list;
    }

    private static int scoreFluidMatch(
                                       FluidStack stack,
                                       Set<String> activeIds,
                                       Set<String> activeTokens,
                                       Set<String> passiveIds,
                                       boolean isOutput) {
        if (stack.isEmpty()) {
            return -1;
        }
        ResourceLocation key = ForgeRegistries.FLUIDS.getKey(stack.getFluid());
        String keyStr = key != null ? key.toString().toLowerCase(Locale.ROOT) : "";
        if (!keyStr.isEmpty() && activeIds.contains(keyStr)) {
            return isOutput ? PRIO_OUTPUT_ACTIVE_ID : PRIO_INPUT_ACTIVE_ID;
        }
        if (!activeTokens.isEmpty()) {
            String name = normalizeRu(stack.getDisplayName().getString());
            String path = key != null ? key.getPath().toLowerCase(Locale.ROOT) : "";
            String ruLabel = RuLangIndex.get().resolveFluidLabel(stack, key);
            for (String tok : activeTokens) {
                if (matchesToken(name, tok) || matchesToken(path, tok) ||
                        (ruLabel != null && matchesToken(ruLabel, tok))) {
                    return isOutput ? PRIO_OUTPUT_QUERY : PRIO_INPUT_QUERY;
                }
            }
        }
        if (!keyStr.isEmpty() && passiveIds.contains(keyStr)) {
            return isOutput ? PRIO_OUTPUT_PASSIVE_ID : PRIO_INPUT_PASSIVE_ID;
        }
        return -1;
    }

    private static int scoreStackMatch(
                                       ItemStack stack,
                                       Set<String> activeIds,
                                       Set<String> activeTokens,
                                       Set<String> passiveIds,
                                       boolean isOutput) {
        if (stack.isEmpty()) {
            return -1;
        }
        ResourceLocation key = ForgeRegistries.ITEMS.getKey(stack.getItem());
        String keyStr = key != null ? key.toString().toLowerCase(Locale.ROOT) : "";
        if (!keyStr.isEmpty() && activeIds.contains(keyStr)) {
            return isOutput ? PRIO_OUTPUT_ACTIVE_ID : PRIO_INPUT_ACTIVE_ID;
        }
        if (!activeTokens.isEmpty()) {
            String name = normalizeRu(stack.getHoverName().getString());
            String path = key != null ? key.getPath().toLowerCase(Locale.ROOT) : "";
            String ruLabel = RuLangIndex.get().resolveItemLabel(stack, key);
            for (String tok : activeTokens) {
                if (matchesToken(name, tok) || matchesToken(path, tok) ||
                        (ruLabel != null && matchesToken(ruLabel, tok))) {
                    return isOutput ? PRIO_OUTPUT_QUERY : PRIO_INPUT_QUERY;
                }
            }
        }
        if (!keyStr.isEmpty() && passiveIds.contains(keyStr)) {
            return isOutput ? PRIO_OUTPUT_PASSIVE_ID : PRIO_INPUT_PASSIVE_ID;
        }
        return -1;
    }

    private static boolean matchesToken(String haystack, String tok) {
        if (haystack == null || haystack.isEmpty() || tok == null || tok.isEmpty()) {
            return false;
        }
        if (tok.length() >= 4) {
            return haystack.contains(tok);
        }
        int from = 0;
        int len = tok.length();
        int hLen = haystack.length();
        while ((from = haystack.indexOf(tok, from)) >= 0) {
            boolean leftOk = (from == 0) || !Character.isLetterOrDigit(haystack.charAt(from - 1));
            int end = from + len;
            boolean rightOk = (end == hLen) || !Character.isLetterOrDigit(haystack.charAt(end));
            if (leftOk && rightOk) {
                return true;
            }
            from += 1;
        }
        return false;
    }
}
