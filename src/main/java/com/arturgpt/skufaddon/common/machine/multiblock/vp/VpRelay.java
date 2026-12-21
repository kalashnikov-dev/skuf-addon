package com.arturgpt.skufaddon.common.machine.multiblock.vp;

import com.arturgpt.skufaddon.common.machine.singleblock.tilt.SkufTiltMachine;

import com.gregtechceu.gtceu.api.machine.IMachineBlockEntity;
import com.gregtechceu.gtceu.api.machine.MetaMachine;
import com.gregtechceu.gtceu.api.machine.feature.IFancyUIMachine;
import com.gregtechceu.gtceu.api.machine.feature.IMachineLife;
import com.gregtechceu.gtceu.api.machine.property.GTMachineModelProperties;
import com.gregtechceu.gtceu.api.machine.trait.RecipeLogic;

import com.lowdragmc.lowdraglib.gui.modular.ModularUI;
import com.lowdragmc.lowdraglib.syncdata.annotation.DescSynced;
import com.lowdragmc.lowdraglib.syncdata.field.ManagedFieldHolder;

import net.minecraft.core.BlockPos;
import net.minecraft.network.chat.Component;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.entity.player.Player;

import java.util.List;

public final class VpRelay extends MetaMachine implements IFancyUIMachine, IMachineLife {

    private static final ManagedFieldHolder FIELDS = new ManagedFieldHolder(VpRelay.class,
            MetaMachine.MANAGED_FIELD_HOLDER);
    @DescSynced
    private long targetPos;
    @DescSynced
    private boolean linked;

    public VpRelay(IMachineBlockEntity holder) {
        super(holder);
    }

    @Override
    public ManagedFieldHolder getFieldHolder() {
        return FIELDS;
    }

    @Override
    public void onLoad() {
        super.onLoad();
        if (getLevel() instanceof ServerLevel level) subscribeServerTick(() -> update(level));
    }

    private void update(ServerLevel level) {
        var link = VpNetwork.get(level).at(getPos());
        if (linked && (link.target == null || link.target.asLong() != targetPos)) release(level);
        linked = link.target != null;
        targetPos = linked ? link.target.asLong() : 0;
        boolean active = linked && VpNetwork.isLive(level, link);
        if (VpNetwork.loaded(level, link.target) instanceof SkufTiltMachine tilt) tilt.setVpActive(active);
        var status = active ? RecipeLogic.Status.WORKING : RecipeLogic.Status.IDLE;
        var property = GTMachineModelProperties.RECIPE_LOGIC_STATUS;
        if (getRenderState().getValue(property) != status) setRenderState(getRenderState().setValue(property, status));
    }

    private void release(ServerLevel level) {
        if (linked && VpNetwork.loaded(level, target()) instanceof SkufTiltMachine tilt) tilt.setVpActive(false);
    }

    @Override
    public void onUnload() {
        if (getLevel() instanceof ServerLevel level) release(level);
        super.onUnload();
    }

    BlockPos target() {
        return linked ? BlockPos.of(targetPos) : null;
    }

    @Override
    public void onMachineRemoved() {
        if (getLevel() instanceof ServerLevel level) VpNetwork.get(level).removeRelay(getPos());
    }

    @Override
    public ModularUI createUI(Player player) {
        return VpPanel.relay(this, player);
    }

    public void describe(List<Component> lines) {
        if (!(getLevel() instanceof ServerLevel level)) return;
        var link = VpNetwork.get(level).at(getPos());
        lines.add(Component.translatable("skufaddon.vp." + VpNetwork.status(level, link)));
        lines.add(Component.translatable("skufaddon.vp.owner", VpPanel.position(link.controller)));
        lines.add(link.target == null ? Component.translatable("skufaddon.vp.free") :
                Component.translatable(link.targetName));
        if (link.target != null) lines.add(VpPanel.position(link.target));
    }
}
