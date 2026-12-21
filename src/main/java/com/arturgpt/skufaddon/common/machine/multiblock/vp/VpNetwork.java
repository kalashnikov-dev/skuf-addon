package com.arturgpt.skufaddon.common.machine.multiblock.vp;

import com.arturgpt.skufaddon.common.machine.singleblock.tilt.SkufTiltMachine;

import com.gregtechceu.gtceu.api.machine.MetaMachine;

import net.minecraft.core.BlockPos;
import net.minecraft.nbt.CompoundTag;
import net.minecraft.nbt.ListTag;
import net.minecraft.nbt.Tag;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.level.saveddata.SavedData;

import org.jetbrains.annotations.Nullable;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** One authoritative graph per dimension. No references to chunks or machine instances are retained. */
public final class VpNetwork extends SavedData {

    private static final String KEY = "skufaddon_vp";
    private final Map<BlockPos, Link> links = new LinkedHashMap<>();
    private final Map<BlockPos, Link> targets = new HashMap<>();
    private final Map<BlockPos, List<Link>> controllers = new HashMap<>();

    public static final class Link {

        final BlockPos relay;
        @Nullable
        BlockPos controller;
        @Nullable
        BlockPos target;
        String targetName = "";
        boolean enabled = true;

        Link(BlockPos pos) {
            relay = pos.immutable();
        }
    }

    public static VpNetwork get(ServerLevel level) {
        return level.getDataStorage().computeIfAbsent(VpNetwork::load, VpNetwork::new, KEY);
    }

    @Nullable
    static MetaMachine loaded(ServerLevel level, BlockPos pos) {
        if (pos == null || !level.isLoaded(pos)) return null;
        var machine = MetaMachine.getMachine(level, pos);
        return machine == null || machine.isInValid() ? null : machine;
    }

    public static boolean boosted(SkufTiltMachine machine) {
        if (!(machine.getLevel() instanceof ServerLevel level)) return false;
        Link link = get(level).targets.get(machine.getPos());
        return link != null && isLive(level, link);
    }

    static boolean isLive(ServerLevel level, Link link) {
        return link.enabled && link.target != null &&
                loaded(level, link.controller) instanceof VpController vp && vp.transmits(link);
    }

    static String status(ServerLevel level, Link link) {
        if (!link.enabled) return "off";
        if (!level.shouldTickBlocksAt(link.relay)) return "unloaded";
        if (level.hasNeighborSignal(link.relay)) return "signal";
        if (link.controller == null) return "standby";
        if (loaded(level, link.controller) instanceof VpController vp &&
                get(level).members(link.controller).indexOf(link) >= vp.capacity())
            return "reserve";
        if (link.target == null) return "standby";
        if (!level.shouldTickBlocksAt(link.target) || !level.shouldTickBlocksAt(link.controller)) return "unloaded";
        return isLive(level, link) ? "active" : "standby";
    }

    Link at(BlockPos relay) {
        return links.computeIfAbsent(relay.immutable(), Link::new);
    }

    List<Link> members(BlockPos controller) {
        return controllers.getOrDefault(controller, List.of());
    }

    static boolean inRange(BlockPos first, BlockPos second) {
        // Four chunks horizontally. The antenna and factory may be on different floors.
        double x = first.getX() - second.getX(), z = first.getZ() - second.getZ();
        return x * x + z * z <= 64 * 64;
    }

    boolean connect(Link link, BlockPos controller, int capacity) {
        if (controller.equals(link.controller)) return true;
        if (!inRange(link.relay, controller) || members(controller).size() >= capacity) return false;
        disconnect(link);
        link.controller = controller.immutable();
        controllers.computeIfAbsent(link.controller, key -> new ArrayList<>()).add(link);
        // Keep connection order across saves, including when a hatch is temporarily downgraded.
        links.remove(link.relay);
        links.put(link.relay, link);
        setDirty();
        return true;
    }

    void disconnect(Link link) {
        if (link.controller == null) return;
        List<Link> members = members(link.controller);
        members.remove(link);
        if (members.isEmpty()) controllers.remove(link.controller);
        link.controller = null;
        setDirty();
    }

    boolean bind(Link link, BlockPos target, String name) {
        Link existing = targets.get(target);
        if (existing != null && existing != link) return false;
        unbind(link);
        link.target = target.immutable();
        link.targetName = name;
        targets.put(link.target, link);
        setDirty();
        return true;
    }

    void unbind(Link link) {
        if (link.target == null) return;
        targets.remove(link.target);
        link.target = null;
        link.targetName = "";
        setDirty();
    }

    void toggle(Link link) {
        link.enabled = !link.enabled;
        setDirty();
    }

    public void removeTarget(BlockPos pos) {
        Link link = targets.get(pos);
        if (link != null) unbind(link);
    }

    void removeRelay(BlockPos pos) {
        Link link = links.remove(pos);
        if (link == null) return;
        disconnect(link);
        unbind(link);
        setDirty();
    }

    void removeController(BlockPos pos) {
        for (Link link : List.copyOf(members(pos))) disconnect(link);
    }

    @Override
    public CompoundTag save(CompoundTag root) {
        ListTag list = new ListTag();
        for (Link link : links.values()) {
            CompoundTag tag = new CompoundTag();
            tag.putLong("relay", link.relay.asLong());
            if (link.controller != null) tag.putLong("controller", link.controller.asLong());
            if (link.target != null) {
                tag.putLong("target", link.target.asLong());
                tag.putString("name", link.targetName);
            }
            tag.putBoolean("enabled", link.enabled);
            list.add(tag);
        }
        root.put("links", list);
        return root;
    }

    static VpNetwork load(CompoundTag root) {
        VpNetwork result = new VpNetwork();
        for (Tag entry : root.getList("links", Tag.TAG_COMPOUND)) {
            CompoundTag tag = (CompoundTag) entry;
            Link link = result.at(BlockPos.of(tag.getLong("relay")));
            link.enabled = tag.getBoolean("enabled");
            if (tag.contains("controller")) result.connect(link, BlockPos.of(tag.getLong("controller")), 32);
            if (tag.contains("target")) result.bind(link, BlockPos.of(tag.getLong("target")), tag.getString("name"));
        }
        result.setDirty(false);
        return result;
    }
}
