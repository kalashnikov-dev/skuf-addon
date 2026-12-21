package com.arturgpt.skufaddon.common.data;

import com.arturgpt.skufaddon.SkufAddon;

import com.gregtechceu.gtceu.api.GTValues;
import com.gregtechceu.gtceu.api.capability.recipe.FluidRecipeCapability;
import com.gregtechceu.gtceu.api.capability.recipe.ItemRecipeCapability;
import com.gregtechceu.gtceu.api.recipe.GTRecipe;
import com.gregtechceu.gtceu.api.recipe.ingredient.FluidIngredient;

import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.world.item.crafting.Ingredient;
import net.minecraft.world.item.crafting.Recipe;
import net.minecraft.world.item.crafting.RecipeManager;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;
import net.minecraftforge.registries.ForgeRegistries;

import java.util.List;
import java.util.Map;
import java.util.Set;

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
                "gtceu:assembler/craft_casing_pohuit_reinforced",
                "gtceu:assembler/vashche_pohuy",
                "gtceu:assembler/vp_relay",
                "gtceu:assembler/vp_transmitter",
                "gtceu:assembler/vp_casing_batch",
                "gtceu:assembler/vp_synchronizer",
                "gtceu:chemical_reactor/circuit_2_craft_lyudskaya_board",
                "gtceu:chemical_reactor/circuit_3_craft_zapizdosh_mainframe",
                "gtceu:macerator/repair_burnt_cable_debris",
                "gtceu:centrifuge/centrifuge_burnt_cable_debris",
                "gtceu:autoclave/compress_vibe_singularity");

        // RecipeManager also contains recipes rejected by GT's machine lookup during staging.
        for (String idStr : requiredIds) {
            ResourceLocation id = new ResourceLocation(idStr);
            Recipe<?> recipe = manager.byKey(id).orElse(null);
            if (!(recipe instanceof GTRecipe gt)) {
                helper.fail("Missing or non-GTCEu recipe in RecipeManager: " + idStr);
                return;
            }
            if (id.getPath().startsWith("assembler/")) {
                if (!indexed(gt) || gt.getInputEUt().getTotalEU() != GTValues.VA[GTValues.IV]) {
                    helper.fail("Not available in the IV assembler lookup: " + id);
                    return;
                }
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

        // Catch stale recipes even if they have a different name or run in a different machine.
        var vpParts = Set.of(SkufMultiblockMachines.VP.asStack().getItem(),
                SkufMultiblockMachines.VP_RELAY.asStack().getItem(), SkufBlocks.VP_TRANSMITTER.asItem(),
                SkufBlocks.CASING_POHUIT_REINFORCED.asItem(), SkufItems.VP_SYNCHRONIZER.get());
        for (var recipe : manager.getRecipes()) {
            if (!(recipe instanceof GTRecipe gt) || requiredIds.contains(gt.getId().toString())) continue;
            for (var output : gt.getOutputContents(ItemRecipeCapability.CAP)) {
                if (!(output.getContent() instanceof Ingredient ingredient)) continue;
                for (var stack : ingredient.getItems()) {
                    if (vpParts.contains(stack.getItem())) {
                        helper.fail("Unexpected VP recipe: " + gt.getId());
                        return;
                    }
                }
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

    private static boolean indexed(GTRecipe gt) {
        var items = gt.getInputContents(ItemRecipeCapability.CAP).stream()
                .<Object>map(c -> ((Ingredient) c.getContent()).getItems()[0]).toList();
        var fluids = gt.getInputContents(FluidRecipeCapability.CAP).stream()
                .<Object>map(c -> ((FluidIngredient) c.getContent()).getStacks()[0]).toList();
        return gt.recipeType.db().find(Map.of(ItemRecipeCapability.CAP, items, FluidRecipeCapability.CAP, fluids),
                candidate -> candidate.getId().equals(gt.getId())) != null;
    }
}
