package com.arturgpt.skufaddon.common.machine.multiblock.endgame;

import com.gregtechceu.gtceu.api.capability.recipe.IO;
import com.gregtechceu.gtceu.api.capability.recipe.RecipeCapability;
import com.gregtechceu.gtceu.api.machine.IMachineBlockEntity;
import com.gregtechceu.gtceu.api.machine.feature.IDropSaveMachine;
import com.gregtechceu.gtceu.api.machine.multiblock.WorkableElectricMultiblockMachine;
import com.gregtechceu.gtceu.api.machine.trait.RecipeLogic;
import com.gregtechceu.gtceu.api.recipe.RecipeHelper;

import com.lowdragmc.lowdraglib.syncdata.annotation.DescSynced;
import com.lowdragmc.lowdraglib.syncdata.field.ManagedFieldHolder;

import net.minecraft.nbt.CompoundTag;
import net.minecraft.network.chat.Component;

import java.util.Collections;

public abstract class PaidBatchMachine extends WorkableElectricMultiblockMachine implements IDropSaveMachine {

    protected static final ManagedFieldHolder FIELDS = new ManagedFieldHolder(PaidBatchMachine.class,
            WorkableElectricMultiblockMachine.MANAGED_FIELD_HOLDER);
    @DescSynced
    private long collisionTick = -1;

    public PaidBatchMachine(IMachineBlockEntity holder) {
        super(holder);
    }

    @Override
    public ManagedFieldHolder getFieldHolder() {
        return FIELDS;
    }

    @Override
    public boolean savePickClone() {
        return false;
    }

    @Override
    public boolean saveBreak() {
        return recipeLogic.getDuration() > 0 && recipeLogic.getLastRecipe() != null;
    }

    // Only the already paid batch travels with a harvested controller. Never copy parts, covers,
    // owner, formation flags or the last flash into a different installation.
    @Override
    public void saveToItem(CompoundTag tag) {
        if (!saveBreak()) return;
        var state = new CompoundTag();
        holder.saveManagedPersistentData(state, false);
        if (state.contains("recipeLogic")) tag.put("recipeLogic", state.get("recipeLogic"));
    }

    @Override
    public void loadFromItem(CompoundTag tag) {
        if (!tag.contains("recipeLogic")) return;
        var state = new CompoundTag();
        state.put("recipeLogic", tag.get("recipeLogic").copy());
        holder.loadManagedPersistentData(state);
        recipeLogic.updateTickSubscription();
    }

    public long collisionTick() {
        return collisionTick;
    }

    @Override
    public void setVoidingMode(VoidingMode mode) {
        // Keep the GT selector consistent with the two guaranteed outputs.
        super.setVoidingMode(VoidingMode.VOID_NONE);
    }

    @Override
    public boolean canVoidRecipeOutputs(RecipeCapability<?> capability) {
        return false;
    }

    @Override
    protected RecipeLogic createRecipeLogic(Object... args) {
        return new BatchLogic(this);
    }

    @Override
    public void onStructureInvalid() {
        collisionTick = -1;
        super.onStructureInvalid();
    }

    @Override
    public void onPartUnload() {
        super.onPartUnload();
        collisionTick = -1;
        if (recipeLogic.isWorking()) recipeLogic.setStatus(RecipeLogic.Status.WAITING);
    }

    protected boolean productionPowered() {
        return true;
    }

    protected String outputFullKey() {
        return "skufaddon.end.output";
    }

    protected abstract void completed(com.gregtechceu.gtceu.api.recipe.GTRecipe recipe);

    private static final class BatchLogic extends RecipeLogic {

        private final PaidBatchMachine machine;

        private BatchLogic(PaidBatchMachine machine) {
            super(machine);
            this.machine = machine;
        }

        @Override
        public void serverTick() {
            if (!machine.productionPowered()) {
                if (isWorking()) setWaiting(Component.translatable("skufaddon.end.power"));
                return;
            }
            super.serverTick();
        }

        @Override
        public void resetRecipeLogic() {
            // GT invalidates the structure after detaching parts. Keep the paid recipe in GT's persisted
            // fields until the same controller reforms. A normal reset on a formed machine still works.
            if (!machine.isFormed() && lastRecipe != null && duration > 0) {
                if (isWorking()) setStatus(Status.WAITING);
                updateTickSubscription();
                return;
            }
            super.resetRecipeLogic();
        }

        @Override
        public void onRecipeFinish() {
            if (lastRecipe == null || !machine.isRecipeLogicAvailable()) return;
            // GT checks both outputs before consuming inputs. Repeat just the output simulation in case
            // automation occupied a slot in the meantime. At duration GT retries without drawing EU.
            var result = RecipeHelper.handleRecipe(machine, lastRecipe, IO.OUT, lastRecipe.outputs,
                    Collections.emptyMap(), false, true);
            if (!result.isSuccess()) {
                setWaiting(Component.translatable(machine.outputFullKey()));
                return;
            }
            var paid = lastRecipe;
            super.onRecipeFinish();
            if (machine.getLevel() != null) {
                machine.collisionTick = machine.getLevel().getGameTime();
            }
            machine.completed(paid);
        }
    }
}
