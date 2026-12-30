package com.arturgpt.skufaddon.common.machine.singleblock.tilt;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.api.machine.ISaunaProvider;
import com.arturgpt.skufaddon.api.machine.ISaunaReceiver;
import com.arturgpt.skufaddon.common.config.SkufBalanceConfig;
import com.arturgpt.skufaddon.common.data.SkufItems;
import com.arturgpt.skufaddon.common.machine.multiblock.endgame.VtykanieFields;
import com.arturgpt.skufaddon.common.machine.multiblock.vp.VpNetwork;
import com.arturgpt.skufaddon.observer.ObserverHttpClient;

import com.gregtechceu.gtceu.api.GTValues;
import com.gregtechceu.gtceu.api.machine.MetaMachine;
import com.gregtechceu.gtceu.api.machine.TickableSubscription;
import com.gregtechceu.gtceu.api.machine.WorkableTieredMachine;
import com.gregtechceu.gtceu.api.machine.feature.IRecipeLogicMachine;
import com.gregtechceu.gtceu.api.machine.feature.ITieredMachine;
import com.gregtechceu.gtceu.api.machine.trait.RecipeLogic;
import com.gregtechceu.gtceu.api.recipe.ActionResult;
import com.gregtechceu.gtceu.api.recipe.GTRecipe;
import com.gregtechceu.gtceu.api.recipe.RecipeHelper;

import com.lowdragmc.lowdraglib.syncdata.ISubscription;
import com.lowdragmc.lowdraglib.syncdata.annotation.DescSynced;
import com.lowdragmc.lowdraglib.syncdata.annotation.Persisted;
import com.lowdragmc.lowdraglib.syncdata.field.ManagedFieldHolder;

import net.minecraft.ChatFormatting;
import net.minecraft.core.BlockPos;
import net.minecraft.network.chat.Component;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.entity.player.Player;

import com.google.gson.JsonObject;
import org.jetbrains.annotations.Nullable;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

public class SkufTiltRecipeLogic extends RecipeLogic {

    public static final ManagedFieldHolder MANAGED_FIELD_HOLDER = new ManagedFieldHolder(
            SkufTiltRecipeLogic.class, RecipeLogic.MANAGED_FIELD_HOLDER);

    @Persisted
    @DescSynced
    private int tiltLevel = 0;

    @Persisted
    @DescSynced
    private int ticksAtMaxTilt = 0;

    @Persisted
    @DescSynced
    private int hiddenTilt = 0;

    @Persisted
    private boolean hiddenHalf;

    // One point = 200 units. Keep the original VP half bit, persist only the sub-half remainder here.
    @Persisted
    private int hiddenRemainder;
    @Persisted
    private int recoveryCredit;
    @Persisted
    private int reserveHundredths;
    @DescSynced
    private int fieldGainPercent = -1;
    @DescSynced
    private int reserveTenths;

    @Persisted
    private int hiddenStallTicks = 0;

    @Persisted
    private int lastHiddenJamOrdinal = HiddenTiltJam.NONE.ordinal();

    @Persisted
    private boolean hiddenPausePenaltyApplied;

    @Persisted
    private boolean hiddenCableDischarged;

    @Persisted
    private boolean hiddenGearDischarged;

    @Nullable
    private ActionResult lastTickFail;

    @Nullable
    private Component lastWaitingReason;

    @Nullable
    private ISubscription energySubs;

    @Nullable
    private TickableSubscription tiltSubscription;

    @Nullable
    private GTRecipe cachedScaledRecipe;

    @Nullable
    private GTRecipe cachedSourceRecipe;

    private int cachedTiltLevel = -1;
    private boolean cachedBoost;

    public SkufTiltRecipeLogic(IRecipeLogicMachine machine) {
        super(machine);
    }

    @Override
    public ManagedFieldHolder getFieldHolder() {
        return MANAGED_FIELD_HOLDER;
    }

    @Override
    public void onMachineLoad() {
        super.onMachineLoad();
        if (!getMachine().isRemote() && getMachine() instanceof WorkableTieredMachine workable) {
            VtykanieFields.register(this);
            reserveTenths = reserveHundredths / 200;
            energySubs = workable.energyContainer.addChangedListener(this::onEnergyChanged);
        }
        updateTiltTickSubscription();
    }

    @Override
    public void onMachineUnLoad() {
        VtykanieFields.unregister(this);
        if (energySubs != null) {
            energySubs.unsubscribe();
            energySubs = null;
        }
        if (tiltSubscription != null) {
            tiltSubscription.unsubscribe();
            tiltSubscription = null;
        }
        invalidateTiltRecipeCache();
        super.onMachineUnLoad();
    }

    @Override
    public void updateTickSubscription() {
        super.updateTickSubscription();
        updateTiltTickSubscription();
    }

    @Override
    public void setWorkingEnabled(boolean isWorkingAllowed) {
        super.setWorkingEnabled(isWorkingAllowed);
        if (isWorkingAllowed) {
            clearEnergyWaitBackoff();
        }
        updateTiltTickSubscription();
    }

    private void onEnergyChanged() {
        if (!isWaiting() || lastRecipe == null) {
            return;
        }
        if (!(getMachine() instanceof WorkableTieredMachine workable)) {
            return;
        }

        GTRecipe scaled = getTiltScaledRecipe(lastRecipe);
        if (scaled == null) {
            return;
        }

        long needed = RecipeHelper.getRealEUt(scaled).getTotalEU();
        if (workable.energyContainer.getEnergyStored() >= needed) {
            clearEnergyWaitBackoff();
            updateTickSubscription();
        }
    }

    private void clearEnergyWaitBackoff() {
        runAttempt = 0;
        runDelay = 0;
    }

    private void updateTiltTickSubscription() {
        if (getMachine().isRemote()) {
            return;
        }
        boolean needsTicks = SkufTiltUtils.needsTiltTicks(tiltLevel, isWorking(), isWorkingEnabled(), isWaiting()) ||
                (tiltLevel > 0 && isInActiveSauna()) ||
                isHiddenJamActive() ||
                hiddenTilt > 0;
        if (needsTicks) {
            tiltSubscription = getMachine().subscribeServerTick(tiltSubscription, this::tiltServerTick);
        } else if (tiltSubscription != null) {
            tiltSubscription.unsubscribe();
            tiltSubscription = null;
        }
    }

    public boolean vtykanie() {
        return fieldGainPercent >= 0;
    }

    public void setVtykanie(boolean active) {
        fieldGainPercent = active ? 100 - SkufBalanceConfig.VT_REDUCTION.get() : -1;
    }

    private void updateReserve(int delta) {
        int limit = SkufBalanceConfig.VT_RESERVE_SECONDS.get() * 2000;
        reserveHundredths = Math.max(0, Math.min(limit, reserveHundredths + delta));
        reserveTenths = reserveHundredths / 200;
    }

    public boolean productionBlocked() {
        if (isWorking()) return false;
        return isWaiting() || currentHiddenJam() != HiddenTiltJam.NONE;
    }

    private void tiltServerTick() {
        MetaMachine metaMachine = getMachine();
        int previousTiltLevel = tiltLevel;
        int growInterval = SkufTiltUtils.getTiltGrowInterval();
        int maxTilt = SkufTiltUtils.getMaxTiltLevel();

        if (isInActiveSauna()) {
            // An active sauna relaxes the machine: tilt cools down even while working.
            int saunaDrainInterval = SkufBalanceConfig.SAUNA_DRAIN_INTERVAL_TICKS != null ?
                    SkufBalanceConfig.SAUNA_DRAIN_INTERVAL_TICKS.get() : growInterval;
            if (tiltLevel > 0 && metaMachine.getOffsetTimer() % saunaDrainInterval == 0) {
                tiltLevel--;
            }
            ticksAtMaxTilt = 0;
        } else if (SkufTiltUtils.shouldGrowTilt(isWorking(), isWorkingEnabled())) {
            if (tiltLevel < maxTilt) {
                if (metaMachine.getOffsetTimer() % growInterval == 0) {
                    tiltLevel++;
                }
            } else {
                ticksAtMaxTilt++;
            }
        } else if (SkufTiltUtils.shouldDecayTilt(tiltLevel, isWorking(), isWaiting())) {
            if (metaMachine.getOffsetTimer() % growInterval == 0) {
                tiltLevel--;
            }
            ticksAtMaxTilt = 0;
        }

        if (tiltLevel != previousTiltLevel) {
            invalidateTiltRecipeCache();
        }
        tickHiddenTilt();
        updateTiltTickSubscription();
    }

    @Override
    public void setWaiting(@Nullable Component reason) {
        super.setWaiting(reason);
        lastWaitingReason = reason;
    }

    @Override
    public void handleRecipeWorking() {
        // GT checks conditions, pays one real tick and invokes onWorking just once.
        // Keep the original duration so that switching mid-recipe never rescales past work.
        refreshBoost();
        int before = progress;
        super.handleRecipeWorking();
        if (isWorking() && progress > before) {
            // One paid tick, even when VP adds another two ticks of progress.
            if (vtykanie()) updateReserve(SkufBalanceConfig.VT_REFILL_PERCENT.get());
            if (boosted()) progress = Math.min(duration, progress + 2);
        }
    }

    private boolean boosted() {
        return getMachine() instanceof SkufTiltMachine tilt && tilt.vpActive();
    }

    private void refreshBoost() {
        if (getMachine() instanceof SkufTiltMachine tilt && !tilt.isRemote()) {
            tilt.setVpActive(VpNetwork.boosted(tilt));
        }
    }

    void onBoostChanged() {
        invalidateTiltRecipeCache();
        if (isWaiting()) clearEnergyWaitBackoff();
    }

    @Override
    public ActionResult handleTickRecipe(GTRecipe recipe) {
        GTRecipe scaled = getTiltScaledRecipe(recipe);
        ActionResult result = super.handleTickRecipe(scaled != null ? scaled : recipe);
        lastTickFail = result.isSuccess() ? null : result;
        return result;
    }

    private void tickHiddenTilt() {
        // While crafting, ignore stale failureReasons left over from the previous jam.
        if (isWorking()) {
            clearHiddenJamTracking();
            decayHiddenTiltIfDue();
            checkHiddenDischarge();
            return;
        }

        HiddenTiltJam jam = currentHiddenJam();
        if (jam != HiddenTiltJam.NONE || isHiddenJamActive()) {
            HiddenTiltJam previous = HiddenTiltJam.values()[Math.min(lastHiddenJamOrdinal,
                    HiddenTiltJam.values().length - 1)];
            if (jam != HiddenTiltJam.NONE && jam != previous) {
                addHiddenTilt(jam.burstAmount());
                if (tiltLevel >= 61) {
                    addHiddenTilt(SkufBalanceConfig.HIDDEN_TILT_DENIAL_WHILE_WAITING != null ?
                            SkufBalanceConfig.HIDDEN_TILT_DENIAL_WHILE_WAITING.get() : 4);
                }
                lastHiddenJamOrdinal = jam.ordinal();
            }

            if (!isWorkingEnabled() && !hiddenPausePenaltyApplied) {
                addHiddenTilt(SkufBalanceConfig.HIDDEN_TILT_PAUSED_WHILE_JAMMED != null ?
                        SkufBalanceConfig.HIDDEN_TILT_PAUSED_WHILE_JAMMED.get() : 8);
                hiddenPausePenaltyApplied = true;
            }

            boolean protectedTick = vtykanie() && reserveHundredths > 0;
            if (protectedTick) updateReserve(-100);
            hiddenStallTicks++;
            int stallPerDrip = SkufBalanceConfig.HIDDEN_TILT_STALL_PER_SECOND != null ?
                    SkufBalanceConfig.HIDDEN_TILT_STALL_PER_SECOND.get() : 1;
            int stallInterval = SkufBalanceConfig.HIDDEN_TILT_STALL_INTERVAL_TICKS != null ?
                    SkufBalanceConfig.HIDDEN_TILT_STALL_INTERVAL_TICKS.get() : 40;
            if (!protectedTick && stallPerDrip > 0 && hiddenStallTicks % Math.max(1, stallInterval) == 0) {
                addHiddenTilt(stallPerDrip);
            }
        } else {
            clearHiddenJamTracking();
            decayHiddenTiltIfDue();
        }

        checkHiddenDischarge();
    }

    private void clearHiddenJamTracking() {
        lastHiddenJamOrdinal = HiddenTiltJam.NONE.ordinal();
        hiddenStallTicks = 0;
        hiddenPausePenaltyApplied = false;
        lastWaitingReason = null;
        lastTickFail = null;
    }

    private void decayHiddenTiltIfDue() {
        if (hiddenTilt <= 0) {
            return;
        }
        int decayInterval = SkufBalanceConfig.HIDDEN_TILT_DECAY_INTERVAL_TICKS != null ?
                SkufBalanceConfig.HIDDEN_TILT_DECAY_INTERVAL_TICKS.get() : 40;
        recoveryCredit += vtykanie() ? SkufBalanceConfig.VT_RECOVERY.get() : 1;
        if (recoveryCredit >= decayInterval) {
            hiddenTilt = Math.max(0, hiddenTilt - recoveryCredit / decayInterval);
            recoveryCredit = hiddenTilt == 0 ? 0 : recoveryCredit % decayInterval;
        }
    }

    private void checkHiddenDischarge() {
        int cableAt = SkufBalanceConfig.HIDDEN_TILT_CABLE_BURN_THRESHOLD != null ?
                SkufBalanceConfig.HIDDEN_TILT_CABLE_BURN_THRESHOLD.get() : 60;
        int explodeAt = SkufBalanceConfig.HIDDEN_TILT_GEAR_EXPLODE_THRESHOLD != null ?
                SkufBalanceConfig.HIDDEN_TILT_GEAR_EXPLODE_THRESHOLD.get() : 90;
        if (hiddenTilt < cableAt) {
            hiddenCableDischarged = false;
        }
        if (hiddenTilt < explodeAt) {
            hiddenGearDischarged = false;
        }
        boolean enableCableBurn = SkufBalanceConfig.HIDDEN_TILT_ENABLE_CABLE_BURN == null ||
                SkufBalanceConfig.HIDDEN_TILT_ENABLE_CABLE_BURN.get();
        boolean enableGearExplode = SkufBalanceConfig.HIDDEN_TILT_ENABLE_GEAR_EXPLODE == null ||
                SkufBalanceConfig.HIDDEN_TILT_ENABLE_GEAR_EXPLODE.get();
        boolean canCheckCable = enableCableBurn && hiddenTilt >= cableAt && !hiddenCableDischarged;
        boolean canCheckGear = enableGearExplode && hiddenTilt >= explodeAt && !hiddenGearDischarged;
        if (!canCheckCable && !canCheckGear) {
            return;
        }
        // Throttle un-discharged checks to 0.5s so reconnecting cables/gear at high hidden tilt
        // triggers right away without scanning neighbors every tick when nothing is attached.
        if (getMachine().getOffsetTimer() % 10 != 0) {
            return;
        }
        // Intercept the whole event before either effect, even when both thresholds were crossed at once.
        boolean checkCables = canCheckCable || (canCheckGear && !hiddenCableDischarged);
        if (getMachine() instanceof SkufTiltMachine machine && machine.absorbDischarge(checkCables, canCheckGear)) {
            hiddenCableDischarged = hiddenGearDischarged = false;
            hiddenHalf = false;
            hiddenRemainder = 0;
            reduceHiddenTilt(hiddenTilt);
            return;
        }
        int cablesMelted = 0;
        int gearExploded = 0;
        if (checkCables) {
            cablesMelted = HiddenTiltDischarge.burnAttachedCables(getMachine());
            if (cablesMelted > 0) hiddenCableDischarged = true;
        }
        if (canCheckGear) {
            int exploded = HiddenTiltDischarge.explodeAttachedEnergyGear(getMachine());
            if (exploded > 0) {
                gearExploded += exploded;
                hiddenGearDischarged = true;
            }
        }
        if (cablesMelted > 0 || gearExploded > 0) {
            notifyObserverTiltDischarge(cablesMelted, gearExploded);
        }
    }

    private void notifyObserverTiltDischarge(int cablesMelted, int gearExploded) {
        if (!(getMachine().getLevel() instanceof ServerLevel sl)) {
            return;
        }
        BlockPos pos = getMachine().getPos();
        Player nearest = sl.getNearestPlayer(pos.getX() + 0.5, pos.getY() + 0.5, pos.getZ() + 0.5, 64.0, false);
        ServerPlayer nearestSp = nearest instanceof ServerPlayer sp ? sp : null;
        String machineName = getMachine().getBlockState().getBlock().getName().getString();
        String tier = getMachine() instanceof ITieredMachine tiered ? GTValues.VN[tiered.getTier()] : "";

        JsonObject payload = new JsonObject();
        payload.addProperty("machine", machineName);
        if (!tier.isEmpty()) {
            payload.addProperty("tier", tier);
        }
        payload.addProperty("cables_melted", cablesMelted);
        payload.addProperty("gear_exploded", gearExploded);
        if (nearestSp != null) {
            payload.addProperty("nearest_player", nearestSp.getGameProfile().getName());
        }

        SkufAddon.LOGGER.info(
                "[Observer] hidden tilt discharge: {} ({}) cables={} gear={} near={}",
                machineName,
                tier,
                cablesMelted,
                gearExploded,
                nearestSp != null ? nearestSp.getGameProfile().getName() : "none");

        String mishapDetail = machineName + (cablesMelted > 0 ? " расплавила кабелей: " + cablesMelted :
                (gearExploded > 0 ? " взорвала энергоблоков: " + gearExploded : " разряд тильта"));
        com.arturgpt.skufaddon.observer.ObserverEvents.recordServerMishap(nearestSp, mishapDetail);
        ObserverHttpClient.sendWorldEvent(
                sl.getServer(),
                nearestSp,
                "tilt_discharge",
                payload,
                ObserverHttpClient.EventPriority.CRITICAL,
                pos,
                sl.dimension().location().toString());
    }

    /** Mid-recipe WAITING or IDLE failureReasons. Not while actively crafting. */
    private boolean isHiddenJamActive() {
        if (isWorking()) {
            return false;
        }
        if (isWaiting()) {
            return true;
        }
        var reasons = getFailureReasons();
        return reasons != null && !reasons.isEmpty();
    }

    private HiddenTiltJam currentHiddenJam() {
        if (isWorking()) {
            return HiddenTiltJam.NONE;
        }
        if (isWaiting()) {
            Component reason = lastWaitingReason != null ? lastWaitingReason : getWaitingReason();
            return HiddenTiltJam.classify(lastTickFail, reason);
        }
        return HiddenTiltJam.classifyFailures(getFailureReasons());
    }

    private void addHiddenTilt(int amount) {
        if (amount <= 0) {
            return;
        }
        int max = SkufBalanceConfig.HIDDEN_TILT_MAX != null ? SkufBalanceConfig.HIDDEN_TILT_MAX.get() : 100;
        refreshBoost();
        int percent = vtykanie() ? fieldGainPercent : 100;
        long units = SkufTiltUtils.hiddenIncrease(amount, boosted(), false) * percent + (hiddenHalf ? 100 : 0) +
                hiddenRemainder;
        hiddenHalf = units % 200 >= 100;
        hiddenRemainder = (int) (units % 100);
        hiddenTilt = (int) Math.min(max, hiddenTilt + units / 200);
    }

    private boolean isInActiveSauna() {
        if (getMachine() instanceof ISaunaReceiver receiver) {
            ISaunaProvider sauna = receiver.getSauna();
            return sauna != null && sauna.isHot();
        }
        return false;
    }

    private void invalidateTiltRecipeCache() {
        cachedScaledRecipe = null;
        cachedSourceRecipe = null;
        cachedTiltLevel = -1;
    }

    public int getTiltLevel() {
        return tiltLevel;
    }

    public int getTicksAtMaxTilt() {
        return ticksAtMaxTilt;
    }

    public int getHiddenTilt() {
        return hiddenTilt;
    }

    /** Безопасное снижение скрытого УТ (благосклонность Бога А / диагностика). Возвращает фактически снятый объём. */
    public int reduceHiddenTilt(int amount) {
        if (amount <= 0 || hiddenTilt <= 0) {
            return 0;
        }
        int removed = Math.min(hiddenTilt, amount);
        hiddenTilt -= removed;
        if (hiddenTilt == 0) {
            recoveryCredit = 0;
            hiddenStallTicks = 0;
            hiddenPausePenaltyApplied = false;
            lastHiddenJamOrdinal = HiddenTiltJam.NONE.ordinal();
        }
        getMachine().markDirty();
        updateTiltTickSubscription();
        return removed;
    }

    /** Public test hook for Forge GameTests to drive real hidden-tilt behavior across packages. */
    public void setHiddenTiltForTest(int value) {
        this.hiddenTilt = Math.max(0, value);
        updateTiltTickSubscription();
    }

    /** Public test hook for Forge GameTests to drive real sauna cooling behavior across packages. */
    public void setTiltLevelForTest(int value) {
        this.tiltLevel = Math.max(0, value);
        updateTiltTickSubscription();
    }

    private double getTiltMultiplier() {
        return SkufTiltUtils.powerMultiplier(SkufTiltUtils.getTiltMultiplier(tiltLevel), boosted());
    }

    @Nullable
    private GTRecipe getTiltScaledRecipe(@Nullable GTRecipe recipe) {
        if (recipe == null || (tiltLevel <= 0 && !boosted())) {
            return recipe;
        }
        if (recipe == cachedSourceRecipe && tiltLevel == cachedTiltLevel && cachedBoost == boosted() &&
                cachedScaledRecipe != null) {
            return cachedScaledRecipe;
        }
        cachedSourceRecipe = recipe;
        cachedTiltLevel = tiltLevel;
        cachedBoost = boosted();
        cachedScaledRecipe = SkufTiltUtils.applyTiltToRecipe(recipe, getTiltMultiplier());
        return cachedScaledRecipe;
    }

    /**
     * Scaled recipe for UI and Jade. Internal tick logic still uses the base {@link #lastRecipe}
     * field and applies tilt scaling in {@link #handleTickRecipe(GTRecipe)}.
     */
    @Override
    @Nullable
    public GTRecipe getLastRecipe() {
        return getTiltScaledRecipe(super.getLastRecipe());
    }

    /**
     * GTCEu Jade prefixes IDLE {@code failureReasons} with red "Fail to setup recipe:".
     * Ordinary IO jams between recipes are not setup failures — hide that fancy tooltip
     * and surface the reason via {@link #getTiltStatusTooltip()} instead.
     */
    @Override
    public boolean showFancyTooltip() {
        if (isWaiting()) {
            return super.showFancyTooltip();
        }
        if (HiddenTiltJam.isIoSetupFailure(getFailureReasons())) {
            return false;
        }
        return super.showFancyTooltip();
    }

    /**
     * Status lines for machine GUI / Jade. Keep tilt/jam text off RecipeLogic
     * {@link #getFancyTooltip()} so idle IO jams do not get a false setup-fail header.
     */
    public List<Component> getTiltStatusTooltip() {
        List<Component> tooltip = new ArrayList<>();

        MetaMachine meta = getMachine();
        if (meta instanceof ITieredMachine tiered) {
            int tier = tiered.getTier();
            tooltip.add(Component.translatable(
                    "skufaddon.tooltip.voltage",
                    GTValues.V[tier],
                    GTValues.VNF[tier])
                    .withStyle(ChatFormatting.GRAY));
        }

        tooltip.add(SkufTiltUtils.getModeComponent(tiltLevel, ticksAtMaxTilt));
        if (vtykanie()) {
            tooltip.add(Component.translatable("skufaddon.end.reserve", reserveTenths / 10, reserveTenths % 10,
                    java.math.BigDecimal.valueOf(fieldGainPercent * (boosted() ? 15L : 10L), 3).stripTrailingZeros()
                            .toPlainString())
                    .withStyle(ChatFormatting.AQUA));
        }
        if (boosted()) {
            tooltip.add(Component
                    .translatable(vtykanie() ? "skufaddon.end.boost_combined" : "skufaddon.vp.boost",
                            String.format(Locale.ROOT, "%.2f", getTiltMultiplier()))
                    .withStyle(ChatFormatting.AQUA));
        }

        if (isWaiting()) {
            Component reason = lastWaitingReason != null ? lastWaitingReason : getWaitingReason();
            if (reason != null && !reason.getString().isEmpty()) {
                tooltip.add(reason.copy().withStyle(ChatFormatting.YELLOW));
            }
        } else if (HiddenTiltJam.isIoSetupFailure(getFailureReasons())) {
            for (Component reason : getFailureReasons()) {
                if (reason != null && !reason.getString().isEmpty()) {
                    tooltip.add(reason.copy().withStyle(ChatFormatting.YELLOW));
                }
            }
        }

        if (getMachine() instanceof SkufTiltMachine machine) {
            var stack = machine.fuseSlot().getStackInSlot(0);
            if (!stack.isEmpty()) {
                boolean ready = stack.is(SkufItems.CAPACITOR.get());
                tooltip.add(Component.translatable(ready ? "skufaddon.tilt.fuse_ready" : "skufaddon.tilt.fuse_spent")
                        .withStyle(ready ? ChatFormatting.GREEN : ChatFormatting.GOLD));
            }
        }
        HiddenTiltJam jam = currentHiddenJam();
        tooltip.add(Component.translatable("skufaddon.tilt.hidden_debug", hiddenTilt,
                Component.translatable("skufaddon.tilt.jam." + jam.debugKey()))
                .withStyle(ChatFormatting.DARK_PURPLE));
        return tooltip;
    }
}
