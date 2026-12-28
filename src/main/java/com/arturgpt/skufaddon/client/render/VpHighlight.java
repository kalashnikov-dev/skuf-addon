package com.arturgpt.skufaddon.client.render;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.client.Minecraft;
import net.minecraft.client.renderer.LevelRenderer;
import net.minecraft.core.BlockPos;
import net.minecraft.world.phys.AABB;
import net.minecraftforge.api.distmarker.Dist;
import net.minecraftforge.client.event.RenderLevelStageEvent;
import net.minecraftforge.event.level.LevelEvent;
import net.minecraftforge.eventbus.api.SubscribeEvent;
import net.minecraftforge.fml.common.Mod;

@Mod.EventBusSubscriber(modid = SkufAddon.MOD_ID, value = Dist.CLIENT)
public final class VpHighlight {

    private static BlockPos target;
    private static long until;

    private VpHighlight() {}

    public static void show(BlockPos pos) {
        target = pos;
        until = Minecraft.getInstance().level.getGameTime() + 300;
    }

    @SubscribeEvent
    public static void unload(LevelEvent.Unload event) {
        if (event.getLevel().isClientSide()) target = null;
    }

    @SubscribeEvent
    public static void render(RenderLevelStageEvent event) {
        if (target == null || !EffectPass.overlay(event)) return;
        var mc = Minecraft.getInstance();
        if (mc.level == null || mc.level.getGameTime() >= until) {
            target = null;
            return;
        }
        var outline = EffectLayers.OVERLAYS.getBuffer(EffectLayers.OUTLINE);
        var box = new AABB(target).inflate(0.025).move(event.getCamera().getPosition().scale(-1));
        LevelRenderer.renderLineBox(event.getPoseStack(), outline, box, 1, 0.12f, 0.08f, 1);
        EffectLayers.flushThroughWalls(EffectLayers.OUTLINE);
    }
}
