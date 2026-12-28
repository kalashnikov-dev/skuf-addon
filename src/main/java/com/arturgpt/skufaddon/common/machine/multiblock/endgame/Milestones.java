package com.arturgpt.skufaddon.common.machine.multiblock.endgame;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.core.BlockPos;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;

public final class Milestones {

    private Milestones() {}

    public static void nearby(ServerLevel level, BlockPos center, String key) {
        for (var p : level.players())
            if (!p.isSpectator() && center.closerToCenterThan(p.position(), 32)) grant(p, key);
    }

    public static boolean grant(ServerPlayer p, String key) {
        var a = p.getServer().getAdvancements().getAdvancement(SkufAddon.id(key));
        return a != null && !p.getAdvancements().getOrStartProgress(a).isDone() &&
                p.getAdvancements().award(a, "complete");
    }
}
