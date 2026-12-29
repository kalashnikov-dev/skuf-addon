package com.arturgpt.skufaddon.client.phone;

import com.arturgpt.skufaddon.phone.PhoneCallManager;

import net.minecraft.client.model.HumanoidModel;
import net.minecraft.client.player.LocalPlayer;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.entity.HumanoidArm;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.item.ItemStack;
import net.minecraftforge.client.extensions.common.IClientItemExtensions;

import com.mojang.blaze3d.vertex.PoseStack;
import com.mojang.math.Axis;

/**
 * First-person and third-person animations for «Айфон 13» (idle sway, ringing buzz,
 * ear-hold call pose, and dictaphone recording pose).
 */
public final class PhoneClientExtensions implements IClientItemExtensions {

    public static final PhoneClientExtensions INSTANCE = new PhoneClientExtensions();

    private static final HumanoidModel.ArmPose EAR_POSE = HumanoidModel.ArmPose.create(
            "SKUF_PHONE_EAR",
            false,
            (model, entity, arm) -> {
                var part = arm == HumanoidArm.RIGHT ? model.rightArm : model.leftArm;
                float sign = arm == HumanoidArm.RIGHT ? 1.0f : -1.0f;
                part.xRot = -1.65f + model.head.xRot * 0.65f;
                part.yRot = -0.45f * sign + model.head.yRot * 0.40f;
                part.zRot = 0.14f * sign;
            });

    private static final HumanoidModel.ArmPose REC_POSE = HumanoidModel.ArmPose.create(
            "SKUF_PHONE_REC",
            false,
            (model, entity, arm) -> {
                var part = arm == HumanoidArm.RIGHT ? model.rightArm : model.leftArm;
                float sign = arm == HumanoidArm.RIGHT ? 1.0f : -1.0f;
                part.xRot = -1.15f + model.head.xRot * 0.35f;
                part.yRot = -0.35f * sign + model.head.yRot * 0.25f;
                part.zRot = 0.08f * sign;
            });

    private PhoneClientExtensions() {}

    @Override
    public HumanoidModel.ArmPose getArmPose(LivingEntity entity, InteractionHand hand, ItemStack stack) {
        byte state = PhoneClientState.getVisualState(entity.getUUID());
        if (state == PhoneCallManager.STATE_IN_CALL) {
            return EAR_POSE;
        }
        if (state == PhoneCallManager.STATE_RECORDING) {
            return REC_POSE;
        }
        return HumanoidModel.ArmPose.ITEM;
    }

    @Override
    public boolean applyForgeHandTransform(
                                           PoseStack pose,
                                           LocalPlayer player,
                                           HumanoidArm arm,
                                           ItemStack stack,
                                           float partialTick,
                                           float equipProcess,
                                           float swingProcess) {
        int side = arm == HumanoidArm.RIGHT ? 1 : -1;
        byte state = PhoneClientState.getVisualState(player.getUUID());
        float[] blends = PhoneClientState.stepFirstPersonBlends(state);
        float ear = blends[0];
        float rec = blends[1];
        float time = player.tickCount + partialTick;

        // Idle pose: front screen facing player, upright above hotbar, subtle breathing motion
        float swayY = (float) Math.sin(time * 0.07f) * 0.008f;
        float swayX = (float) Math.cos(time * 0.05f) * 0.005f;
        float x = side * 0.42f + swayX;
        float y = -0.18f - equipProcess * 0.45f + swayY;
        float z = -0.82f;
        float rotX = -6.0f;
        float rotY = side * -15.0f;
        float rotZ = side * 4.0f;

        // Ringing micro-vibration
        if (state == PhoneCallManager.STATE_RINGING) {
            float buzz = (float) Math.sin(time * 2.2f);
            x += buzz * 0.018f;
            y += 0.06f + (float) Math.cos(time * 3.1f) * 0.008f;
            rotZ += buzz * 6.0f;
        }

        // Smooth blend toward ear-hold pose (off to edge of view so crosshair stays clear)
        if (ear > 0.001f) {
            x += (side * 0.40f - x) * ear;
            y += (-0.02f - y) * ear;
            z += (-0.68f - z) * ear;
            rotX += (12.0f - rotX) * ear;
            rotY += (side * -82.0f - rotY) * ear;
            rotZ += (side * -12.0f - rotZ) * ear;
        }

        // Smooth blend toward dictaphone pose near mouth/bottom-center
        if (rec > 0.001f) {
            x += (side * 0.14f - x) * rec;
            y += (-0.12f - y) * rec;
            z += (-0.56f - z) * rec;
            rotX += (-22.0f - rotX) * rec;
            rotY += (side * -4.0f - rotY) * rec;
            rotZ += (side * 2.0f - rotZ) * rec;
        }

        pose.translate(x, y, z);
        pose.mulPose(Axis.YP.rotationDegrees(rotY));
        pose.mulPose(Axis.XP.rotationDegrees(rotX));
        pose.mulPose(Axis.ZP.rotationDegrees(rotZ));
        return true;
    }
}
