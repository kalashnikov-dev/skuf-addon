package com.arturgpt.skufaddon.client.render;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.client.renderer.MultiBufferSource;
import net.minecraft.client.renderer.RenderType;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.world.inventory.InventoryMenu;

import com.mojang.blaze3d.systems.RenderSystem;
import com.mojang.blaze3d.vertex.BufferBuilder;
import com.mojang.blaze3d.vertex.DefaultVertexFormat;
import com.mojang.blaze3d.vertex.VertexFormat;
import org.lwjgl.opengl.GL11;

import java.util.OptionalDouble;

/** World materials. Use the same entity shader and vertex contract with or without a shader pack. */
final class EffectLayers extends RenderType {

    static final RenderType LIGHT = glow("effect/collision");
    static final RenderType OVERHEAT = emissive("overheat", InventoryMenu.BLOCK_ATLAS, false);
    static final RenderType FILL = create("skufaddon_reveal", DefaultVertexFormat.POSITION_COLOR,
            VertexFormat.Mode.QUADS, 1024, false, false, CompositeState.builder()
                    .setShaderState(POSITION_COLOR_SHADER).setTransparencyState(TRANSLUCENT_TRANSPARENCY)
                    .setCullState(NO_CULL).setDepthTestState(NO_DEPTH_TEST).setWriteMaskState(COLOR_WRITE)
                    .createCompositeState(false));
    static final RenderType OUTLINE = create("skufaddon_outline", DefaultVertexFormat.POSITION_COLOR_NORMAL,
            VertexFormat.Mode.LINES, 1024, false, false, CompositeState.builder()
                    .setShaderState(RENDERTYPE_LINES_SHADER).setLineState(new LineStateShard(OptionalDouble.of(3)))
                    .setCullState(NO_CULL).setDepthTestState(NO_DEPTH_TEST).setWriteMaskState(COLOR_WRITE)
                    .createCompositeState(false));

    // Stage events have no caller-owned buffer. Keep their flushes isolated from deferred entity batches.
    static final MultiBufferSource.BufferSource OVERLAYS = MultiBufferSource.immediate(new BufferBuilder(32768));

    private EffectLayers(String name, VertexFormat format, VertexFormat.Mode mode, int size, boolean damage,
                         boolean sort,
                         Runnable setup, Runnable clear) {
        super(name, format, mode, size, damage, sort, setup, clear);
    }

    static RenderType surface(String texture) {
        return entityTranslucentEmissive(SkufAddon.id("textures/" + texture + ".png"), false);
    }

    static RenderType glow(String texture) {
        return emissive(texture, SkufAddon.id("textures/" + texture + ".png"), true);
    }

    private static RenderType emissive(String name, ResourceLocation texture, boolean additive) {
        return create("skufaddon_" + name, DefaultVertexFormat.NEW_ENTITY, VertexFormat.Mode.QUADS,
                32768, false, !additive, CompositeState.builder()
                        .setShaderState(RENDERTYPE_ENTITY_TRANSLUCENT_EMISSIVE_SHADER)
                        .setTextureState(new TextureStateShard(texture, false, false))
                        .setOverlayState(OVERLAY).setLightmapState(LIGHTMAP)
                        .setTransparencyState(additive ? LIGHTNING_TRANSPARENCY : TRANSLUCENT_TRANSPARENCY)
                        .setLayeringState(additive ? NO_LAYERING : POLYGON_OFFSET_LAYERING)
                        .setCullState(NO_CULL).setDepthTestState(LEQUAL_DEPTH_TEST).setWriteMaskState(COLOR_WRITE)
                        .createCompositeState(false));
    }

    // In 1.20.1 NO_DEPTH_TEST leaves the current test untouched. Scope the change to this draw only.
    static void flushThroughWalls(RenderType layer) {
        boolean depth = GL11.glIsEnabled(GL11.GL_DEPTH_TEST);
        RenderSystem.disableDepthTest();
        try {
            OVERLAYS.endBatch(layer);
        } finally {
            if (depth) RenderSystem.enableDepthTest();
        }
    }
}
