package com.arturgpt.skufaddon.client.render;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.client.Minecraft;
import net.minecraft.client.multiplayer.ClientLevel;
import net.minecraft.client.renderer.LevelRenderer;
import net.minecraft.core.BlockPos;
import net.minecraft.util.Mth;
import net.minecraft.world.phys.Vec3;
import net.minecraftforge.client.event.RenderLevelStageEvent;
import net.minecraftforge.common.MinecraftForge;
import net.minecraftforge.event.level.LevelEvent;

import com.mojang.blaze3d.vertex.PoseStack;
import com.mojang.blaze3d.vertex.VertexConsumer;
import org.joml.Matrix4f;

import java.util.ArrayList;
import java.util.List;

/** Temporary through-wall ore reveal requested by SkyExecutor. */
public final class OreRevealRenderer {

    private static final List<BlockPos> HIGHLIGHTED = new ArrayList<>();
    private static long expiresAtGameTime = 0L;
    private static boolean loggedDraw = false;

    private OreRevealRenderer() {}

    public static void init() {
        MinecraftForge.EVENT_BUS.addListener(OreRevealRenderer::onRenderLevelStage);
        MinecraftForge.EVENT_BUS.addListener(OreRevealRenderer::onLevelUnload);
    }

    public static void highlight(List<BlockPos> positions, int durationTicks) {
        Minecraft mc = Minecraft.getInstance();
        HIGHLIGHTED.clear();
        loggedDraw = false;
        if (positions == null || positions.isEmpty() || mc.level == null) {
            expiresAtGameTime = 0L;
            return;
        }
        int clampedTicks = Math.max(20, Math.min(600, durationTicks));
        HIGHLIGHTED.addAll(positions);
        expiresAtGameTime = mc.level.getGameTime() + clampedTicks;
        SkufAddon.LOGGER.debug(
                "[OreRevealRenderer] highlight count={} expires={}", HIGHLIGHTED.size(), expiresAtGameTime);
    }

    public static int activeCount() {
        return HIGHLIGHTED.size();
    }

    private static void onLevelUnload(LevelEvent.Unload event) {
        if (event.getLevel().isClientSide()) {
            HIGHLIGHTED.clear();
            expiresAtGameTime = 0L;
            loggedDraw = false;
        }
    }

    private static void onRenderLevelStage(RenderLevelStageEvent event) {
        if (HIGHLIGHTED.isEmpty() || !EffectPass.overlay(event)) {
            return;
        }
        Minecraft mc = Minecraft.getInstance();
        ClientLevel level = mc.level;
        if (level == null || level.getGameTime() >= expiresAtGameTime) {
            HIGHLIGHTED.clear();
            expiresAtGameTime = 0L;
            return;
        }

        Vec3 cam = event.getCamera().getPosition();
        PoseStack pose = event.getPoseStack();
        float pulse = 0.65f + 0.35f * Mth.sin((float) (level.getGameTime() + event.getPartialTick()) * 0.25f);

        VertexConsumer fill = EffectLayers.OVERLAYS.getBuffer(EffectLayers.FILL);
        for (BlockPos pos : HIGHLIGHTED) {
            pose.pushPose();
            pose.translate(pos.getX() - cam.x, pos.getY() - cam.y, pos.getZ() - cam.z);
            renderFilledBox(pose.last().pose(), fill, 0.02f, 0.02f, 0.02f, 0.98f, 0.98f, 0.98f, 0.15f, 0.95f, 0.85f,
                    0.35f * pulse);
            pose.popPose();
        }
        EffectLayers.flushThroughWalls(EffectLayers.FILL);

        VertexConsumer outline = EffectLayers.OVERLAYS.getBuffer(EffectLayers.OUTLINE);
        for (BlockPos pos : HIGHLIGHTED) {
            pose.pushPose();
            pose.translate(pos.getX() - cam.x, pos.getY() - cam.y, pos.getZ() - cam.z);
            LevelRenderer.renderLineBox(pose, outline, 0.01, 0.01, 0.01, 0.99, 0.99, 0.99, 0.3f, 1.0f, 0.9f, 1.0f);
            pose.popPose();
        }
        EffectLayers.flushThroughWalls(EffectLayers.OUTLINE);

        if (!loggedDraw) {
            loggedDraw = true;
            SkufAddon.LOGGER.debug("[OreRevealRenderer] drew {} X-ray ore boxes", HIGHLIGHTED.size());
        }
    }

    private static void renderFilledBox(
                                        Matrix4f mat,
                                        VertexConsumer vc,
                                        float x0,
                                        float y0,
                                        float z0,
                                        float x1,
                                        float y1,
                                        float z1,
                                        float r,
                                        float g,
                                        float b,
                                        float a) {
        vc.vertex(mat, x0, y0, z0).color(r, g, b, a).endVertex();
        vc.vertex(mat, x1, y0, z0).color(r, g, b, a).endVertex();
        vc.vertex(mat, x1, y0, z1).color(r, g, b, a).endVertex();
        vc.vertex(mat, x0, y0, z1).color(r, g, b, a).endVertex();

        vc.vertex(mat, x0, y1, z0).color(r, g, b, a).endVertex();
        vc.vertex(mat, x0, y1, z1).color(r, g, b, a).endVertex();
        vc.vertex(mat, x1, y1, z1).color(r, g, b, a).endVertex();
        vc.vertex(mat, x1, y1, z0).color(r, g, b, a).endVertex();

        vc.vertex(mat, x0, y0, z0).color(r, g, b, a).endVertex();
        vc.vertex(mat, x0, y1, z0).color(r, g, b, a).endVertex();
        vc.vertex(mat, x1, y1, z0).color(r, g, b, a).endVertex();
        vc.vertex(mat, x1, y0, z0).color(r, g, b, a).endVertex();

        vc.vertex(mat, x0, y0, z1).color(r, g, b, a).endVertex();
        vc.vertex(mat, x1, y0, z1).color(r, g, b, a).endVertex();
        vc.vertex(mat, x1, y1, z1).color(r, g, b, a).endVertex();
        vc.vertex(mat, x0, y1, z1).color(r, g, b, a).endVertex();

        vc.vertex(mat, x0, y0, z0).color(r, g, b, a).endVertex();
        vc.vertex(mat, x0, y0, z1).color(r, g, b, a).endVertex();
        vc.vertex(mat, x0, y1, z1).color(r, g, b, a).endVertex();
        vc.vertex(mat, x0, y1, z0).color(r, g, b, a).endVertex();

        vc.vertex(mat, x1, y0, z0).color(r, g, b, a).endVertex();
        vc.vertex(mat, x1, y1, z0).color(r, g, b, a).endVertex();
        vc.vertex(mat, x1, y1, z1).color(r, g, b, a).endVertex();
        vc.vertex(mat, x1, y0, z1).color(r, g, b, a).endVertex();
    }
}
