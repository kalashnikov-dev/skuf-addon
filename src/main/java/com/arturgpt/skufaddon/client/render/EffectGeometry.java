package com.arturgpt.skufaddon.client.render;

import net.minecraft.client.renderer.LightTexture;
import net.minecraft.client.renderer.texture.OverlayTexture;
import net.minecraft.world.phys.Vec3;

import com.mojang.blaze3d.vertex.PoseStack;
import com.mojang.blaze3d.vertex.VertexConsumer;
import org.joml.Quaternionf;

/** Reusable local-space primitives for EffectLayers' NEW_ENTITY materials. */
final class EffectGeometry {

    private EffectGeometry() {}

    // Two perpendicular ribbons in world space keep a narrow, continuous core at grazing angles.
    static void beam(PoseStack.Pose p, VertexConsumer out, double x, double z, double u, double v,
                     double width, int color, int alpha) {
        double length = Math.hypot(u - x, v - z);
        if (length < 1e-5 || width <= 0 || alpha <= 0) return;
        double scale = width / length;
        for (int plane = 0; plane < 2; plane++) {
            double dx = plane == 0 ? (z - v) * scale : 0;
            double dz = plane == 0 ? (u - x) * scale : 0;
            double dy = plane == 0 ? 0 : width;
            for (int i = 0; i < 4; i++) {
                int side = i < 2 ? 1 : -1;
                boolean near = i == 0 || i == 3;
                solid(p, out, (near ? x : u) + side * dx, side * dy, (near ? z : v) + side * dz,
                        color, alpha, i, plane == 0 ? 0 : (v - z) / length, plane == 0 ? 1 : 0,
                        plane == 0 ? 0 : (x - u) / length);
            }
        }
    }

    static void sprite(PoseStack stack, VertexConsumer v, Quaternionf camera, double x, double y, double z,
                       double radius, int color, int alpha) {
        stack.pushPose();
        stack.translate(x, y, z);
        stack.mulPose(camera);
        quad(stack.last(), v, 0, radius, radius, color, alpha);
        stack.popPose();
    }

    static void quad(PoseStack.Pose p, VertexConsumer out, double z, double w, double h, int color, int alpha) {
        for (int i = 0; i < 4; i++) {
            int u = i == 1 || i == 2 ? 1 : 0, v = i < 2 ? 1 : 0;
            vertex(p, out, (2 * u - 1) * w, (1 - 2 * v) * h, z, color, alpha, u, v, 0, 0, 1);
        }
    }

    // Tile a triangular facet with three real quads so both diagonals and UV tangents stay defined.
    static void facet(PoseStack.Pose pose, VertexConsumer out, Vec3 a, Vec3 b, Vec3 c, int color, int alpha) {
        Vec3 normal = b.subtract(a).cross(c.subtract(a)).normalize();
        if (normal == Vec3.ZERO || alpha <= 0) return;
        Vec3 center = a.add(b).add(c).scale(1.0 / 3);
        Vec3 ab = a.lerp(b, .5), bc = b.lerp(c, .5), ca = c.lerp(a, .5);
        face(pose, out, a, ab, center, ca, normal, color, alpha);
        face(pose, out, b, bc, center, ab, normal, color, alpha);
        face(pose, out, c, ca, center, bc, normal, color, alpha);
    }

    private static void face(PoseStack.Pose p, VertexConsumer out, Vec3 a, Vec3 b, Vec3 c, Vec3 d,
                             Vec3 n, int color, int alpha) {
        solid(p, out, a.x, a.y, a.z, color, alpha, 0, n.x, n.y, n.z);
        solid(p, out, b.x, b.y, b.z, color, alpha, 1, n.x, n.y, n.z);
        solid(p, out, c.x, c.y, c.z, color, alpha, 2, n.x, n.y, n.z);
        solid(p, out, d.x, d.y, d.z, color, alpha, 3, n.x, n.y, n.z);
    }

    // Sample the central 2x2 white texels of the 32x32 halo without collapsing the UV basis.
    private static void solid(PoseStack.Pose p, VertexConsumer out, double x, double y, double z, int color, int alpha,
                              int corner, double nx, double ny, double nz) {
        float u = corner == 1 || corner == 2 ? .515625f : .484375f;
        float v = corner < 2 ? .515625f : .484375f;
        vertex(p, out, x, y, z, color, alpha, u, v, nx, ny, nz);
    }

    static void vertex(PoseStack.Pose p, VertexConsumer out, double x, double y, double z, int color, int alpha,
                       float u, float v, double nx, double ny, double nz) {
        out.vertex(p.pose(), (float) x, (float) y, (float) z)
                .color(color >> 16 & 255, color >> 8 & 255, color & 255, alpha).uv(u, v)
                .overlayCoords(OverlayTexture.NO_OVERLAY).uv2(LightTexture.FULL_BRIGHT)
                .normal(p.normal(), (float) nx, (float) ny, (float) nz).endVertex();
    }
}
