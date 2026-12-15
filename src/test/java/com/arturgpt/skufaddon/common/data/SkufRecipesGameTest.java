package com.arturgpt.skufaddon.common.data;

import com.arturgpt.skufaddon.SkufAddon;

import com.gregtechceu.gtceu.api.capability.recipe.FluidRecipeCapability;
import com.gregtechceu.gtceu.api.capability.recipe.ItemRecipeCapability;
import com.gregtechceu.gtceu.api.recipe.GTRecipe;

import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.world.item.crafting.Recipe;
import net.minecraft.world.item.crafting.RecipeManager;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;

import java.util.List;

@PrefixGameTestTemplate(false)
@GameTestHolder(SkufAddon.MOD_ID)
public final class SkufRecipesGameTest {

    private SkufRecipesGameTest() {}

    /**
     * Verifies previously conflicting/overflowing GTCEu recipes load cleanly into RecipeManager
     * with valid item and fluid I/O slot counts.
     */
    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void keyGtceuRecipesLoadWithinSlotLimits(GameTestHelper helper) {
        RecipeManager manager = helper.getLevel().getServer().getRecipeManager();
        List<String> requiredIds = List.of(
                "gtceu:chemical_reactor/circuit_2_craft_lyudskaya_board",
                "gtceu:chemical_reactor/circuit_3_craft_zapizdosh_mainframe",
                "gtceu:macerator/repair_burnt_cable_debris",
                "gtceu:centrifuge/centrifuge_burnt_cable_debris",
                "gtceu:autoclave/compress_vibe_singularity");

        for (String idStr : requiredIds) {
            ResourceLocation id = new ResourceLocation(idStr);
            Recipe<?> recipe = manager.byKey(id).orElse(null);
            if (!(recipe instanceof GTRecipe gt)) {
                helper.fail("Missing or non-GTCEu recipe in RecipeManager: " + idStr);
                return;
            }
            int itemIn = gt.getInputContents(ItemRecipeCapability.CAP).size();
            int maxItemIn = gt.recipeType.getMaxInputs(ItemRecipeCapability.CAP);
            if (itemIn > maxItemIn) {
                helper.fail(idStr + " exceeds max item inputs: " + itemIn + " > " + maxItemIn);
                return;
            }
            int fluidIn = gt.getInputContents(FluidRecipeCapability.CAP).size();
            int maxFluidIn = gt.recipeType.getMaxInputs(FluidRecipeCapability.CAP);
            if (fluidIn > maxFluidIn) {
                helper.fail(idStr + " exceeds max fluid inputs: " + fluidIn + " > " + maxFluidIn);
                return;
            }
            int fluidOut = gt.getOutputContents(FluidRecipeCapability.CAP).size();
            int maxFluidOut = gt.recipeType.getMaxOutputs(FluidRecipeCapability.CAP);
            if (fluidOut > maxFluidOut) {
                helper.fail(idStr + " exceeds max fluid outputs: " + fluidOut + " > " + maxFluidOut);
                return;
            }
        }

        // Verify centrifuge_burnt_cable_debris actually yields ugar_gas fluid output
        GTRecipe cent = (GTRecipe) manager
                .byKey(new ResourceLocation("gtceu:centrifuge/centrifuge_burnt_cable_debris")).orElseThrow();
        if (cent.getOutputContents(FluidRecipeCapability.CAP).isEmpty()) {
            helper.fail("centrifuge_burnt_cable_debris lost its ugar_gas fluid output");
            return;
        }

        helper.succeed();
    }
}
