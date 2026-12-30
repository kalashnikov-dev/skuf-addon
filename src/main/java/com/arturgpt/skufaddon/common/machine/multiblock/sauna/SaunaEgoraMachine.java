package com.arturgpt.skufaddon.common.machine.multiblock.sauna;

import com.arturgpt.skufaddon.api.machine.ISaunaProvider;
import com.arturgpt.skufaddon.api.machine.ISaunaReceiver;
import com.arturgpt.skufaddon.common.config.SkufBalanceConfig;

import com.gregtechceu.gtceu.api.GTValues;
import com.gregtechceu.gtceu.api.capability.IEnergyContainer;
import com.gregtechceu.gtceu.api.capability.recipe.EURecipeCapability;
import com.gregtechceu.gtceu.api.capability.recipe.FluidRecipeCapability;
import com.gregtechceu.gtceu.api.capability.recipe.IO;
import com.gregtechceu.gtceu.api.machine.IMachineBlockEntity;
import com.gregtechceu.gtceu.api.machine.feature.multiblock.IDisplayUIMachine;
import com.gregtechceu.gtceu.api.machine.feature.multiblock.IMaintenanceMachine;
import com.gregtechceu.gtceu.api.machine.feature.multiblock.IMultiPart;
import com.gregtechceu.gtceu.api.machine.multiblock.WorkableElectricMultiblockMachine;
import com.gregtechceu.gtceu.api.machine.multiblock.WorkableMultiblockMachine;
import com.gregtechceu.gtceu.api.machine.trait.RecipeHandlerList;
import com.gregtechceu.gtceu.api.machine.trait.RecipeLogic;
import com.gregtechceu.gtceu.api.misc.EnergyContainerList;
import com.gregtechceu.gtceu.api.transfer.fluid.FluidHandlerList;
import com.gregtechceu.gtceu.common.machine.electric.HullMachine;
import com.gregtechceu.gtceu.common.machine.multiblock.part.DiodePartMachine;
import com.gregtechceu.gtceu.utils.GTUtil;

import com.lowdragmc.lowdraglib.syncdata.field.ManagedFieldHolder;

import net.minecraft.ChatFormatting;
import net.minecraft.core.Direction;
import net.minecraft.network.chat.Component;
import net.minecraft.network.chat.HoverEvent;
import net.minecraft.network.chat.Style;
import net.minecraftforge.fluids.capability.IFluidHandler;

import com.google.common.collect.Sets;
import it.unimi.dsi.fastutil.longs.Long2ObjectMap;
import it.unimi.dsi.fastutil.longs.Long2ObjectMaps;
import org.jetbrains.annotations.Nullable;

import java.util.ArrayList;
import java.util.Collection;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/**
 * Controller for the Sauna Egora multiblock. Acts as an {@link ISaunaProvider}: while the structure
 * is hot and running it lowers the tilt level of any {@link ISaunaReceiver} tilt machines that were
 * found inside its cavity when the structure formed.
 */
public class SaunaEgoraMachine extends WorkableElectricMultiblockMachine implements ISaunaProvider, IDisplayUIMachine {

    protected static final ManagedFieldHolder MANAGED_FIELD_HOLDER = new ManagedFieldHolder(
            SaunaEgoraMachine.class, WorkableMultiblockMachine.MANAGED_FIELD_HOLDER);

    @Nullable
    private EnergyContainerList inputEnergyContainers;

    @Nullable
    private FluidHandlerList inputFluidHandlers;

    @Nullable
    private FluidHandlerList outputFluidHandlers;

    @Nullable
    private Set<ISaunaReceiver> saunaReceivers;

    public SaunaEgoraMachine(IMachineBlockEntity holder) {
        super(holder);
    }

    @Override
    public ManagedFieldHolder getFieldHolder() {
        return MANAGED_FIELD_HOLDER;
    }

    @Override
    protected RecipeLogic createRecipeLogic(Object... args) {
        return new SaunaEgoraLogic(this);
    }

    @Override
    public SaunaEgoraLogic getRecipeLogic() {
        return (SaunaEgoraLogic) super.getRecipeLogic();
    }

    @Override
    public void onStructureFormed() {
        super.onStructureFormed();
        initializeAbilities();
        bindReceivers();
        getRecipeLogic().setDuration(400);
    }

    @Override
    public void onStructureInvalid() {
        super.onStructureInvalid();
        this.inputEnergyContainers = null;
        this.inputFluidHandlers = null;
        this.outputFluidHandlers = null;
        getRecipeLogic().setEnergyContainer(null);
        getRecipeLogic().setInputFluidHandler(null);
        getRecipeLogic().setOutputFluidHandler(null);
        getRecipeLogic().setMaintenanceMachine(null);
        getRecipeLogic().resetHeatAmount();
        unbindReceivers();
    }

    private void bindReceivers() {
        if (saunaReceivers != null) {
            saunaReceivers.forEach(receiver -> receiver.setSauna(null));
            saunaReceivers = null;
        }
        Set<ISaunaReceiver> receivers = getMultiblockState().getMatchContext()
                .getOrCreate("saunaReceiver", Sets::newHashSet);
        this.saunaReceivers = new HashSet<>(receivers);
        this.saunaReceivers.forEach(receiver -> receiver.setSauna(this));
    }

    @Override
    public void removeReceiver(ISaunaReceiver receiver) {
        if (saunaReceivers != null && saunaReceivers.remove(receiver)) {
            receiver.setSauna(null);
        }
    }

    private void unbindReceivers() {
        if (saunaReceivers != null) {
            saunaReceivers.forEach(receiver -> receiver.setSauna(null));
            saunaReceivers = null;
        }
    }

    @Override
    public boolean shouldAddPartToController(IMultiPart part) {
        var cache = getMultiblockState().getCache();
        for (Direction side : GTUtil.DIRECTIONS) {
            if (!cache.contains(part.self().getPos().relative(side))) {
                return true;
            }
        }
        return false;
    }

    protected void initializeAbilities() {
        getRecipeLogic().setMaintenanceMachine(null);
        List<IEnergyContainer> energyContainers = new ArrayList<>();
        List<IFluidHandler> fluidInputHandlers = new ArrayList<>();
        List<IFluidHandler> fluidOutputHandlers = new ArrayList<>();
        Long2ObjectMap<IO> ioMap = getMultiblockState().getMatchContext()
                .getOrCreate("ioMap", Long2ObjectMaps::emptyMap);
        for (IMultiPart part : getParts()) {
            if (isPartIgnored(part)) continue;
            IO io = ioMap.getOrDefault(part.self().getPos().asLong(), IO.BOTH);
            if (io != IO.NONE && io != IO.OUT) {
                for (RecipeHandlerList handlerList : part.getRecipeHandlers()) {
                    if (!handlerList.isValid(io)) continue;
                    handlerList.getCapability(EURecipeCapability.CAP).stream()
                            .filter(IEnergyContainer.class::isInstance)
                            .map(IEnergyContainer.class::cast)
                            .forEach(energyContainers::add);
                    handlerList.getCapability(FluidRecipeCapability.CAP).stream()
                            .filter(IFluidHandler.class::isInstance)
                            .map(IFluidHandler.class::cast)
                            .forEach(fluidInputHandlers::add);
                }
            }
            if (io != IO.NONE && io != IO.IN) {
                for (RecipeHandlerList handlerList : part.getRecipeHandlers()) {
                    if (!handlerList.isValid(io)) continue;
                    handlerList.getCapability(FluidRecipeCapability.CAP).stream()
                            .filter(IFluidHandler.class::isInstance)
                            .map(IFluidHandler.class::cast)
                            .forEach(fluidOutputHandlers::add);
                }
            }
            if (part instanceof IMaintenanceMachine maintenanceMachine) {
                getRecipeLogic().setMaintenanceMachine(maintenanceMachine);
            }
        }
        this.inputEnergyContainers = new EnergyContainerList(energyContainers);
        this.inputFluidHandlers = fluidInputHandlers.isEmpty() ? null : new FluidHandlerList(fluidInputHandlers);
        this.outputFluidHandlers = fluidOutputHandlers.isEmpty() ? null : new FluidHandlerList(fluidOutputHandlers);
        getRecipeLogic().setEnergyContainer(this.inputEnergyContainers);
        getRecipeLogic().setInputFluidHandler(this.inputFluidHandlers);
        getRecipeLogic().setOutputFluidHandler(this.outputFluidHandlers);
        this.tier = Math.min(GTValues.MAX, GTUtil.getFloorTierByVoltage(getMaxVoltage()));
    }

    private static boolean isPartIgnored(IMultiPart part) {
        if (part instanceof DiodePartMachine) return true;
        return part instanceof HullMachine;
    }

    public void applyHeatDelta(int amount) {
        getRecipeLogic().adjustHeatAmount(amount);
    }

    @Override
    public boolean isHot() {
        return getRecipeLogic().getHeatAmount() >= SaunaEgoraLogic.HEAT_AMOUNT_THRESHOLD;
    }

    @Override
    public boolean isCooling() {
        return isFormed() && isHot() && getRecipeLogic().isWorking();
    }

    public int getSaunaReceiverCount() {
        return saunaReceivers != null ? saunaReceivers.size() : 0;
    }

    private int fluidBonusPerSecond() {
        return Math.max(0, getTier() - GTValues.EV) * SkufBalanceConfig.SAUNA_STEAM_BONUS_PER_TIER_MB.get() +
                getSaunaReceiverCount() * SkufBalanceConfig.SAUNA_STEAM_BONUS_PER_TILT_MACHINE_MB.get();
    }

    public int getWarmVibeSteamAmountPerCycle() {
        return getWarmVibeSteamRatePerSecond() * SaunaEgoraLogic.FLUID_PRODUCTION_INTERVAL / 20;
    }

    public int getWarmVibeSteamRatePerSecond() {
        return SkufBalanceConfig.SAUNA_BASE_STEAM_PRODUCE_MB.get() + fluidBonusPerSecond();
    }

    /** Water due for the next paid tick, including fractional credit. */
    public int getWaterAmountPerTick() {
        return getRecipeLogic().waterForTick(getWaterRatePerSecond());
    }

    public int getWaterRatePerSecond() {
        return SkufBalanceConfig.SAUNA_BASE_WATER_CONSUME_MB.get() + fluidBonusPerSecond();
    }

    @Override
    public void addDisplayText(List<Component> textList) {
        if (isFormed()) {
            long maxVoltage = getMaxVoltage();
            if (maxVoltage > 0) {
                String voltageName = GTValues.VNF[GTUtil.getFloorTierByVoltage(maxVoltage)];
                textList.add(Component.translatable("gtceu.multiblock.max_energy_per_tick", maxVoltage, voltageName));
            }

            if (!isWorkingEnabled()) {
                textList.add(Component.translatable("gtceu.multiblock.work_paused"));
            } else if (recipeLogic.isWaiting()) {
                textList.add(Component.translatable("gtceu.multiblock.waiting").withStyle(ChatFormatting.RED));
                textList.addAll(recipeLogic.getFancyTooltip());
            } else if (recipeLogic.isWorking()) {
                textList.add(Component.translatable("gtceu.multiblock.running"));
                int currentProgress = (int) (recipeLogic.getProgressPercent() * 100);
                double maxInSec = recipeLogic.getDuration() / 20.0d;
                double currentInSec = recipeLogic.getProgress() / 20.0d;
                textList.add(Component.translatable("gtceu.multiblock.progress",
                        String.format("%.2f", currentInSec), String.format("%.2f", maxInSec), currentProgress));
            } else {
                textList.add(Component.translatable("gtceu.multiblock.idling"));
            }

            if (isCooling()) {
                textList.add(Component.translatable("skufaddon.multiblock.sauna_egora.hot"));
                textList.add(Component.translatable("skufaddon.multiblock.sauna_egora.steam_rate",
                        getWarmVibeSteamRatePerSecond()));
            } else if (recipeLogic.isWorking()) {
                textList.add(Component.translatable("skufaddon.multiblock.sauna_egora.cold"));
            }
            textList.add(Component.translatable("skufaddon.multiblock.sauna_egora.heat_amount",
                    getRecipeLogic().getHeatAmount()));
        } else {
            Component tooltip = Component.translatable("gtceu.multiblock.invalid_structure.tooltip")
                    .withStyle(ChatFormatting.GRAY);
            textList.add(Component.translatable("gtceu.multiblock.invalid_structure")
                    .withStyle(Style.EMPTY.withColor(ChatFormatting.RED)
                            .withHoverEvent(new HoverEvent(HoverEvent.Action.SHOW_TEXT, tooltip))));
        }
    }

    @Override
    public long getMaxVoltage() {
        if (inputEnergyContainers == null) return GTValues.V[GTValues.EV];
        return inputEnergyContainers.getInputVoltage();
    }

    @Override
    public boolean keepSubscribing() {
        return true;
    }

    // The sauna is never paused; it runs whenever powered.
    @Override
    public boolean isWorkingEnabled() {
        return true;
    }

    @Override
    public void setWorkingEnabled(boolean ignored) {}

    @Nullable
    public EnergyContainerList getInputEnergyContainers() {
        return inputEnergyContainers;
    }

    @Nullable
    public FluidHandlerList getInputFluidHandlers() {
        return inputFluidHandlers;
    }

    @Nullable
    public FluidHandlerList getOutputFluidHandlers() {
        return outputFluidHandlers;
    }

    @Nullable
    public Collection<ISaunaReceiver> getSaunaReceivers() {
        return saunaReceivers;
    }
}
