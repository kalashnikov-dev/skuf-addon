package com.arturgpt.skufaddon.common.machine.multiblock.collider;

import com.arturgpt.skufaddon.SkufAddon;

import com.gregtechceu.gtceu.api.machine.IMachineBlockEntity;

import net.minecraft.server.level.ServerLevel;

public final class MemeticCollider extends com.arturgpt.skufaddon.common.machine.multiblock.endgame.PaidBatchMachine {

    public MemeticCollider(IMachineBlockEntity holder) {
        super(holder);
    }

    @Override
    protected String outputFullKey() {
        return "skufaddon.collider.full";
    }

    @Override
    protected void completed(com.gregtechceu.gtceu.api.recipe.GTRecipe recipe) {
        if (!(getLevel() instanceof ServerLevel level)) return;
        var advancement = level.getServer().getAdvancements().getAdvancement(SkufAddon.id("first_collision"));
        if (advancement == null) return;
        var center = getPos().relative(getFrontFacing().getOpposite(), 5).above();
        for (var player : level.players()) {
            if (!player.isSpectator() && center.closerToCenterThan(player.position(), 24)) {
                player.getAdvancements().award(advancement, "collision");
            }
        }
    }
}
