package com.arturgpt.skufaddon.common.machine.multiblock.endgame;

import com.gregtechceu.gtceu.api.gui.GuiTextures;
import com.gregtechceu.gtceu.api.gui.fancy.ConfiguratorPanel;
import com.gregtechceu.gtceu.api.gui.fancy.IFancyConfiguratorButton;
import com.gregtechceu.gtceu.api.machine.IMachineBlockEntity;
import com.gregtechceu.gtceu.api.recipe.GTRecipe;
import com.gregtechceu.gtceu.api.recipe.RecipeHelper;

import com.lowdragmc.lowdraglib.syncdata.annotation.DescSynced;
import com.lowdragmc.lowdraglib.syncdata.annotation.Persisted;
import com.lowdragmc.lowdraglib.syncdata.field.ManagedFieldHolder;

import net.minecraft.core.BlockPos;
import net.minecraft.network.chat.Component;
import net.minecraft.server.level.ServerLevel;

import java.util.List;

import static com.arturgpt.skufaddon.common.config.SkufBalanceConfig.*;
import static com.arturgpt.skufaddon.common.machine.multiblock.endgame.LinkedStation.tr;

public final class SilenceTransmitter extends PaidBatchMachine {

    private static final ManagedFieldHolder STORAGE = new ManagedFieldHolder(SilenceTransmitter.class, FIELDS);
    @DescSynced
    private boolean fieldActive;
    @Persisted
    @DescSynced
    private boolean boundary;
    @DescSynced
    private int radius;
    private int targets, jams;

    public SilenceTransmitter(IMachineBlockEntity holder) {
        super(holder);
    }

    @Override
    public ManagedFieldHolder getFieldHolder() {
        return STORAGE;
    }

    public boolean fieldActive() {
        return fieldActive;
    }

    public boolean boundary() {
        return boundary;
    }

    void setBoundary(boolean value) {
        this.boundary = value;
    }

    public int radius() {
        return radius;
    }

    int targets() {
        return targets;
    }

    int jams() {
        return jams;
    }

    @Override
    public void onStructureFormed() {
        super.onStructureFormed();
        if (getLevel() instanceof ServerLevel level) {
            // Legacy cassette towers saved WORKING to animate the field, without a GT recipe.
            if (recipeLogic.isWorking() && recipeLogic.getLastRecipe() == null) recipeLogic.resetRecipeLogic();
            VtykanieFields.of(level).add(this);
        }
    }

    private void stopField() {
        if (getLevel() instanceof ServerLevel level) {
            fieldActive = false;
            targets = jams = 0;
            VtykanieFields.detach(level, this);
        }
    }

    @Override
    public void onStructureInvalid() {
        stopField();
        super.onStructureInvalid();
    }

    @Override
    public void onPartUnload() {
        stopField();
        super.onPartUnload();
    }

    @Override
    public void onUnload() {
        stopField();
        super.onUnload();
    }

    boolean covers(BlockPos pos) {
        long dx = pos.getX() - getPos().getX(), dz = pos.getZ() - getPos().getZ();
        int r = VT_RADIUS.get();
        return dx * dx + dz * dz <= r * r;
    }

    void payField(ServerLevel level, int reach) {
        radius = reach;
        targets = jams = 0;
        int cost = VT_FIELD_EUT.get();
        fieldActive = !isInValid() && level.shouldTickBlocksAt(getPos()) && isRecipeLogicAvailable() &&
                energyContainer != null && energyContainer.getEnergyStored() >= cost &&
                energyContainer.removeEnergy(cost) == cost;
    }

    void count(boolean jammed) {
        targets++;
        if (jammed) jams++;
    }

    void publish(ServerLevel level) {
        // Old advancement IDs keep FTB progress. Retry for players arriving at an already active tower.
        if (targets > 0 && getOffsetTimer() % 20 == 0) Milestones.nearby(level, getPos(), "tower_link");
    }

    @Override
    protected boolean productionPowered() {
        if (!fieldActive) return false;
        // Hold the paid batch instead of tripping GT's five-failure power latch. Starting a new
        // batch still uses GT's tick simulation. A completed batch can unload without recipe EU.
        var recipe = recipeLogic.getLastRecipe();
        return recipe == null || recipeLogic.getProgress() >= recipeLogic.getDuration() ||
                energyContainer.getEnergyStored() >= RecipeHelper.getRealEUt(recipe).getTotalEU();
    }

    @Override
    protected void completed(GTRecipe recipe) {
        if (recipe.id.getPath().endsWith("/tower_imprint") && getLevel() instanceof ServerLevel level)
            Milestones.nearby(level, getPos(), "stable_minute");
    }

    @Override
    public void addDisplayText(List<Component> lines) {
        describeField(lines);
        super.addDisplayText(lines);
    }

    public void describeField(List<Component> lines) {
        if (isFormed()) {
            lines.add(
                    tr(!fieldActive ? "field_off" : jams > 0 ? "field_jam" : targets > 0 ? "field_on" : "field_idle"));
            lines.add(tr("coverage", radius, targets, jams));
            var recipe = recipeLogic.getLastRecipe();
            long draw = recipeLogic.isWorking() && recipe != null ? RecipeHelper.getRealEUt(recipe).getTotalEU() : 0;
            lines.add(tr("field_cost", fieldActive ? VT_FIELD_EUT.get() : 0, VT_FIELD_EUT.get()));
            lines.add(tr("production", draw, (int) (100 * recipeLogic.getProgressPercent())));
        }
    }

    @Override
    public void attachConfigurators(ConfiguratorPanel panel) {
        super.attachConfigurators(panel);
        panel.attachConfigurators(new IFancyConfiguratorButton.Toggle(
                GuiTextures.BUTTON_SWITCH_VIEW.getSubTexture(0, 0, 1, .5),
                GuiTextures.BUTTON_SWITCH_VIEW.getSubTexture(0, .5, 1, .5),
                this::boundary, (click, value) -> boundary = value)
                .setTooltipsSupplier(on -> List.of(tr(on ? "hide_field" : "show_field"))));
    }
}
