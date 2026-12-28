package com.arturgpt.skufaddon.common.machine.multiblock.endgame;

import com.arturgpt.skufaddon.common.machine.singleblock.tilt.*;

import com.gregtechceu.gtceu.api.capability.recipe.*;
import com.gregtechceu.gtceu.api.machine.*;
import com.gregtechceu.gtceu.api.machine.feature.multiblock.IMaintenanceMachine;
import com.gregtechceu.gtceu.api.machine.multiblock.WorkableElectricMultiblockMachine;
import com.gregtechceu.gtceu.api.machine.trait.RecipeLogic;
import com.gregtechceu.gtceu.api.recipe.*;
import com.gregtechceu.gtceu.common.machine.multiblock.part.FluidHatchPartMachine;

import com.lowdragmc.lowdraglib.syncdata.annotation.*;
import com.lowdragmc.lowdraglib.syncdata.field.ManagedFieldHolder;

import net.minecraft.core.BlockPos;
import net.minecraft.nbt.CompoundTag;
import net.minecraft.network.chat.Component;
import net.minecraft.server.level.ServerLevel;
import net.minecraftforge.fluids.FluidStack;

import java.util.*;

public abstract class LinkedStation extends WorkableElectricMultiblockMachine {

    protected static final ManagedFieldHolder FIELDS = new ManagedFieldHolder(LinkedStation.class,
            WorkableElectricMultiblockMachine.MANAGED_FIELD_HOLDER);
    @Persisted
    @DescSynced
    private CompoundTag network = new CompoundTag();
    @Persisted
    @DescSynced
    protected int elapsed;
    protected String reason = "idle";

    protected LinkedStation(IMachineBlockEntity holder) {
        super(holder);
    }

    public int elapsed() {
        return elapsed;
    }

    public abstract int radius();

    public abstract int capacity();

    protected abstract void operate(ServerLevel level);

    protected abstract int cost();

    protected abstract void stats(List<Component> lines);

    protected boolean locked() {
        return false;
    }

    protected void changed() {}

    public long[] links() {
        return network.getLongArray("targets");
    }

    protected boolean inRange(BlockPos p) {
        return getPos().distSqr(p) <= (double) radius() * radius();
    }

    public Component toggle(BlockPos p) {
        if (locked()) return tr("open");

        var positions = new LinkedHashSet<Long>();
        for (long l : links()) positions.add(l);
        boolean add = !positions.remove(p.asLong());
        if (add) {
            if (!inRange(p)) return tr("range", radius());
            if (positions.size() >= capacity()) return tr("full", capacity());
            if (target(p.asLong()) == null) return tr("offline");
            positions.add(p.asLong());
        }
        replace(positions.stream().mapToLong(Long::longValue).toArray());
        return tr(add ? "linked" : "removed", positions.size(), capacity());
    }

    public Component clearLinks() {
        if (locked()) return tr("open");
        if (links().length > 0) replace(new long[0]);
        return tr("cleared");
    }

    private void replace(long[] values) {
        var next = new CompoundTag();
        next.putLongArray("targets", values);
        network = next;
        changed();
        markDirty();
    }

    protected SkufTiltMachine target(long packed) {
        var pos = BlockPos.of(packed);
        if (!(getLevel() instanceof ServerLevel level) || !inRange(pos) || !level.isLoaded(pos) ||
                !level.shouldTickBlocksAt(pos))
            return null;
        return MetaMachine.getMachine(level, pos) instanceof SkufTiltMachine t && !t.isInValid() ? t : null;
    }

    public static Component tr(String id, Object... args) {
        return Component.translatable("skufaddon.end." + id, args);
    }

    protected static SkufTiltRecipeLogic tilt(SkufTiltMachine t) {
        return (SkufTiltRecipeLogic) t.getRecipeLogic();
    }

    protected static boolean jam(SkufTiltMachine t) {
        return tilt(t).productionBlocked();
    }

    protected boolean maintained() {
        for (var part : getParts())
            if (part instanceof IMaintenanceMachine hatch && hatch.getNumMaintenanceProblems() >= 6) return false;
        return true;
    }

    protected int amount(FluidStack fluid) {
        int n = 0;
        for (var part : getParts()) if (part instanceof FluidHatchPartMachine hatch)
            for (int i = 0; i < hatch.tank.getTanks(); i++) {
                var stored = hatch.tank.getFluidInTank(i);
                if (stored.isFluidEqual(fluid)) n += stored.getAmount();
            }
        return n;
    }

    protected boolean matches(GTRecipe recipe) {
        return RecipeHelper.matchRecipe(this, recipe).isSuccess();
    }

    protected boolean transfer(GTRecipe recipe, IO io) {
        return RecipeHelper.handleRecipeIO(this, recipe, io, recipeLogic.getChanceCaches()).isSuccess();
    }

    @Override
    public boolean canVoidRecipeOutputs(RecipeCapability<?> capability) {
        return false;
    }

    protected boolean power() {
        int needed = cost();
        return energyContainer != null && energyContainer.getEnergyStored() >= needed &&
                energyContainer.removeEnergy(needed) == needed;
    }

    protected void state(boolean active, String why) {
        reason = why;
        if (!recipeLogic.isSuspend())
            recipeLogic.setStatus(active ? RecipeLogic.Status.WORKING : RecipeLogic.Status.IDLE);
    }

    @Override
    protected RecipeLogic createRecipeLogic(Object... args) {
        return new RecipeLogic(this) {

            @Override
            public void serverTick() {
                if (!isWorkingEnabled() || !isRecipeLogicAvailable() || !(getLevel() instanceof ServerLevel level))
                    return;
                if (!locked() && !maintained()) {
                    state(false, "maintenance");
                    return;
                }
                operate(level);
            }

            @Override
            public void setWorkingEnabled(boolean on) {
                setSuspendAfterFinish(false);
                setStatus(on ? Status.IDLE : Status.SUSPEND);
            }
        };
    }

    protected Component condition(SkufTiltMachine t) {
        return tr(jam(t) ? "jam" : tilt(t).isWorking() ? "running" : "idle");
    }

    @Override
    public void addDisplayText(List<Component> lines) {
        if (!isFormed()) {
            super.addDisplayText(lines);
            return;
        }
        if (isRemote()) return;
        var positions = links();
        lines.add(tr(locked() ? "open" : !isWorkingEnabled() ? "paused" : reason));
        if (locked()) return;
        lines.add(tr("draw", recipeLogic.isWorking() ? cost() : 0, cost()));
        stats(lines);
        lines.add(tr("channels", positions.length, capacity(), radius()));
        for (long pos : positions) {
            var machine = target(pos);
            lines.add(Component.literal(BlockPos.of(pos).toShortString() + " · ")
                    .append(machine == null ? tr("offline") : condition(machine)));
        }
        lines.add(tr("controls"));
    }

    @Override
    public void onStructureInvalid() {
        super.onStructureInvalid();
        reason = "idle";
    }

    @Override
    public void onPartUnload() {
        super.onPartUnload();
        if (recipeLogic.isWorking()) state(false, "offline");
    }
}
