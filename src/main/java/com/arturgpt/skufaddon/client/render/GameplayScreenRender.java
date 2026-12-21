package com.arturgpt.skufaddon.client.render;

import com.arturgpt.skufaddon.SkufAddon;

import com.gregtechceu.gtceu.api.machine.multiblock.WorkableElectricMultiblockMachine;
import com.gregtechceu.gtceu.client.renderer.machine.DynamicRender;
import com.gregtechceu.gtceu.client.renderer.machine.DynamicRenderManager;
import com.gregtechceu.gtceu.client.renderer.machine.DynamicRenderType;

import net.minecraft.client.renderer.LightTexture;
import net.minecraft.client.renderer.MultiBufferSource;
import net.minecraft.client.renderer.RenderType;
import net.minecraft.client.renderer.texture.OverlayTexture;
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

import static com.arturgpt.skufaddon.common.machine.multiblock.gameplay.RazborGeympleyaPatterns.SCREEN_HEIGHT;
import static com.arturgpt.skufaddon.common.machine.multiblock.gameplay.RazborGeympleyaPatterns.SCREEN_WIDTH;

/** One continuous glass surface per controller. GT already syncs recipe status, progress and duration. */
@Mod.EventBusSubscriber(modid = SkufAddon.MOD_ID, bus = Mod.EventBusSubscriber.Bus.MOD, value = Dist.CLIENT)
public final class GameplayScreenRender extends DynamicRender<WorkableElectricMultiblockMachine, GameplayScreenRender> {

    private static final DynamicRenderType<WorkableElectricMultiblockMachine, GameplayScreenRender> TYPE = new DynamicRenderType<>(
            Codec.unit(GameplayScreenRender::new));
    private static final RenderType GLASS = RenderType.entityTranslucentEmissive(
            SkufAddon.id("textures/effect/gameplay_glass.png"), false);
    // Matches scripts/GameplayGlass.java. Sample inside each cell to avoid bleeding at oblique angles.
    private static final int COLUMNS = 4;
    private static final int ROWS = 12;

    @SubscribeEvent
    public static void register(ModelEvent.RegisterGeometryLoaders event) {
        DynamicRenderManager.register(SkufAddon.id("gameplay_glass"), TYPE);
    }

    @Override
    public DynamicRenderType<WorkableElectricMultiblockMachine, GameplayScreenRender> getType() {
        return TYPE;
    }

    @Override
    public boolean shouldRenderOffScreen(WorkableElectricMultiblockMachine machine) {
        // The controller can be outside the camera frustum when the player looks at a corner.
        return true;
    }

    @Override
    public AABB getRenderBoundingBox(WorkableElectricMultiblockMachine machine) {
        var front = machine.getFrontFacing();
        var right = front.getCounterClockWise();
        var first = machine.getPos().relative(right, -(SCREEN_WIDTH / 2)).above();
        return new AABB(first).expandTowards(right.getStepX() * (SCREEN_WIDTH - 1), SCREEN_HEIGHT - 1,
                right.getStepZ() * (SCREEN_WIDTH - 1)).inflate(0.01);
    }

    @Override
    public boolean shouldRender(WorkableElectricMultiblockMachine machine, Vec3 cameraPos) {
        return machine.isFormed() && machine.getRecipeLogic().isWorking() && super.shouldRender(machine, cameraPos);
    }

    @Override
    public void render(WorkableElectricMultiblockMachine machine, float partialTick, PoseStack stack,
                       MultiBufferSource buffers, int packedLight, int packedOverlay) {
        var logic = machine.getRecipeLogic();
        // GT completes on the tick that reaches duration, so show the final break on the last working tick.
        int last = COLUMNS * ROWS - 1;
        int frame = logic.getDuration() <= 1 ? last :
                Math.min(last, (int) ((long) logic.getProgress() * (last + 1) / (logic.getDuration() - 1)));
        float u = (frame % COLUMNS) / (float) COLUMNS;
        float v = (frame / COLUMNS) / (float) ROWS;
        float du = 0.5f / (SCREEN_WIDTH * 32 * COLUMNS);
        float dv = 0.5f / (SCREEN_HEIGHT * 32 * ROWS);
        float u1 = u + 1f / COLUMNS - du;
        float v1 = v + 1f / ROWS - dv;

        stack.pushPose();
        stack.translate(0.5, 1, 0.5);
        stack.mulPose(Axis.YP.rotationDegrees(-machine.getFrontFacing().toYRot()));
        stack.translate(-SCREEN_WIDTH / 2.0, 0, 0.503);
        var out = buffers.getBuffer(GLASS);
        vertex(stack.last(), out, 0, 0, u + du, v1);
        vertex(stack.last(), out, SCREEN_WIDTH, 0, u1, v1);
        vertex(stack.last(), out, SCREEN_WIDTH, SCREEN_HEIGHT, u1, v + dv);
        vertex(stack.last(), out, 0, SCREEN_HEIGHT, u + du, v + dv);
        stack.popPose();
    }

    private static void vertex(PoseStack.Pose pose, VertexConsumer out, int x, int y, float u, float v) {
        out.vertex(pose.pose(), x, y, 0).color(255, 255, 255, 255).uv(u, v)
                .overlayCoords(OverlayTexture.NO_OVERLAY).uv2(LightTexture.FULL_BRIGHT)
                .normal(pose.normal(), 0, 0, 1).endVertex();
    }
}
