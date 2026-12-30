package com.arturgpt.skufaddon.common.machine.singleblock.tilt;

import com.arturgpt.skufaddon.api.machine.ISaunaProvider;
import com.arturgpt.skufaddon.api.machine.ISaunaReceiver;
import com.arturgpt.skufaddon.common.data.SkufItems;
import com.arturgpt.skufaddon.common.machine.multiblock.vp.VpNetwork;

import com.gregtechceu.gtceu.api.GTValues;
import com.gregtechceu.gtceu.api.gui.GuiTextures;
import com.gregtechceu.gtceu.api.gui.fancy.FancyMachineUIWidget;
import com.gregtechceu.gtceu.api.gui.widget.SlotWidget;
import com.gregtechceu.gtceu.api.machine.IMachineBlockEntity;
import com.gregtechceu.gtceu.api.machine.SimpleTieredMachine;
import com.gregtechceu.gtceu.api.machine.trait.NotifiableEnergyContainer;
import com.gregtechceu.gtceu.api.machine.trait.RecipeAmperageEnergyContainer;
import com.gregtechceu.gtceu.api.machine.trait.RecipeLogic;
import com.gregtechceu.gtceu.api.transfer.item.CustomItemStackHandler;
import com.gregtechceu.gtceu.common.data.machines.GTMachineUtils;

import com.lowdragmc.lowdraglib.gui.texture.IGuiTexture;
import com.lowdragmc.lowdraglib.gui.texture.ResourceTexture;
import com.lowdragmc.lowdraglib.gui.widget.Widget;
import com.lowdragmc.lowdraglib.gui.widget.WidgetGroup;
import com.lowdragmc.lowdraglib.syncdata.annotation.DescSynced;
import com.lowdragmc.lowdraglib.syncdata.annotation.Persisted;
import com.lowdragmc.lowdraglib.syncdata.field.ManagedFieldHolder;

import net.minecraft.core.BlockPos;
import net.minecraft.core.particles.ParticleTypes;
import net.minecraft.core.particles.SimpleParticleType;
import net.minecraft.network.chat.Component;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.sounds.SoundEvents;
import net.minecraft.sounds.SoundSource;
import net.minecraft.util.Mth;
import net.minecraft.util.RandomSource;
import net.minecraft.world.level.Level;

import lombok.Getter;
import org.jetbrains.annotations.Nullable;

import java.util.List;

public class SkufTiltMachine extends SimpleTieredMachine implements ISaunaReceiver {

    private static final ManagedFieldHolder FIELDS = new ManagedFieldHolder(SkufTiltMachine.class,
            SimpleTieredMachine.MANAGED_FIELD_HOLDER);
    @DescSynced
    private boolean vpActive;

    // Separate from the GT recipe handlers: pipes cannot feed or empty this slot.
    @Persisted
    @DescSynced
    private final CustomItemStackHandler fuse = new CustomItemStackHandler(1) {

        @Override
        public int getSlotLimit(int slot) {
            return 1;
        }
    };

    CustomItemStackHandler fuseSlot() {
        return fuse;
    }

    boolean absorbDischarge(boolean cable, boolean gear) {
        if (!(getLevel() instanceof ServerLevel level) || !fuse.getStackInSlot(0).is(SkufItems.CAPACITOR.get()) ||
                !HiddenTiltDischarge.hasTarget(this, cable, gear))
            return false;
        fuse.setStackInSlot(0, SkufItems.BURNT_CAPACITOR.asStack());
        var pos = getPos();
        level.playSound(null, pos, SoundEvents.FIRE_EXTINGUISH, SoundSource.BLOCKS, 0.6F, 1.6F);
        level.sendParticles(ParticleTypes.ELECTRIC_SPARK, pos.getX() + 0.5, pos.getY() + 1.05, pos.getZ() + 0.5,
                8, 0.25, 0.1, 0.25, 0.05);
        return true;
    }

    @Override
    public Widget createMainPage(FancyMachineUIWidget widget) {
        // Keep the editable GT recipe template and its charger intact.
        var page = (WidgetGroup) super.createMainPage(widget);
        var slot = new SlotWidget(fuse, 0, page.getSize().width / 2 + 12, page.getSize().height - 18, true, true);
        slot.setBackground(GuiTextures.SLOT,
                new ResourceTexture("skufaddon:textures/item/capacitor.png").setColor(0x66FFFFFF));
        slot.setHoverTooltips(Component.translatable("skufaddon.tilt.fuse"),
                Component.translatable("skufaddon.tilt.fuse_hint"));
        page.addWidget(slot);
        return page;
    }

    @Override
    public ManagedFieldHolder getFieldHolder() {
        return FIELDS;
    }

    public boolean vpActive() {
        return vpActive;
    }

    public void setVpActive(boolean active) {
        if (vpActive != active) {
            vpActive = active;
            ((SkufTiltRecipeLogic) getRecipeLogic()).onBoostChanged();
        }
    }

    @Override
    public void onMachineRemoved() {
        if (saunaProvider != null) {
            saunaProvider.removeReceiver(this);
            saunaProvider = null;
        }
        if (getLevel() instanceof ServerLevel level) VpNetwork.get(level).removeTarget(getPos());
        clearInventory(fuse);
        super.onMachineRemoved();
    }

    /** How quickly the glow follows a rising target (1 = instant, target itself ramps slowly). */
    private static final float GLOW_FADE_IN = 1.0f;
    private static volatile java.util.function.BiConsumer<SkufTiltMachine, Boolean> overheatHook = (m, a) -> {};

    public static void setOverheatHook(java.util.function.BiConsumer<SkufTiltMachine, Boolean> hook) {
        overheatHook = hook != null ? hook : (m, a) -> {};
    }

    /** How quickly the glow decays once the machine leaves peak tilt (per client tick). */
    private static final float GLOW_FADE_OUT = 0.04f;

    @Nullable
    private ISaunaProvider saunaProvider;

    /** Client-only, smoothed overheat intensity in {@code [0, 1]} driving the glow and smoke. */
    @Getter
    private float clientGlowIntensity;
    private boolean clientGlowActive;

    public SkufTiltMachine(IMachineBlockEntity holder, int tier) {
        super(holder, tier, GTMachineUtils.defaultTankSizeFunction);
        fuse.setFilter(stack -> stack.is(SkufItems.CAPACITOR.get()));
        fuse.setOnContentsChanged(this::markDirty);
    }

    @Override
    @Nullable
    public ISaunaProvider getSauna() {
        return saunaProvider;
    }

    @Override
    public void setSauna(@Nullable ISaunaProvider provider) {
        this.saunaProvider = provider;
    }

    @Override
    protected RecipeLogic createRecipeLogic(Object... args) {
        return new SkufTiltRecipeLogic(this);
    }

    @Override
    protected NotifiableEnergyContainer createEnergyContainer(Object... args) {
        long voltage = GTValues.V[getTier()];
        return new RecipeAmperageEnergyContainer(this, voltage * 64L, voltage, getMaxInputOutputAmperage(), 0, 0) {

            @Override
            public long getInputAmperage() {
                long normal = super.getInputAmperage();
                var recipe = machine.getRecipeLogic().getLastRecipe();
                if (recipe == null) return normal;
                var cost = recipe.getInputEUt();
                // Preserve GT's buffer refill amp. 105 EU/t on LV needs four 32 V packets,
                // even though the exact tick cost is represented by a scalar EnergyStack.
                long packets = 1 + (cost.getTotalEU() - 1) / getInputVoltage();
                return normal + Math.max(0, packets - cost.amperage());
            }
        };
    }

    @Override
    public IGuiTexture getFancyTooltipIcon() {
        return GuiTextures.INFO_ICON;
    }

    @Override
    public boolean showFancyTooltip() {
        return true;
    }

    @Override
    public void onAddFancyInformationTooltip(List<Component> tooltips) {
        super.onAddFancyInformationTooltip(tooltips);
        if (getRecipeLogic() instanceof SkufTiltRecipeLogic tiltLogic) {
            tooltips.addAll(tiltLogic.getTiltStatusTooltip());
        }
    }

    @Override
    public void clientTick() {
        super.clientTick();
        updateOverheatVisuals();
    }

    @Override
    public void onUnload() {
        super.onUnload();
        if (isRemote() && clientGlowActive) {
            clientGlowActive = false;
            overheatHook.accept(this, false);
        }
    }

    private void updateOverheatVisuals() {
        float target = 0.0f;
        if (getRecipeLogic() instanceof SkufTiltRecipeLogic logic) {
            target = SkufTiltUtils.getOverheatProgress(logic.getTiltLevel(), logic.getTicksAtMaxTilt());
        }

        float rate = target > clientGlowIntensity ? GLOW_FADE_IN : GLOW_FADE_OUT;
        clientGlowIntensity += (target - clientGlowIntensity) * rate;
        if (clientGlowIntensity < 0.001f) {
            clientGlowIntensity = 0.0f;
        }

        boolean shouldBeActive = clientGlowIntensity > 0.01f;
        if (shouldBeActive != clientGlowActive) {
            clientGlowActive = shouldBeActive;
            overheatHook.accept(this, shouldBeActive);
        }

        if (shouldBeActive) {
            spawnOverheatParticles(clientGlowIntensity);
        }
    }

    private void spawnOverheatParticles(float intensity) {
        Level level = getLevel();
        if (level == null) {
            return;
        }
        RandomSource random = level.random;

        // Rhythmic "пыхтение": bursts of thick smoke whose frequency grows with heat.
        int puffInterval = Math.max(1, (int) Mth.lerp(intensity, 24.0f, 6.0f));
        if (getOffsetTimer() % puffInterval == 0) {
            int count = 1 + (int) (intensity * 5.0f);
            for (int i = 0; i < count; i++) {
                emitFromRandomFace(level, random, ParticleTypes.LARGE_SMOKE, intensity);
            }
        }

        // Steady wisps of smoke drifting off every side.
        if (random.nextFloat() < intensity * 0.8f) {
            emitFromRandomFace(level, random, ParticleTypes.SMOKE, intensity);
        }

        // Glowing embers once it is properly overheating.
        if (intensity > 0.6f && random.nextFloat() < (intensity - 0.6f)) {
            emitFromRandomFace(level, random, ParticleTypes.FLAME, intensity);
        }
    }

    private void emitFromRandomFace(Level level, RandomSource random, SimpleParticleType particle, float intensity) {
        BlockPos pos = getPos();
        double x = pos.getX();
        double y = pos.getY();
        double z = pos.getZ();

        double px = x + random.nextDouble();
        double py = y + random.nextDouble();
        double pz = z + random.nextDouble();
        double vx = 0.0;
        double vy = 0.0;
        double vz = 0.0;
        double out = 0.02 + intensity * 0.03;

        // Pin the spawn point to one of the six faces and push the particle outward from it.
        switch (random.nextInt(6)) {
            case 0 -> {
                py = y - 0.05;
                vy = -out * 0.4;
            }            // bottom
            case 1 -> {
                py = y + 1.05;
                vy = out + 0.03;
            }            // top
            case 2 -> {
                pz = z - 0.05;
                vz = -out;
            }                  // north
            case 3 -> {
                pz = z + 1.05;
                vz = out;
            }                   // south
            case 4 -> {
                px = x - 0.05;
                vx = -out;
            }                  // west
            default -> {
                px = x + 1.05;
                vx = out;
            }                  // east
        }

        // Smoke always drifts upward a little regardless of the face it leaves from.
        vy += 0.01 + random.nextDouble() * 0.02;

        level.addParticle(particle, px, py, pz, vx, vy, vz);
    }
}
