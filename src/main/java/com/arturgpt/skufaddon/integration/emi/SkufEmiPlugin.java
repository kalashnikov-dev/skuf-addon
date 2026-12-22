package com.arturgpt.skufaddon.integration.emi;

import com.arturgpt.skufaddon.SkufAddon;

import dev.emi.emi.api.EmiEntrypoint;
import dev.emi.emi.api.EmiPlugin;
import dev.emi.emi.api.EmiRegistry;
import dev.emi.emi.api.stack.EmiStack;
import dev.emi.emi.api.stack.FluidEmiStack;
import dev.emi.emi.api.stack.ItemEmiStack;
import dev.emi.emi.registry.EmiStackList;

@EmiEntrypoint
public final class SkufEmiPlugin implements EmiPlugin {

    @Override
    public void register(EmiRegistry registry) {
        // EMI 1.1 builds the mutable index before plugin registration and bakes search indices afterwards.
        // The public registry only offers add/remove, which would lose the original slots and variants.
        SkufIndexOrder.sort(EmiStackList.stacks, SkufEmiPlugin::path);
    }

    private static String path(EmiStack stack) {
        if (!(stack instanceof ItemEmiStack || stack instanceof FluidEmiStack)) return null;
        var id = stack.getId();
        return id != null && SkufAddon.MOD_ID.equals(id.getNamespace()) ? id.getPath() : null;
    }
}
