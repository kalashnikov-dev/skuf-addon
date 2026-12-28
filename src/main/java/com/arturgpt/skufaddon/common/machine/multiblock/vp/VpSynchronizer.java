package com.arturgpt.skufaddon.common.machine.multiblock.vp;

import com.arturgpt.skufaddon.common.machine.multiblock.endgame.LinkedStation;
import com.arturgpt.skufaddon.common.machine.singleblock.tilt.SkufTiltMachine;

import com.gregtechceu.gtceu.api.machine.MetaMachine;

import net.minecraft.core.BlockPos;
import net.minecraft.network.chat.Component;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.InteractionResult;
import net.minecraft.world.entity.player.Player;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.TooltipFlag;
import net.minecraft.world.item.context.UseOnContext;
import net.minecraft.world.level.Level;

import java.util.List;

public final class VpSynchronizer extends Item {

    public VpSynchronizer(Properties properties) {
        super(properties.stacksTo(1));
    }

    @Override
    public InteractionResult onItemUseFirst(ItemStack stack, UseOnContext context) {
        var player = context.getPlayer();
        if (player == null) return InteractionResult.PASS;
        var pos = context.getClickedPos();
        var machine = MetaMachine.getMachine(context.getLevel(), pos);
        if (!(machine instanceof LinkedStation || machine instanceof VpController ||
                machine instanceof SkufTiltMachine || machine instanceof VpRelay)) {
            return InteractionResult.PASS;
        }
        if (context.getLevel() instanceof ServerLevel level) {
            var message = useTool(stack, player, level, machine);
            player.displayClientMessage(message, true);
        }
        return InteractionResult.sidedSuccess(context.getLevel().isClientSide);
    }

    private Component useTool(ItemStack stack, Player player, ServerLevel level, MetaMachine machine) {
        var pos = machine.getPos();
        var tag = stack.getOrCreateTag();
        var dim = level.dimension().location().toString();
        if (!player.mayBuild() || !level.mayInteract(player, pos)) return text("denied");
        if (machine instanceof LinkedStation station && !player.isShiftKeyDown()) {
            if (dim.equals(tag.getString("dimension")) && tag.getBoolean("station") &&
                    tag.getLong("source") == pos.asLong())
                return station.clearLinks();
            return LinkedStation.tr("controls");
        }
        if (player.isShiftKeyDown() && !(machine instanceof VpRelay)) {
            tag.putBoolean("station", machine instanceof LinkedStation);
            tag.putLong("source", pos.asLong());
            tag.putString("dimension", dim);
            tag.putBoolean("controller", machine instanceof VpController);
            return text("selected", machine.getBlockState().getBlock().getName(), pos.toShortString());
        }
        if (tag.getBoolean("station") && machine instanceof SkufTiltMachine) {
            if (!dim.equals(tag.getString("dimension"))) return text("dimension");
            var source = BlockPos.of(tag.getLong("source"));
            if (!level.mayInteract(player, source)) return text("denied");
            return VpNetwork.loaded(level, source) instanceof LinkedStation station ? station.toggle(pos) :
                    text("missing");
        }
        if (!(machine instanceof VpRelay)) return text("hint");
        var network = VpNetwork.get(level);
        var link = network.at(pos);
        if (player.isShiftKeyDown()) {
            network.disconnect(link);
            return text("detached");
        }
        if (!tag.contains("source")) return text("hint");
        if (!dim.equals(tag.getString("dimension"))) return text("dimension");
        var source = BlockPos.of(tag.getLong("source"));
        if (!level.mayInteract(player, source)) return text("denied");
        var selected = VpNetwork.loaded(level, source);
        if (tag.getBoolean("controller")) {
            if (!(selected instanceof VpController vp)) return text("missing");
            if (!VpNetwork.inRange(pos, source)) return text("range");
            if (vp.capacity() == 0) return text(vp.isRecipeLogicAvailable() ? "minimum" : "invalid");
            if (!network.connect(link, source, vp.capacity())) return text("full");
            return text("connected", network.members(source).size(), vp.capacity());
        }
        if (!(selected instanceof SkufTiltMachine tilt)) return text("missing");
        var block = tilt.getBlockState().getBlock();
        return network.bind(link, source, block.getDescriptionId()) ? text("bound", block.getName()) : text("taken");
    }

    private static Component text(String key, Object... args) {
        return Component.translatable("skufaddon.vp." + key, args);
    }

    @Override
    public void appendHoverText(ItemStack stack, Level level, List<Component> lines, TooltipFlag flag) {
        lines.add(text("hint"));
        lines.add(text("hint2"));
        lines.add(LinkedStation.tr("controls"));
        var tag = stack.getTag();
        if (tag != null && tag.contains("source")) {
            lines.add(text("selected", tag.getString("dimension"), BlockPos.of(tag.getLong("source")).toShortString()));
        }
    }
}
