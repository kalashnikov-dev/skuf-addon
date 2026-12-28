package com.arturgpt.skufaddon.common.machine.multiblock.endgame;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.common.machine.singleblock.tilt.SkufTiltRecipeLogic;

import net.minecraft.server.level.ServerLevel;
import net.minecraftforge.event.TickEvent;
import net.minecraftforge.event.level.LevelEvent;
import net.minecraftforge.eventbus.api.SubscribeEvent;
import net.minecraftforge.fml.common.Mod;

import java.util.*;

import static com.arturgpt.skufaddon.common.config.SkufBalanceConfig.VT_RADIUS;

/** Index only live machine traits. Recompute distances on membership/radius changes, never read chunks. */
@Mod.EventBusSubscriber(modid = SkufAddon.MOD_ID)
public final class VtykanieFields {

    private static final Map<ServerLevel, VtykanieFields> LEVELS = new IdentityHashMap<>();
    private final Set<SilenceTransmitter> towers = new HashSet<>();
    private final Set<SkufTiltRecipeLogic> machines = new HashSet<>();
    private final Map<SkufTiltRecipeLogic, List<SilenceTransmitter>> coverage = new HashMap<>();
    private int radius;

    static VtykanieFields of(ServerLevel level) {
        return LEVELS.computeIfAbsent(level, key -> new VtykanieFields());
    }

    public static void register(SkufTiltRecipeLogic machine) {
        if (machine.getMachine().getLevel() instanceof ServerLevel level) {
            var index = of(level);
            if (index.machines.add(machine)) index.index(machine);
        }
    }

    public static void unregister(SkufTiltRecipeLogic machine) {
        if (machine.getMachine().getLevel() instanceof ServerLevel level) {
            var index = LEVELS.get(level);
            if (index != null) {
                index.machines.remove(machine);
                index.coverage.remove(machine);
            }
            machine.setVtykanie(false);
        }
    }

    private void index(SkufTiltRecipeLogic machine) {
        for (var tower : towers) {
            if (tower.covers(machine.getMachine().getPos()))
                coverage.computeIfAbsent(machine, k -> new ArrayList<>()).add(tower);
        }
    }

    void add(SilenceTransmitter tower) {
        if (towers.add(tower)) radius = -1;
    }

    static void detach(ServerLevel level, SilenceTransmitter tower) {
        var index = LEVELS.get(level);
        if (index != null) index.remove(tower);
    }

    private void remove(SilenceTransmitter tower) {
        if (!towers.remove(tower)) return;
        coverage.entrySet().removeIf(entry -> {
            var sources = entry.getValue();
            if (sources.remove(tower))
                entry.getKey().setVtykanie(sources.stream().anyMatch(SilenceTransmitter::fieldActive));
            return sources.isEmpty();
        });
    }

    @SubscribeEvent
    public static void unload(LevelEvent.Unload event) {
        if (event.getLevel() instanceof ServerLevel level) LEVELS.remove(level);
    }

    @SubscribeEvent
    public static void beforeMachines(TickEvent.LevelTickEvent event) {
        if (event.phase == TickEvent.Phase.START && event.level instanceof ServerLevel level) {
            var index = LEVELS.get(level);
            if (index != null) index.tick(level);
        }
    }

    void tick(ServerLevel level) {
        if (towers.isEmpty()) return;
        if (radius != VT_RADIUS.get()) {
            radius = VT_RADIUS.get();
            coverage.clear();
            machines.forEach(this::index);
            for (var machine : machines) if (!coverage.containsKey(machine)) machine.setVtykanie(false);
        }
        // Pay once per tower before any GT tick, regardless of controller/consumer tick order.
        for (var tower : towers) tower.payField(level, radius);
        coverage.forEach((machine, sources) -> {
            boolean active = false, jammed = false;
            for (var tower : sources) {
                if (!tower.fieldActive()) continue;
                if (!active) jammed = machine.productionBlocked();
                active = true;
                tower.count(jammed);
            }
            machine.setVtykanie(active);
        });
        for (var tower : towers) tower.publish(level);
    }
}
