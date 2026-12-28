package com.arturgpt.skufaddon.common.machine.multiblock.endgame;

import com.arturgpt.skufaddon.common.data.*;
import com.arturgpt.skufaddon.common.machine.multiblock.vp.VpNetwork;
import com.arturgpt.skufaddon.common.machine.singleblock.tilt.SkufTiltMachine;

import com.gregtechceu.gtceu.api.capability.recipe.IO;
import com.gregtechceu.gtceu.api.machine.IMachineBlockEntity;
import com.gregtechceu.gtceu.api.recipe.GTRecipe;

import com.lowdragmc.lowdraglib.syncdata.annotation.*;
import com.lowdragmc.lowdraglib.syncdata.field.ManagedFieldHolder;

import net.minecraft.core.BlockPos;
import net.minecraft.network.chat.Component;
import net.minecraft.server.level.ServerLevel;

import java.util.List;

import static com.arturgpt.skufaddon.common.config.SkufBalanceConfig.*;

public final class VillageGate extends LinkedStation {

    private static final ManagedFieldHolder STORAGE = new ManagedFieldHolder(VillageGate.class, FIELDS);
    @Persisted
    @DescSynced
    private boolean open;
    private GTRecipe key, fluids;

    public VillageGate(IMachineBlockEntity holder) {
        super(holder);
    }

    @Override
    public void onLoad() {
        super.onLoad();
        if (!isRemote()) subscribeServerTick(() -> {
            if (open && isRecipeLogicAvailable() && getLevel() instanceof ServerLevel level) {
                // Players who return after an unattended opening must still be able to finish the book.
                if (getOffsetTimer() % 40 == 0) {
                    Milestones.nearby(level, getPos(), "gate_peace");
                    Milestones.nearby(level, getPos(), "gate_open");
                }
                VillageTravel.cross(this, level);
            }
        });
    }

    @Override
    public ManagedFieldHolder getFieldHolder() {
        return STORAGE;
    }

    @Override
    public int capacity() {
        return 3;
    }

    @Override
    public int radius() {
        return GATE_RANGE.get();
    }

    @Override
    protected int cost() {
        return open ? 0 : GATE_EUT.get();
    }

    @Override
    public boolean locked() {
        return open;
    }

    public BlockPos threshold() {
        return getPos().relative(getFrontFacing().getOpposite(), 4).above();
    }

    @Override
    protected void changed() {
        elapsed = 0;
    }

    private String issue(SkufTiltMachine t) {
        if (t == null) return "offline";
        if (VpNetwork.boosted(t)) return "boost";
        if (jam(t)) return "jam";
        if (tilt(t).getTiltLevel() != 0) return "tilt";
        return tilt(t).getHiddenTilt() != 0 ? "hidden" : "calm";
    }

    @Override
    protected Component condition(SkufTiltMachine t) {
        if (t == null) return tr("offline");
        return tr("checks", tilt(t).getTiltLevel() == 0 ? "✓" : "×", tilt(t).getHiddenTilt() == 0 ? "✓" : "×",
                jam(t) ? "×" : "✓", VpNetwork.boosted(t) ? "×" : "✓");
    }

    private void prepare() {
        if (key != null) return;
        key = getRecipeType().recipeBuilder("ticket").inputItems(SkufItems.DEREVENSKIY_POKOY_SINGULARITY)
                .buildRawRecipe();
        fluids = getRecipeType().recipeBuilder("crossing").inputFluids(SkufMaterials.villageSilence.getFluid(2000))
                .inputFluids(SkufMaterials.stabilizedVibe.getFluid(64000)).buildRawRecipe();
    }

    @Override
    protected void operate(ServerLevel level) {
        if (open) {
            state(true, "open");
            return;
        }
        var targets = links();
        if (targets.length != 3) {
            state(false, "three");
            return;
        }
        for (long target : targets) {
            String issue = issue(target(target));
            if (!issue.equals("calm")) {
                state(false, issue);
                return;
            }
        }
        prepare();
        if (!matches(key)) {
            state(false, "no_key");
            return;
        }
        if (!matches(fluids)) {
            state(false, "liquids");
            return;
        }
        if (!power()) {
            state(false, "power");
            return;
        }
        if (elapsed == 0) Milestones.nearby(level, getPos(), "gate_peace");
        elapsed++;
        if (elapsed < GATE_TICKS.get()) {
            state(true, "opening");
            return;
        }
        // One synchronous commit. The key never enters the consumption recipe.
        if (!transfer(fluids, IO.IN)) {
            elapsed = GATE_TICKS.get() - 1;
            state(false, "liquids");
            return;
        }
        open = true;
        markDirty();
        state(true, "open");
        Milestones.nearby(level, getPos(), "gate_open");
    }

    @Override
    protected void stats(List<Component> lines) {
        if (open) return;
        prepare();
        lines.add(tr(matches(key) ? "key" : "no_key"));
        lines.add(tr("fluids", amount(SkufMaterials.villageSilence.getFluid(1)),
                amount(SkufMaterials.stabilizedVibe.getFluid(1))));
        lines.add(tr("progress", elapsed / 20, GATE_TICKS.get() / 20));
    }
}
