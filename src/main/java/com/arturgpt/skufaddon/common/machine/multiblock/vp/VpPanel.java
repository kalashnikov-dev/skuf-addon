package com.arturgpt.skufaddon.common.machine.multiblock.vp;

import com.gregtechceu.gtceu.api.gui.GuiTextures;
import com.gregtechceu.gtceu.api.machine.MetaMachine;

import com.lowdragmc.lowdraglib.gui.modular.ModularUI;
import com.lowdragmc.lowdraglib.gui.texture.ColorRectTexture;
import com.lowdragmc.lowdraglib.gui.texture.TextTexture;
import com.lowdragmc.lowdraglib.gui.widget.ButtonWidget;
import com.lowdragmc.lowdraglib.gui.widget.ComponentPanelWidget;
import com.lowdragmc.lowdraglib.gui.widget.ImageWidget;
import com.lowdragmc.lowdraglib.gui.widget.SwitchWidget;

import net.minecraft.ChatFormatting;
import net.minecraft.core.BlockPos;
import net.minecraft.network.chat.Component;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.entity.player.Player;

import java.util.List;
import java.util.function.Consumer;

final class VpPanel {

    private static final int WIDTH = 238;
    private static final int AQUA = 0xff116b70;
    private static final int STEEL = 0xff364656;
    private static volatile Consumer<BlockPos> highlightHook = pos -> {};

    static void setHighlightHook(Consumer<BlockPos> hook) {
        highlightHook = hook != null ? hook : pos -> {};
    }

    private final ModularUI ui;
    private final MetaMachine machine;
    private final Player player;
    private int index;

    private VpPanel(ModularUI ui, MetaMachine machine, Player player, int height) {
        this.machine = machine;
        this.player = player;
        this.ui = ui.background(GuiTextures.BACKGROUND);
        ui.widget(new ImageWidget(5, 5, WIDTH - 10, height - 10, new ColorRectTexture(0xff101b26)));
        ui.widget(new ImageWidget(5, 5, WIDTH - 10, 2, new ColorRectTexture(0xff43d9cf)));
        ui.widget(new ImageWidget(10, 11, WIDTH - 20, 12,
                new TextTexture(machine.getBlockState().getBlock().getDescriptionId(), 0xff70fff3)));
    }

    private void lines(int y, Consumer<List<Component>> supplier) {
        ui.widget(new ComponentPanelWidget(12, y, supplier).textSupplier(machine.isRemote() ? null : supplier)
                .setSpace(2).setMaxWidthLimit(WIDTH - 24));
    }

    private boolean mayControl() {
        return machine.getLevel() instanceof ServerLevel level && !machine.isInValid() && player.mayBuild() &&
                level.mayInteract(player, machine.getPos()) && player.distanceToSqr(machine.getPos().getCenter()) <= 64;
    }

    private void button(int x, int y, int width, String key, int color, Runnable action) {
        ui.widget(new ButtonWidget(x, y, width, 18, click -> {
            if (mayControl()) action.run();
        }).setButtonTexture(new ColorRectTexture(color), new TextTexture("skufaddon.vp." + key))
                .setHoverBorderTexture(1, 0xff68fff1));
    }

    static Component position(BlockPos pos) {
        return pos == null ? Component.literal("—") : Component.literal(pos.toShortString());
    }

    private static Component text(String key, Object... args) {
        return Component.translatable("skufaddon.vp." + key, args);
    }

    static ModularUI controller(VpController vp, Player player) {
        VpPanel panel = new VpPanel(new ModularUI(WIDTH, 214, vp, player), vp, player, 214);
        panel.lines(26, lines -> {
            vp.describe(lines);
            lines.add(text("stats"));
            lines.add(text("risk"));
        });
        panel.lines(106, lines -> {
            if (!(vp.getLevel() instanceof ServerLevel level)) return;
            var links = VpNetwork.get(level).members(vp.getPos());
            if (links.isEmpty()) {
                lines.add(text("empty"));
                return;
            }
            panel.index = Math.floorMod(panel.index, links.size());
            var link = links.get(panel.index);
            lines.add(Component
                    .literal("§b[" + (panel.index + 1) + "/" + links.size() + "] §f" + link.relay.toShortString()));
            lines.add(link.target == null ? text("free") : Component.translatable(link.targetName));
            lines.add(panel.index >= vp.capacity() ? text("reserve") : text(VpNetwork.status(level, link)));
        });
        panel.button(12, 144, 105, "previous", STEEL, () -> panel.index--);
        panel.button(121, 144, 105, "next", STEEL, () -> panel.index++);
        panel.ui.widget(new SwitchWidget(12, 168, 214, 18, (click, enabled) -> {
            if (panel.mayControl() && vp.isWorkingEnabled() != enabled) vp.setWorkingEnabled(enabled);
        }).setBaseTexture(new ColorRectTexture(0xff853b43), new TextTexture("skufaddon.vp.switch_off"))
                .setPressedTexture(new ColorRectTexture(AQUA), new TextTexture("skufaddon.vp.switch_on"))
                .setPressed(vp.isWorkingEnabled()).setSupplier(vp::isWorkingEnabled)
                .setHoverBorderTexture(1, 0xff68fff1));
        panel.lines(192, lines -> {
            if (!vp.isWorkingEnabled() || vp.usage() > 0) {
                lines.add(text("redstone").copy().withStyle(ChatFormatting.GRAY));
            } else if (vp.capacity() == 0) {
                lines.add(text("minimum"));
            } else {
                lines.add(text(
                        vp.getLevel() != null && vp.getLevel().hasNeighborSignal(vp.getPos()) ? "signal" : "power"));
            }
        });
        return panel.ui;
    }

    static ModularUI relay(VpRelay relay, Player player) {
        VpPanel panel = new VpPanel(new ModularUI(WIDTH, 176, relay, player), relay, player, 176);
        panel.lines(29, relay::describe);
        panel.lines(82, lines -> lines.add(text("quip").copy().withStyle(ChatFormatting.AQUA)));
        panel.button(12, 101, 105, "toggle", AQUA, () -> {
            var network = VpNetwork.get((ServerLevel) relay.getLevel());
            network.toggle(network.at(relay.getPos()));
        });
        panel.ui.widget(new ButtonWidget(121, 101, 105, 18, click -> {
            if (relay.isRemote() && relay.target() != null) highlightHook.accept(relay.target());
        }).setButtonTexture(new ColorRectTexture(STEEL), new TextTexture("skufaddon.vp.highlight"))
                .setHoverBorderTexture(1, 0xffff625c));
        panel.button(12, 124, 105, "forget_target", STEEL, () -> {
            var network = VpNetwork.get((ServerLevel) relay.getLevel());
            network.unbind(network.at(relay.getPos()));
        });
        panel.button(121, 124, 105, "forget_vp", STEEL, () -> {
            var network = VpNetwork.get((ServerLevel) relay.getLevel());
            network.disconnect(network.at(relay.getPos()));
        });
        panel.lines(151, lines -> lines.add(text("redstone").copy().withStyle(ChatFormatting.GRAY)));
        return panel.ui;
    }
}
