package com.arturgpt.skufaddon.client.render;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.common.machine.multiblock.collider.MemeticCollider;

import com.gregtechceu.gtceu.client.renderer.machine.DynamicRender;
import com.gregtechceu.gtceu.client.renderer.machine.DynamicRenderManager;
import com.gregtechceu.gtceu.client.renderer.machine.DynamicRenderType;

import net.minecraft.client.Minecraft;
import net.minecraft.client.renderer.MultiBufferSource;
import net.minecraft.client.renderer.RenderType;
import net.minecraft.world.phys.AABB;
import net.minecraft.world.phys.Vec3;
import net.minecraftforge.api.distmarker.Dist;
import net.minecraftforge.client.event.ModelEvent;
import net.minecraftforge.eventbus.api.SubscribeEvent;
import net.minecraftforge.fml.common.Mod;

import com.mojang.blaze3d.vertex.PoseStack;
import com.mojang.blaze3d.vertex.VertexConsumer;
import com.mojang.math.Axis;
import com.mojang.serialization.Codec;
import org.joml.Quaternionf;

import static com.arturgpt.skufaddon.client.render.EffectGeometry.*;
import static java.lang.Math.*;

/** The only extra state on the wire is the tick at which GT actually delivered both dusts. */
@Mod.EventBusSubscriber(modid = SkufAddon.MOD_ID, bus = Mod.EventBusSubscriber.Bus.MOD, value = Dist.CLIENT)
public final class ColliderRender extends DynamicRender<MemeticCollider, ColliderRender> {

    private static final DynamicRenderType<MemeticCollider, ColliderRender> TYPE = new DynamicRenderType<>(
            Codec.unit(ColliderRender::new));

    private static final RenderType LENS = EffectLayers.glow("block/ugar_focus_module_active");
    private static final int PURPLE = 0x8e24ff, CYAN = 0x12deda;
    private static final double TAU = 2 * PI;
    private static final int DECAY = 14;

    @SubscribeEvent
    public static void register(ModelEvent.RegisterGeometryLoaders event) {
        EndgameRender.register();
        DynamicRenderManager.register(SkufAddon.id("memetic_beams"), TYPE);
    }

    @Override
    public DynamicRenderType<MemeticCollider, ColliderRender> getType() {
        return TYPE;
    }

    @Override
    public boolean shouldRenderOffScreen(MemeticCollider machine) {
        return true;
    }

    @Override
    public AABB getRenderBoundingBox(MemeticCollider machine) {
        return new AABB(machine.getPos().relative(machine.getFrontFacing().getOpposite(), 5).above(2)).inflate(5.1);
    }

    @Override
    public boolean shouldRender(MemeticCollider machine, Vec3 cameraPos) {
        return machine.isFormed() && super.shouldRender(machine, cameraPos) &&
                (machine.getRecipeLogic().isWorking() || (machine.collisionTick() >= 0 &&
                        machine.getLevel().getGameTime() - machine.collisionTick() < DECAY));
    }

    @Override
    public void render(MemeticCollider machine, float partialTick, PoseStack stack,
                       MultiBufferSource buffers, int packedLight, int packedOverlay) {
        if (!machine.isFormed() || !EffectPass.visible()) return;
        var logic = machine.getRecipeLogic();
        var front = machine.getFrontFacing();
        stack.pushPose();
        stack.translate(.5 - 5 * front.getStepX(), 2.5, .5 - 5 * front.getStepZ());
        var camera = Minecraft.getInstance().gameRenderer.getMainCamera().rotation();
        if (logic.isWorking() && logic.getDuration() > 0) {
            double progress = min(1, (logic.getProgress() + partialTick) / logic.getDuration());
            // Integer revolutions end on opposite lenses even for overclocked batches.
            double phase = min(1, progress / .89);
            double angle = TAU * max(1, round(logic.getDuration() / 56.0)) * phase * (.38 + .62 * phase);
            double radius = 4.12 * min(1, (1 - progress) / .11);
            var lenses = buffers.getBuffer(LENS);
            for (int i = 0; i < 4; i++) {
                double d = max(cos(angle - i * PI / 2), cos(PI - angle - i * PI / 2));
                double glow = max(0, (d - .78) / .22) * min(1, radius / 3);
                stack.pushPose();
                stack.mulPose(Axis.YP.rotationDegrees(90 - i * 90));
                stack.translate(0, 0, 5);
                for (int face = 0; face < 4; face++) {
                    quad(stack.last(), lenses, .501, .5, .5, 0xffffff, (int) (65 + 190 * glow));
                    stack.mulPose(Axis.YP.rotationDegrees(90));
                }
                stack.popPose();
            }
            var v = buffers.getBuffer(EffectLayers.LIGHT);
            for (int sign : new int[] { 1, -1 }) {
                int color = sign == 1 ? PURPLE : CYAN;
                double dir = sign == 1 ? angle : PI - angle;
                double x = radius * cos(dir), z = radius * sin(dir);
                double prevX = x, prevZ = z;
                // Tangential tails curve around the aperture, then unwind behind the inward pulse.
                for (int i = 0; i < 24; i++) {
                    double t = i / 24.0, u = i * (.07 + .06 * phase);
                    double r = min(4.12, radius + u);
                    double a = dir - sign * max(0, radius + u - 4.12) / 4.12;
                    double w = (1 - t) * (.26 + .21 * phase);
                    double px = r * cos(a), pz = r * sin(a);
                    if (i > 0) beam(stack.last(), v, prevX, prevZ, px, pz, .31 * w, color, (int) (220 * (1 - t)));
                    sprite(stack, v, camera, px, .045 * sin(i * .7 + angle), pz, w * 1.6, color, (int) (116 * (1 - t)));
                    prevX = px;
                    prevZ = pz;
                }
                sprite(stack, v, camera, x, 0, z, .72 + .45 * phase, color, 180);
                sprite(stack, v, camera, x, 0, z, .20 + .08 * phase, 0xffffff, 255);
            }
        }
        if (machine.collisionTick() >= 0) {
            double t = (machine.getLevel().getGameTime() - machine.collisionTick() + partialTick) / DECAY;
            if (t >= 0 && t < 1) burst(stack, buffers.getBuffer(EffectLayers.LIGHT), camera, t);
        }
        stack.popPose();
    }

    private static void burst(PoseStack stack, VertexConsumer v, Quaternionf camera, double t) {
        double radius = 4.28 * (1 - (1 - t) * (1 - t));
        int alpha = (int) (255 * (1 - t * t));
        for (int i = 0; i < 80; i++) {
            double ang = TAU * i / 80;
            sprite(stack, v, camera, radius * cos(ang), 0, radius * sin(ang), .46, 0xca79ff, alpha);
        }
        for (int i = 0; i < 36; i++) {
            double distance = (.35 + .65 * (i * 13 % 31) / 31.) * radius;
            double y = (i % 7 - 1.5) * t - t * t;
            sprite(stack, v, camera, cos(i * 2.4) * distance, y, sin(i * 2.4) * distance,
                    .16 * (1 - .65 * t), i % 2 == 0 ? PURPLE : CYAN, alpha);
        }
        double f = max(0, 1 - t * 2.4);
        if (f > 0) {
            sprite(stack, v, camera, 0, 0, 0, 3.8 * f, 0xbb66ff, 225);
            sprite(stack, v, camera, 0, 0, 0, 2.1 * f, 0xffeeff, 255);
            stack.pushPose();
            stack.mulPose(camera);
            quad(stack.last(), v, 0, 4 * f, .19 * f, 0xffffff, 240);
            stack.popPose();
        }
    }
}
