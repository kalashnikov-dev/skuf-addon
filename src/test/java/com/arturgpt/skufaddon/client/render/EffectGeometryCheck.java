package com.arturgpt.skufaddon.client.render;

import net.minecraft.client.renderer.LightTexture;
import net.minecraft.client.renderer.texture.OverlayTexture;
import net.minecraft.world.phys.Vec3;

import com.mojang.blaze3d.vertex.BufferBuilder;
import com.mojang.blaze3d.vertex.DefaultVertexFormat;
import com.mojang.blaze3d.vertex.PoseStack;
import com.mojang.blaze3d.vertex.VertexFormat;
import org.joml.Quaternionf;
import org.joml.Vector3f;

import java.nio.ByteBuffer;
import java.nio.ByteOrder;

/** Exercise the real 1.20.1 NEW_ENTITY buffer without a game client or GL context. */
public final class EffectGeometryCheck {

    public static void main(String[] args) {
        if (!EffectPass.visible()) throw new AssertionError("Effects hidden outside a shadow pass");
        var stack = new PoseStack();
        stack.mulPose(new Quaternionf().rotateXYZ(.4f, -.8f, .25f));
        var out = new BufferBuilder(2048);
        out.begin(VertexFormat.Mode.QUADS, DefaultVertexFormat.NEW_ENTITY);
        EffectGeometry.beam(stack.last(), out, 1, 2, 1, 2, .2, 0xffffff, 255);
        EffectGeometry.beam(stack.last(), out, 1, 2, -3, 5, .2, 0xffffff, 255);
        EffectGeometry.sprite(stack, out, new Quaternionf().rotateY(.7f), 1, 2, 3, 1, 0xffffff, 255);
        EffectGeometry.facet(stack.last(), out, new Vec3(0, 1, 0), new Vec3(1, 0, 0), new Vec3(0, 0, 1), 0xffffff, 255);
        var batch = out.end();
        try {
            if (batch.drawState().vertexCount() != 24) throw new AssertionError("Unexpected number of quads");
            var data = batch.vertexBuffer().order(ByteOrder.nativeOrder());
            while (data.hasRemaining()) checkQuad(data);
        } finally {
            batch.release();
        }
    }

    private static void checkQuad(ByteBuffer data) {
        var pos = new Vector3f[4];
        var normal = new Vector3f[4];
        var uv = new Vector3f[4];
        for (int i = 0; i < 4; i++) {
            pos[i] = new Vector3f(data.getFloat(), data.getFloat(), data.getFloat());
            data.getInt(); // RGBA
            uv[i] = new Vector3f(data.getFloat(), data.getFloat(), 0);
            if (data.getInt() != OverlayTexture.NO_OVERLAY || data.getInt() != LightTexture.FULL_BRIGHT)
                throw new AssertionError("Invalid overlay or lightmap");
            normal[i] = new Vector3f(data.get(), data.get(), data.get()).div(127);
            data.get(); // padding
        }
        for (int i = 0; i < 4; i++) {
            var n = cross(pos, i).normalize();
            if (!(n.dot(normal[i]) > .98f && Math.abs(cross(uv, i).z) > 1e-6f))
                throw new AssertionError("Invalid orientation or degenerate UVs at corner " + i);
        }
    }

    private static Vector3f cross(Vector3f[] points, int i) {
        var next = new Vector3f(points[(i + 1) % 4]).sub(points[i]);
        var prev = new Vector3f(points[(i + 3) % 4]).sub(points[i]);
        return next.cross(prev);
    }
}
