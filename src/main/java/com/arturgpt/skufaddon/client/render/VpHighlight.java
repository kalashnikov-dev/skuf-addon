package com.arturgpt.skufaddon.client.render;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.client.Minecraft;
import net.minecraft.client.renderer.LevelRenderer;
import net.minecraft.client.renderer.RenderType;
import net.minecraft.core.BlockPos;
import net.minecraft.world.phys.AABB;
import net.minecraftforge.api.distmarker.Dist;
import net.minecraftforge.client.event.RenderLevelStageEvent;
import net.minecraftforge.event.level.LevelEvent;
import net.minecraftforge.eventbus.api.SubscribeEvent;
import net.minecraftforge.fml.common.Mod;

import com.mojang.blaze3d.systems.RenderSystem;
import com.mojang.blaze3d.vertex.DefaultVertexFormat;
import com.mojang.blaze3d.vertex.VertexFormat;
import org.lwjgl.opengl.GL11;

import java.util.OptionalDouble;

@Mod.EventBusSubscriber(modid = SkufAddon.MOD_ID, value = Dist.CLIENT)
public final class VpHighlight extends RenderType {

    private static final RenderType OUTLINE = create("skufaddon_vp_target", DefaultVertexFormat.POSITION_COLOR_NORMAL,
            VertexFormat.Mode.LINES, 256, false, false, CompositeState.builder()
                    .setShaderState(RENDERTYPE_LINES_SHADER)
                    .setLineState(new LineStateShard(OptionalDouble.of(3)))
                    .setCullState(NO_CULL).setDepthTestState(NO_DEPTH_TEST).setWriteMaskState(COLOR_WRITE)
                    .createCompositeState(false));
    private static BlockPos target;
    private static long until;

    private VpHighlight(String name, VertexFormat format, VertexFormat.Mode mode, int size, boolean crumbling,
                        boolean sort, Runnable setup, Runnable clear) {
        super(name, format, mode, size, crumbling, sort, setup, clear);
    }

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
        if (target == null || event.getStage() != RenderLevelStageEvent.Stage.AFTER_TRANSLUCENT_BLOCKS) return;
        var mc = Minecraft.getInstance();
        if (mc.level == null || mc.level.getGameTime() >= until) {
            target = null;
            return;
        }
        var buffers = mc.renderBuffers().bufferSource();
        var box = new AABB(target).inflate(0.025).move(event.getCamera().getPosition().scale(-1));
        LevelRenderer.renderLineBox(event.getPoseStack(), buffers.getBuffer(OUTLINE), box, 1, 0.12f, 0.08f, 1);
        // NO_DEPTH_TEST alone leaves the world's current depth state untouched in 1.20.1.
        boolean depth = GL11.glIsEnabled(GL11.GL_DEPTH_TEST);
        RenderSystem.disableDepthTest();
        try {
            buffers.endBatch(OUTLINE);
        } finally {
            if (depth) RenderSystem.enableDepthTest();
        }
    }
}
