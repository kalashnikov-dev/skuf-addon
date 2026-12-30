package com.arturgpt.skufaddon.client.reports;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.reports.ReportLedger.PlayerRow;
import com.arturgpt.skufaddon.reports.ReportSummary;

import net.minecraft.client.KeyMapping;
import net.minecraft.client.Minecraft;
import net.minecraft.network.chat.Component;
import net.minecraftforge.api.distmarker.Dist;
import net.minecraftforge.client.event.ClientPlayerNetworkEvent;
import net.minecraftforge.client.event.RegisterKeyMappingsEvent;
import net.minecraftforge.client.event.RenderGuiEvent;
import net.minecraftforge.client.settings.KeyConflictContext;
import net.minecraftforge.event.TickEvent;
import net.minecraftforge.eventbus.api.SubscribeEvent;
import net.minecraftforge.fml.ModList;
import net.minecraftforge.fml.common.Mod;

import com.mojang.blaze3d.platform.InputConstants;
import org.lwjgl.glfw.GLFW;

import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

@Mod.EventBusSubscriber(modid = SkufAddon.MOD_ID, value = Dist.CLIENT)
public final class ReportClient {

    private static final KeyMapping OPEN = new KeyMapping("key.skufaddon.reports", KeyConflictContext.IN_GAME,
            InputConstants.Type.KEYSYM, GLFW.GLFW_KEY_F8, "itemGroup.skufaddon");
    private static List<PlayerRow> players = List.of();
    private static ReportSummary shift = ReportSummary.EMPTY;
    private static ReportSummary lifetime = ReportSummary.EMPTY;

    static ReportSummary summary(boolean allTime) {
        return allTime ? lifetime : shift;
    }

    private static final boolean HAS_MINIMAP = ModList.get().isLoaded("xaerominimap");

    @Mod.EventBusSubscriber(modid = SkufAddon.MOD_ID, value = Dist.CLIENT, bus = Mod.EventBusSubscriber.Bus.MOD)
    public static final class Keys {

        @SubscribeEvent
        public static void register(RegisterKeyMappingsEvent event) {
            event.register(OPEN);
        }
    }

    static List<PlayerRow> players() {
        return players;
    }

    static List<Component> hudLines() {
        Minecraft mc = Minecraft.getInstance();
        if (mc.options.hideGui || mc.screen != null || mc.player == null) return List.of();
        List<Component> lines = new ArrayList<>();
        if (!players.isEmpty()) {
            lines.add(OPEN.isUnbound() ? Component.translatable("skufaddon.reports.hud_unbound") :
                    Component.translatable("skufaddon.reports.hud", OPEN.getTranslatedKeyMessage()));
            for (PlayerRow row : players) {
                lines.add(Component.translatable("skufaddon.reports.count", row.name(), row.sent()));
            }
        }
        return lines;
    }

    public static void update(List<PlayerRow> rows, ReportSummary current, ReportSummary allTime) {
        shift = current;
        lifetime = allTime;
        players = List.copyOf(rows);
        if (HAS_MINIMAP) XaeroReportDisplay.register();
        if (Minecraft.getInstance().screen instanceof ReportScreen screen) screen.rosterUpdated();
    }

    public static void receipt(UUID target, boolean accepted) {
        if (Minecraft.getInstance().screen instanceof ReportScreen screen) screen.receipt(target, accepted);
    }

    public static void openPrefilled(@org.jetbrains.annotations.Nullable UUID targetId, int reasonMask,
                                     String customReason) {
        Minecraft mc = Minecraft.getInstance();
        if (mc.player == null) return;
        mc.setScreen(new ReportScreen(targetId, reasonMask, customReason));
    }

    @SubscribeEvent
    public static void tick(TickEvent.ClientTickEvent event) {
        if (event.phase != TickEvent.Phase.END) return;
        Minecraft mc = Minecraft.getInstance();
        while (OPEN.consumeClick()) {
            if (mc.screen == null && mc.player != null && !players.isEmpty()) mc.setScreen(new ReportScreen());
        }
    }

    @SubscribeEvent
    public static void logout(ClientPlayerNetworkEvent.LoggingOut event) {
        players = List.of();
        shift = lifetime = ReportSummary.EMPTY;
    }

    @SubscribeEvent
    public static void renderWithoutMap(RenderGuiEvent.Post event) {
        if (HAS_MINIMAP) return;
        Minecraft mc = Minecraft.getInstance();
        int y = 6;
        for (Component line : hudLines()) {
            int x = event.getWindow().getGuiScaledWidth() - 6 - mc.font.width(line);
            event.getGuiGraphics().drawString(mc.font, line, x, y, 0xFFFFFF);
            y += mc.font.lineHeight + 1;
        }
    }
}
