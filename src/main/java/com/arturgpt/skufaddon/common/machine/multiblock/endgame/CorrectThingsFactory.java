package com.arturgpt.skufaddon.common.machine.multiblock.endgame;

import com.gregtechceu.gtceu.api.GTValues;
import com.gregtechceu.gtceu.api.capability.recipe.*;
import com.gregtechceu.gtceu.api.machine.*;
import com.gregtechceu.gtceu.api.recipe.*;
import com.gregtechceu.gtceu.api.recipe.content.ContentModifier;
import com.gregtechceu.gtceu.api.recipe.modifier.*;
import com.gregtechceu.gtceu.common.item.IntCircuitBehaviour;
import com.gregtechceu.gtceu.common.machine.multiblock.part.ItemBusPartMachine;

import com.lowdragmc.lowdraglib.syncdata.annotation.DescSynced;
import com.lowdragmc.lowdraglib.syncdata.field.ManagedFieldHolder;

import net.minecraft.network.chat.Component;
import net.minecraft.server.level.ServerLevel;

import java.util.*;

import static com.arturgpt.skufaddon.common.config.SkufBalanceConfig.FACTORY_PARALLELS;
import static com.arturgpt.skufaddon.common.machine.multiblock.endgame.LinkedStation.tr;

public final class CorrectThingsFactory extends PaidBatchMachine {

    private static final ManagedFieldHolder STORAGE = new ManagedFieldHolder(CorrectThingsFactory.class, FIELDS);
    @DescSynced
    private boolean powered;
    @DescSynced
    private int load;

    public CorrectThingsFactory(IMachineBlockEntity holder) {
        super(holder);
    }

    @Override
    public ManagedFieldHolder getFieldHolder() {
        return STORAGE;
    }

    public int load() {
        return load;
    }

    public boolean powered() {
        return powered;
    }

    @Override
    public void onLoad() {
        super.onLoad();
        if (!isRemote()) subscribeServerTick(() -> {
            if (getOffsetTimer() % 5 != 0) return;
            if (isFormed() && getOffsetTimer() % 40 == 0 && getLevel() instanceof ServerLevel level)
                Milestones.nearby(level, getPos(), "factory_built");
            powered = isFormed() && energyContainer != null &&
                    energyContainer.getEnergyStored() >= GTValues.VA[GTValues.UV];
            load = isFormed() && recipeLogic.isWorking() && recipeLogic.getLastRecipe() != null ?
                    recipeLogic.getLastRecipe().parallels : 0;
        });
    }

    @Override
    public void onStructureFormed() {
        super.onStructureFormed();
        if (getLevel() instanceof ServerLevel level) Milestones.nearby(level, getPos(), "factory_built");
    }

    public static ModifierFunction parallel(MetaMachine machine, GTRecipe recipe) {
        int n = ParallelLogic.getParallelAmount(machine, recipe, FACTORY_PARALLELS.get());
        if (n < 1) return ModifierFunction.cancel(Component.translatable("skufaddon.end.parallel_fail"));
        if (n == 1) return ModifierFunction.IDENTITY;
        return ModifierFunction.builder().modifyAllContents(ContentModifier.multiplier(n)).eutMultiplier(n).parallels(n)
                .build();
    }

    @Override
    protected void completed(GTRecipe recipe) {
        if (!(getLevel() instanceof ServerLevel level)) return;
        Milestones.nearby(level, getPos(), "factory_cycle");
        switch (recipe.data.getInt("program")) {
            case 3 -> Milestones.nearby(level, getPos(), "factory_seal");
            case 5 -> Milestones.nearby(level, getPos(), "factory_mass");
        }
    }

    private int selected() {
        for (var part : getParts())
            if (part instanceof ItemBusPartMachine bus && bus.getCircuitInventory().getSlots() > 0) {
                for (var inv : List.of(bus.getCircuitInventory(), bus.getInventory()))
                    for (int i = 0; i < inv.getSlots(); i++) {
                        var stack = inv.getStackInSlot(i);
                        if (IntCircuitBehaviour.isIntegratedCircuit(stack))
                            return IntCircuitBehaviour.getCircuitConfiguration(stack);
                    }
            }
        return 0;
    }

    @Override
    public void addDisplayText(List<Component> lines) {
        super.addDisplayText(lines);
        if (!isFormed() || isRemote()) return;
        lines.add(tr(powered ? "heart" : "power"));
        var paid = recipeLogic.getDuration() > 0 ? recipeLogic.getLastRecipe() : null;
        int n = paid == null ? selected() : paid.data.getInt("program");
        if (n < 1 || n > 5) {
            lines.add(tr("choose"));
            return;
        }
        lines.add(tr("program", n, tr("p" + n), paid == null ? 0 : paid.parallels, FACTORY_PARALLELS.get()));
        if (paid != null) {
            lines.add(tr("draw", recipeLogic.isWorking() ? paid.getInputEUt().getTotalEU() : 0,
                    paid.getInputEUt().getTotalEU()));
            if (recipeLogic.isWaiting() && recipeLogic.getWaitingReason() != null)
                lines.add(recipeLogic.getWaitingReason());
            return;
        }
        for (var r : getLevel().getRecipeManager().getAllRecipesFor(getRecipeType())) {
            if (r.data.getInt("program") != n) continue;
            for (var entry : r.inputs.entrySet()) for (var c : entry.getValue()) {
                var cap = entry.getKey();
                if (RecipeHelper
                        .handleRecipe(this, r, IO.IN, Map.of(cap, List.of(c)), Collections.emptyMap(), false, true)
                        .isSuccess())
                    continue;
                if (cap == ItemRecipeCapability.CAP) {
                    var items = ItemRecipeCapability.CAP.of(c.content).getItems();
                    if (items.length > 0 && !IntCircuitBehaviour.isIntegratedCircuit(items[0]))
                        lines.add(tr("missing", items[0].getHoverName(), items[0].getCount()));
                } else if (cap == FluidRecipeCapability.CAP) {
                    var fluids = FluidRecipeCapability.CAP.of(c.content).getStacks();
                    if (fluids.length > 0) lines.add(tr("missing", fluids[0].getDisplayName(), fluids[0].getAmount()));
                }
            }
            if (!RecipeHelper.handleRecipe(this, r, IO.OUT, r.outputs, Collections.emptyMap(), false, true).isSuccess())
                lines.add(tr("output"));
        }
    }
}
