package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.common.machine.singleblock.tilt.SkufTiltRecipeLogic;

import net.minecraft.ChatFormatting;
import net.minecraft.core.BlockPos;
import net.minecraft.core.particles.ParticleTypes;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.nbt.CompoundTag;
import net.minecraft.nbt.ListTag;
import net.minecraft.nbt.StringTag;
import net.minecraft.network.chat.Component;
import net.minecraft.network.protocol.game.ClientboundSoundPacket;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.sounds.SoundEvents;
import net.minecraft.sounds.SoundSource;
import net.minecraft.world.effect.MobEffectInstance;
import net.minecraft.world.effect.MobEffects;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.entity.LightningBolt;
import net.minecraft.world.entity.animal.goat.Goat;
import net.minecraft.world.entity.item.ItemEntity;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.state.BlockState;

import com.google.gson.JsonObject;
import org.jetbrains.annotations.Nullable;

import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Серверный исполнитель Фазы 2 «Шалостей и вмешательств Бога А» (SkyExecutor).
 * Выполняет безопасные бооны и пранки без урона базе, сундукам, МЭ и GT-машинам.
 */
public final class SkyExecutor {

    static final String WITNESS_EXPIRY_TAG = "skuf_boga_witness_until";
    public static final java.util.Set<String> SUPPORTED_EFFECTS = java.util.Set.of(
            "haste_buff",
            "pelmeni_care",
            "cool_tilt",
            "ore_reveal",
            "small_gift",
            "phantom_creeper",
            "fart_smoke",
            "afk_nudge",
            "god_note",
            "peaceful_witness",
            "safe_lightning");

    private static final ConcurrentHashMap<UUID, Long> LAST_WORLD_EXEC_MS = new ConcurrentHashMap<>();

    private SkyExecutor() {}

    public static void clearAll() {
        LAST_WORLD_EXEC_MS.clear();
    }

    /** Проверка глобального и серверного кулдауна для SkyExecutor + контекстных гардов цели. */
    public static boolean canExecuteFor(ServerPlayer target, boolean forced) {
        return canExecuteFor(target, forced, forced);
    }

    public static boolean canExecuteFor(ServerPlayer target, boolean forced, boolean bypassCooldown) {
        return canExecuteFor(target, forced, bypassCooldown, forced);
    }

    public static boolean canExecuteFor(
                                        ServerPlayer target,
                                        boolean forced,
                                        boolean bypassCooldown,
                                        boolean allowInCall) {
        if (target == null || target.hasDisconnected() || target.isDeadOrDying()) {
            return false;
        }
        if (!forced && !ObserverConfig.WORLD_INTERVENTIONS_ENABLED.get()) {
            return false;
        }
        if (!forced) {
            if (!allowInCall && VoiceCallManager.isPlayerInActiveCall(target.getUUID())) {
                return false;
            }
            if (DmChatNetwork.PROACTIVE_OFF.equals(DmChatNetwork.getProactiveMode(target.getUUID()))) {
                return false;
            }
            if (!bypassCooldown) {
                long cdMs = ObserverConfig.WORLD_COOLDOWN_MINUTES.get() * 60_000L;
                Long prev = LAST_WORLD_EXEC_MS.get(target.getUUID());
                if (prev != null && (System.currentTimeMillis() - prev) < cdMs) {
                    return false;
                }
            }
        }
        return true;
    }

    /** Выполнить world_action JSON от Python на главном треде сервера. */
    public static boolean execute(MinecraftServer server, @Nullable JsonObject action, boolean forced) {
        if (server == null || action == null || !action.has("effect_id")) {
            return false;
        }
        String effectId = action.get("effect_id").getAsString();
        String targetName = action.has("target_player") && !action.get("target_player").isJsonNull() ?
                action.get("target_player").getAsString() : "";
        if (targetName.isBlank()) {
            return false;
        }
        ServerPlayer target = server.getPlayerList().getPlayerByName(targetName.trim());
        if (target == null) {
            return false;
        }
        String note = action.has("note") && !action.get("note").isJsonNull() ? action.get("note").getAsString() : null;
        int durationSec = action.has("duration_sec") && !action.get("duration_sec").isJsonNull() ?
                action.get("duration_sec").getAsInt() : 0;
        String reason = action.has("reason") && !action.get("reason").isJsonNull() ?
                action.get("reason").getAsString() : "";
        boolean bypassCooldown = forced || "pending_order".equals(reason) || "backfire".equals(reason) ||
                "prank_order".equals(reason);
        boolean inCallOrder = action.has("in_call_order") && !action.get("in_call_order").isJsonNull() &&
                action.get("in_call_order").getAsBoolean();
        return executeEffect(target, effectId, note, durationSec, forced, bypassCooldown, forced || inCallOrder);
    }

    public static boolean executeEffect(
                                        ServerPlayer target,
                                        String effectId,
                                        @Nullable String note,
                                        int durationSec,
                                        boolean forced) {
        return executeEffect(target, effectId, note, durationSec, forced, forced, forced);
    }

    public static boolean executeEffect(
                                        ServerPlayer target,
                                        String effectId,
                                        @Nullable String note,
                                        int durationSec,
                                        boolean forced,
                                        boolean bypassCooldown) {
        return executeEffect(target, effectId, note, durationSec, forced, bypassCooldown, forced);
    }

    public static boolean executeEffect(
                                        ServerPlayer target,
                                        String effectId,
                                        @Nullable String note,
                                        int durationSec,
                                        boolean forced,
                                        boolean bypassCooldown,
                                        boolean allowInCall) {
        if (!canExecuteFor(target, forced, bypassCooldown, allowInCall) || effectId == null || effectId.isBlank()) {
            return false;
        }
        ServerLevel level = target.serverLevel();
        boolean applied = switch (effectId.trim().toLowerCase(java.util.Locale.ROOT)) {
            case "haste_buff" -> applyHasteBuff(target, level, durationSec > 0 ? durationSec : 60);
            case "pelmeni_care" -> applyPelmeniCare(target, level);
            case "cool_tilt" -> applyCoolTilt(target, level);
            case "ore_reveal" -> applyOreReveal(target, level, durationSec > 0 ? durationSec : 12);
            case "small_gift" -> applySmallGift(target, level);
            case "phantom_creeper" -> applyPhantomCreeper(target);
            case "fart_smoke" -> applyFartSmoke(target, level);
            case "afk_nudge" -> applyAfkNudge(target, level);
            case "god_note" -> applyGodNote(target, level, note);
            case "peaceful_witness" -> applyPeacefulWitness(target, level, durationSec > 0 ? durationSec : 90);
            case "safe_lightning" -> applySafeLightning(target, level);
            default -> false;
        };
        if (applied) {
            LAST_WORLD_EXEC_MS.put(target.getUUID(), System.currentTimeMillis());
            SkufAddon.LOGGER.info(
                    "[SkyExecutor] executed {} -> {} (forced={})",
                    effectId,
                    target.getGameProfile().getName(),
                    forced);
        }
        return applied;
    }

    private static boolean applyHasteBuff(ServerPlayer target, ServerLevel level, int durationSec) {
        int ticks = Math.max(200, Math.min(2400, durationSec * 20));
        target.addEffect(new MobEffectInstance(MobEffects.DIG_SPEED, ticks, 0, false, true, true));
        level.sendParticles(
                ParticleTypes.HAPPY_VILLAGER,
                target.getX(),
                target.getY() + 1.0,
                target.getZ(),
                12,
                0.5,
                0.6,
                0.5,
                0.05);
        sendPrivateSound(target, SoundEvents.PLAYER_LEVELUP, SoundSource.PLAYERS, 0.45f, 1.35f);
        return true;
    }

    private static boolean applyPelmeniCare(ServerPlayer target, ServerLevel level) {
        target.addEffect(new MobEffectInstance(MobEffects.SATURATION, 200, 0, false, true, true));
        dropNearPlayer(target, level, buildPelmeniStack());
        sendPrivateSound(target, SoundEvents.GENERIC_EAT, SoundSource.PLAYERS, 0.7f, 1.0f);
        return true;
    }

    static ItemStack buildPelmeniStack() {
        ItemStack pelmeni = new ItemStack(Items.COOKED_BEEF, 3);
        pelmeni.setHoverName(Component.literal("Пельмени от Бога А").withStyle(ChatFormatting.GOLD));
        CompoundTag display = pelmeni.getOrCreateTagElement("display");
        ListTag lore = new ListTag();
        lore.add(StringTag.valueOf(
                Component.Serializer.toJson(Component.literal("Тёплые, с неба (без урона базе)").withStyle(
                        ChatFormatting.GRAY))));
        display.put("Lore", lore);
        return pelmeni;
    }

    private static boolean applyCoolTilt(ServerPlayer target, ServerLevel level) {
        List<SkufTiltRecipeLogic> machines = ObserverGuideContext.findNearbyTiltMachines(target, 12, 3);
        if (machines.isEmpty()) {
            return false;
        }
        int totalRemoved = 0;
        for (SkufTiltRecipeLogic logic : machines) {
            int delta = logic.reduceHiddenTilt(20);
            totalRemoved += delta;
            if (delta > 0 && logic.getMachine() != null) {
                BlockPos mp = logic.getMachine().getPos();
                level.sendParticles(
                        ParticleTypes.CLOUD,
                        mp.getX() + 0.5,
                        mp.getY() + 1.1,
                        mp.getZ() + 0.5,
                        10,
                        0.3,
                        0.3,
                        0.3,
                        0.02);
            }
        }
        if (totalRemoved <= 0) {
            return false;
        }
        sendPrivateSound(target, SoundEvents.FIRE_EXTINGUISH, SoundSource.BLOCKS, 0.45f, 1.4f);
        return true;
    }

    private static boolean applyOreReveal(ServerPlayer target, ServerLevel level, int durationSec) {
        List<BlockPos> ores = ObserverGuideContext.findNearbyOreBlocks(target, 10, 8);
        if (ores.isEmpty()) {
            return false;
        }
        DmChatNetwork.sendOreHighlight(target, ores, Math.max(40, Math.min(400, durationSec * 20)));
        sendPrivateSound(target, SoundEvents.AMETHYST_BLOCK_CHIME, SoundSource.BLOCKS, 0.65f, 1.25f);
        return true;
    }

    private static boolean applySmallGift(ServerPlayer target, ServerLevel level) {
        boolean hungry = target.getFoodData().getFoodLevel() <= 10;
        ItemStack gift = hungry ? new ItemStack(Items.BREAD, 3) : new ItemStack(Items.TORCH, 8);
        dropNearPlayer(target, level, gift);
        level.sendParticles(
                ParticleTypes.HAPPY_VILLAGER,
                target.getX(),
                target.getY() + 0.9,
                target.getZ(),
                8,
                0.4,
                0.4,
                0.4,
                0.04);
        sendPrivateSound(target, SoundEvents.ITEM_PICKUP, SoundSource.PLAYERS, 0.55f, 1.2f);
        return true;
    }

    private static boolean applyPhantomCreeper(ServerPlayer target) {
        var look = target.getLookAngle();
        double sx = target.getX() - look.x * 1.6;
        double sy = target.getY();
        double sz = target.getZ() - look.z * 1.6;
        target.connection.send(new ClientboundSoundPacket(
                BuiltInRegistries.SOUND_EVENT.wrapAsHolder(SoundEvents.CREEPER_PRIMED),
                SoundSource.HOSTILE,
                sx,
                sy,
                sz,
                1.0f,
                1.0f,
                target.level().random.nextLong()));
        return true;
    }

    private static boolean applyFartSmoke(ServerPlayer target, ServerLevel level) {
        target.addEffect(new MobEffectInstance(MobEffects.CONFUSION, 100, 0, false, true, true));
        target.addEffect(new MobEffectInstance(MobEffects.BLINDNESS, 60, 0, false, true, true));
        level.sendParticles(
                ParticleTypes.LARGE_SMOKE,
                target.getX(),
                target.getY() + 0.8,
                target.getZ(),
                24,
                0.55,
                0.5,
                0.55,
                0.03);
        sendPrivateSound(target, SoundEvents.PUFFER_FISH_BLOW_OUT, SoundSource.PLAYERS, 0.85f, 0.8f);
        return true;
    }

    static boolean applyAfkNudge(ServerPlayer target, ServerLevel level) {
        if (target.isPassenger() || target.isSleeping() || target.isInLava() || target.isUnderWater()) {
            return false;
        }
        BlockPos origin = target.blockPosition();
        int[][] offsets = {
                { 2, 0 }, { -2, 0 }, { 0, 2 }, { 0, -2 },
                { 3, 1 }, { -3, -1 }, { 1, -3 }, { -1, 3 },
                { 2, 2 }, { -2, -2 }
        };
        for (int[] off : offsets) {
            for (int dy = 0; dy <= 1; dy = (dy == 0 ? 1 : (dy == 1 ? -1 : 99))) {
                BlockPos cand = origin.offset(off[0], dy, off[1]);
                if (isSafeStandingSpot(level, cand)) {
                    float newYaw = (target.getYRot() + 135.0f) % 360.0f;
                    target.teleportTo(level, cand.getX() + 0.5, cand.getY(), cand.getZ() + 0.5, newYaw,
                            target.getXRot());
                    sendPrivateSound(target, SoundEvents.ENDERMAN_TELEPORT, SoundSource.PLAYERS, 0.5f, 1.2f);
                    return true;
                }
                if (dy == -1) {
                    break;
                }
            }
        }
        return false;
    }

    static boolean isSafeStandingSpot(ServerLevel level, BlockPos feetPos) {
        BlockPos headPos = feetPos.above();
        BlockPos belowPos = feetPos.below();
        BlockState below = level.getBlockState(belowPos);
        BlockState feet = level.getBlockState(feetPos);
        BlockState head = level.getBlockState(headPos);
        if (!below.blocksMotion() || below.is(Blocks.LAVA) || below.is(Blocks.MAGMA_BLOCK) || below.is(Blocks.CACTUS)) {
            return false;
        }
        if (!feet.getFluidState().isEmpty() || !head.getFluidState().isEmpty()) {
            return false;
        }
        if (feet.is(Blocks.FIRE) || feet.is(Blocks.SWEET_BERRY_BUSH) || feet.is(Blocks.CACTUS)) {
            return false;
        }
        return feet.getCollisionShape(level, feetPos).isEmpty() && head.getCollisionShape(level, headPos).isEmpty();
    }

    private static boolean applyGodNote(ServerPlayer target, ServerLevel level, @Nullable String customNote) {
        String playerName = target.getGameProfile().getName();
        ItemStack book = buildGodNoteStack(playerName, customNote);
        dropNearPlayer(target, level, book);
        sendPrivateSound(target, SoundEvents.BOOK_PAGE_TURN, SoundSource.PLAYERS, 0.8f, 1.0f);
        return true;
    }

    static ItemStack buildGodNoteStack(String playerName, @Nullable String customNote) {
        String bodyText = (customNote != null && !customNote.isBlank()) ?
                customNote.trim() :
                "Не спи, " + playerName + ".\nЯ все равно смотрю за твоей базой.";
        if (bodyText.length() > 220) {
            bodyText = bodyText.substring(0, 220);
        }
        ItemStack book = new ItemStack(Items.WRITTEN_BOOK);
        CompoundTag tag = book.getOrCreateTag();
        tag.putString("author", "Бог А");
        tag.putString("title", "Записка от Бога А");
        tag.putInt("generation", 0);
        tag.putBoolean("resolved", true);
        ListTag pages = new ListTag();
        pages.add(StringTag.valueOf(Component.Serializer.toJson(Component.literal(bodyText))));
        tag.put("pages", pages);
        return book;
    }

    private static boolean applyPeacefulWitness(ServerPlayer target, ServerLevel level, int durationSec) {
        List<Entity> existing = level.getEntities(
                target,
                target.getBoundingBox().inflate(16.0),
                e -> e.getPersistentData().contains(WITNESS_EXPIRY_TAG));
        if (!existing.isEmpty()) {
            return false;
        }
        Goat witness = EntityType.GOAT.create(level);
        if (witness == null) {
            return false;
        }
        var look = target.getLookAngle();
        double sx = target.getX() + look.x * 2.2;
        double sz = target.getZ() + look.z * 2.2;
        BlockPos spawnPos = BlockPos.containing(sx, target.getY(), sz);
        if (!isSafeStandingSpot(level, spawnPos)) {
            spawnPos = target.blockPosition();
        }
        witness.moveTo(
                spawnPos.getX() + 0.5,
                spawnPos.getY(),
                spawnPos.getZ() + 0.5,
                (target.getYRot() + 180.0f) % 360.0f,
                0.0f);
        witness.setCustomName(Component.literal("Свидетель Артура").withStyle(ChatFormatting.YELLOW));
        witness.setCustomNameVisible(true);
        witness.setPersistenceRequired();
        int ticks = Math.max(200, Math.min(3600, durationSec * 20));
        witness.getPersistentData().putLong(WITNESS_EXPIRY_TAG, level.getGameTime() + ticks);
        level.addFreshEntity(witness);
        sendPrivateSound(target, SoundEvents.GOAT_AMBIENT, SoundSource.NEUTRAL, 0.7f, 1.0f);
        return true;
    }

    static @Nullable LightningBolt spawnSafeLightningAt(ServerLevel level, double x, double y, double z) {
        LightningBolt bolt = EntityType.LIGHTNING_BOLT.create(level);
        if (bolt == null) {
            return null;
        }
        bolt.moveTo(x, y, z);
        bolt.setVisualOnly(true);
        level.addFreshEntity(bolt);
        return bolt;
    }

    private static boolean applySafeLightning(ServerPlayer target, ServerLevel level) {
        LightningBolt bolt = spawnSafeLightningAt(level, target.getX(), target.getY(), target.getZ());
        if (bolt == null) {
            return false;
        }
        level.sendParticles(
                ParticleTypes.ELECTRIC_SPARK,
                target.getX(),
                target.getY() + 1.0,
                target.getZ(),
                20,
                0.45,
                0.65,
                0.45,
                0.12);
        if (!target.isCreative() && !target.isSpectator() && target.getHealth() > 2.0f) {
            target.hurt(level.damageSources().lightningBolt(), 1.0f);
        }
        var vel = target.getDeltaMovement();
        target.setDeltaMovement(vel.x, Math.max(vel.y, 0.28), vel.z);
        target.hurtMarked = true;
        return true;
    }

    /** Удаляет просроченных мобов-свидетелей на всех загруженных измерениях. */
    public static void pruneExpiredWitnesses(@Nullable MinecraftServer server) {
        if (server == null) {
            return;
        }
        for (ServerLevel level : server.getAllLevels()) {
            long gameTime = level.getGameTime();
            List<Entity> toDiscard = new java.util.ArrayList<>();
            for (Entity entity : level.getAllEntities()) {
                CompoundTag pd = entity.getPersistentData();
                if (pd.contains(WITNESS_EXPIRY_TAG) && gameTime >= pd.getLong(WITNESS_EXPIRY_TAG)) {
                    toDiscard.add(entity);
                }
            }
            for (Entity e : toDiscard) {
                e.discard();
            }
        }
    }

    private static void dropNearPlayer(ServerPlayer target, ServerLevel level, ItemStack stack) {
        ItemEntity itemEntity = new ItemEntity(
                level,
                target.getX(),
                target.getY() + 0.6,
                target.getZ(),
                stack);
        itemEntity.setPickUpDelay(10);
        level.addFreshEntity(itemEntity);
    }

    private static void sendPrivateSound(
                                         ServerPlayer target,
                                         net.minecraft.sounds.SoundEvent sound,
                                         SoundSource source,
                                         float volume,
                                         float pitch) {
        target.connection.send(new ClientboundSoundPacket(
                BuiltInRegistries.SOUND_EVENT.wrapAsHolder(sound),
                source,
                target.getX(),
                target.getY(),
                target.getZ(),
                volume,
                pitch,
                target.level().random.nextLong()));
    }

    /** Package-private test helper for checking recorded cooldown state. */
    static Map<UUID, Long> getCooldownMapForTest() {
        return LAST_WORLD_EXEC_MS;
    }
}
