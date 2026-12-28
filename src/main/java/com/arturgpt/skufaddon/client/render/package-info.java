/**
 * World effects shared by machines and diagnostic tools.
 *
 * <p>
 * For a new DynamicRender, check {@code EffectPass.visible()} before requesting a buffer.
 * Use the caller's MultiBufferSource and finish a layer before requesting another one.
 * Never flush the caller's buffers. Cache materials from {@code EffectLayers.glow} (additive)
 * or {@code EffectLayers.surface} (alpha). Emit complete entity vertices with EffectGeometry.
 * Beams and facets sample the center of EffectLayers.LIGHT. Keep normals aligned with winding
 * and give each face nonzero UV area, even when it should look like a solid color.
 *
 * <p>
 * Stage overlays use {@code EffectPass.overlay(event)} and the private overlay batch.
 * Reserve through-wall drawing for intentional diagnostics. Keep optional shader APIs in EffectPass.
 *
 * <p>
 * Run {@code gradlew checkEffectGeometry} for CPU-side verification. Visual checks still need
 * a client: toggle a pack in the same world, check occlusion, shadow maps and overlapping glows.
 */
package com.arturgpt.skufaddon.client.render;
