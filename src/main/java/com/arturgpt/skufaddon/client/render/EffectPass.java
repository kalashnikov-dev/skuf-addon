package com.arturgpt.skufaddon.client.render;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraftforge.client.event.RenderLevelStageEvent;

import java.lang.invoke.MethodHandleProxies;
import java.lang.invoke.MethodHandles;
import java.lang.invoke.MethodType;
import java.util.function.BooleanSupplier;

/** Light, decals and diagnostic overlays must never become shadow casters. */
final class EffectPass {

    private static final BooleanSupplier SHADOW = shadowProbe();

    private EffectPass() {}

    static boolean visible() {
        return !SHADOW.getAsBoolean();
    }

    static boolean overlay(RenderLevelStageEvent event) {
        return event.getStage() == RenderLevelStageEvent.Stage.AFTER_TRANSLUCENT_BLOCKS && visible();
    }

    // Oculus exposes the public Iris API. Bind once, but query the current pass on every draw:
    // the player can switch packs without reloading the world.
    private static BooleanSupplier shadowProbe() {
        try {
            Class<?> api = Class.forName("net.irisshaders.iris.api.v0.IrisApi");
            var lookup = MethodHandles.publicLookup();
            var instance = api.getMethod("getInstance").invoke(null);
            var probe = lookup.findVirtual(api, "isRenderingShadowPass", MethodType.methodType(boolean.class));
            return MethodHandleProxies.asInterfaceInstance(BooleanSupplier.class, probe.bindTo(instance));
        } catch (ClassNotFoundException absent) {
            return () -> false;
        } catch (ReflectiveOperationException | LinkageError | RuntimeException incompatible) {
            SkufAddon.LOGGER.warn("Could not bind Iris shadow pass API", incompatible);
            return () -> false;
        }
    }
}
