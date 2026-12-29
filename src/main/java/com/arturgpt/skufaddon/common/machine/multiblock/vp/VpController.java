package com.arturgpt.skufaddon.common.machine.multiblock.vp;

import com.arturgpt.skufaddon.common.config.SkufBalanceConfig;
import com.arturgpt.skufaddon.common.data.SkufBlocks;
import com.arturgpt.skufaddon.common.machine.multiblock.endgame.Milestones;
import com.arturgpt.skufaddon.common.machine.singleblock.tilt.SkufTiltMachine;

import com.gregtechceu.gtceu.api.GTValues;
import com.gregtechceu.gtceu.api.block.property.GTBlockStateProperties;
import com.gregtechceu.gtceu.api.machine.IMachineBlockEntity;
import com.gregtechceu.gtceu.api.machine.feature.IMachineLife;
import com.gregtechceu.gtceu.api.machine.feature.multiblock.IMultiPart;
import com.gregtechceu.gtceu.api.machine.multiblock.CoilWorkableElectricMultiblockMachine;
import com.gregtechceu.gtceu.api.machine.trait.RecipeLogic;
import com.gregtechceu.gtceu.api.pattern.error.PatternStringError;
import com.gregtechceu.gtceu.common.block.CoilBlock;

import com.lowdragmc.lowdraglib.gui.modular.ModularUI;

import net.minecraft.core.BlockPos;
import net.minecraft.core.particles.ParticleTypes;
import net.minecraft.network.chat.Component;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.entity.player.Player;
import net.minecraft.world.level.block.Block;

import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.stream.Stream;

public final class VpController extends CoilWorkableElectricMultiblockMachine implements IMachineLife {

    private static final int[] CHANNELS = { 4, 8, 12, 20, 32 };

    public static void setHighlightHook(java.util.function.Consumer<BlockPos> hook) {
        VpPanel.setHighlightHook(hook);
    }

    private final Set<VpNetwork.Link> paid = new HashSet<>();
    private long checkedTick = Long.MIN_VALUE;
    private int draw;

    public VpController(IMachineBlockEntity holder) {
        super(holder);
    }

    @Override
    public boolean checkPattern() {
        if (!super.checkPattern()) return false;
        // Only energy hatches are GT parts here. One EV hatch alone cannot supply an IV network.
        Set<IMultiPart> hatches = getMultiblockState().getMatchContext().getOrCreate("parts", HashSet::new);
        if (hatches.size() == 1 && hatches.iterator().next().self().getDefinition().getTier() < GTValues.IV) {
            getMultiblockState().setError(new PatternStringError("skufaddon.vp.power_tier"));
            return false;
        }
        return true;
    }

    static int limit(int tier) {
        return tier < GTValues.IV ? 0 : CHANNELS[Math.min(GTValues.UHV, tier) - GTValues.IV];
    }

    int capacity() {
        return limit(networkTier());
    }

    int networkTier() {
        // The superclass determines the input tier, including GT's dual-hatch bonus.
        return isRecipeLogicAvailable() ? Math.min(getTier(), coilLimit()) : 0;
    }

    int coilLimit() {
        return Math.min(GTValues.UHV, GTValues.IV + getCoilTier() - CoilBlock.CoilType.RTMALLOY.getTier());
    }

    static int baseDraw(int tier) {
        return 4 * relayDraw(tier);
    }

    static int relayDraw(int tier) {
        if (tier < GTValues.IV) return 0;
        return SkufBalanceConfig.VP_IV_RELAY_EUT.get() << (Math.min(tier, GTValues.UHV) - GTValues.IV);
    }

    static int cost(int tier, int connections) {
        return baseDraw(tier) + relayDraw(tier) * Math.min(connections, limit(tier));
    }

    int usage() {
        return draw;
    }

    // The slot belongs to the relay even when disabled. Its station can be idle or unbound.
    private Stream<VpNetwork.Link> enabledRelays(ServerLevel level) {
        return VpNetwork.get(level).members(getPos()).stream().limit(capacity())
                .filter(link -> link.enabled && level.shouldTickBlocksAt(link.relay) &&
                        VpNetwork.loaded(level, link.relay) instanceof VpRelay &&
                        !level.hasNeighborSignal(link.relay));
    }

    int requiredDraw(ServerLevel level) {
        return cost(networkTier(), (int) enabledRelays(level).count());
    }

    String stateKey() {
        return recipeLogic.isWorking() && canSupply() ? "active" : "off";
    }

    public void describe(List<Component> lines) {
        if (!(getLevel() instanceof ServerLevel level)) return;
        var links = VpNetwork.get(level).members(getPos());
        int tier = networkTier();
        int slots = limit(tier);
        lines.add(Component.literal((slots == 0 ? "—" : GTValues.VNF[tier]) + "  ")
                .append(Component.translatable("skufaddon.vp." + stateKey())));
        if (slots == 0) {
            lines.add(Component.translatable("skufaddon.vp.invalid"));
        } else {
            lines.add(Component.translatable("skufaddon.vp.tiers", GTValues.VN[getTier()], GTValues.VN[coilLimit()]));
        }
        lines.add(Component.translatable("skufaddon.vp.summary", Math.min(links.size(), slots), slots,
                links.stream().limit(slots).filter(link -> link.target != null).count()));
        lines.add(links.size() > slots ? Component.translatable("skufaddon.vp.reserved", links.size() - slots) :
                Component.translatable("skufaddon.vp.rate", baseDraw(tier), relayDraw(tier)));
        lines.add(Component.translatable("skufaddon.vp.draw", usage(), requiredDraw(level)));
    }

    private void clearSupply() {
        paid.clear();
        draw = 0;
    }

    @Override
    protected RecipeLogic createRecipeLogic(Object... args) {
        return new RecipeLogic(this) {

            @Override
            public void serverTick() {
                supply();
            }

            @Override
            public void setWorkingEnabled(boolean enabled) {
                setSuspendAfterFinish(false);
                setStatus(enabled ? Status.IDLE : Status.SUSPEND);
                if (!enabled) clearSupply();
            }
        };
    }

    private boolean canSupply() {
        return !isInValid() && energyContainer != null && capacity() > 0 && isWorkingEnabled() &&
                getLevel().shouldTickBlocksAt(getPos()) && !getLevel().hasNeighborSignal(getPos());
    }

    // The controller, relay and consumer can tick in any order. Charge the network once, up front.
    private void supply() {
        if (!(getLevel() instanceof ServerLevel level) || checkedTick == level.getGameTime()) return;
        checkedTick = level.getGameTime();
        clearSupply();
        if (canSupply()) {
            enabledRelays(level).forEach(paid::add);
            int amount = cost(networkTier(), paid.size());
            if (energyContainer.getEnergyStored() >= amount && energyContainer.removeEnergy(amount) == amount) {
                draw = amount;
                // Recheck for players arriving at an already running installation.
                if (getOffsetTimer() % 20 == 0 && commissioned(level)) {
                    Milestones.nearby(level, getPos(), "vp_commission");
                }
            } else {
                paid.clear();
            }
        }
        if (!recipeLogic.isSuspend()) {
            recipeLogic.setStatus(draw == 0 ? RecipeLogic.Status.IDLE : RecipeLogic.Status.WORKING);
        }
    }

    boolean commissioned(ServerLevel level) {
        // VpNetwork.bind gives each station a single relay. Unbound relays still cost EU.
        return paid.stream().filter(link -> hasStation(level, link)).limit(2).count() == 2;
    }

    private boolean hasStation(ServerLevel level, VpNetwork.Link link) {
        return link.enabled && link.target != null &&
                level.shouldTickBlocksAt(link.relay) && !level.hasNeighborSignal(link.relay) &&
                level.shouldTickBlocksAt(link.target) &&
                VpNetwork.loaded(level, link.target) instanceof SkufTiltMachine;
    }

    boolean transmits(VpNetwork.Link link) {
        if (!(getLevel() instanceof ServerLevel level) || !canSupply()) return false;
        supply();
        return draw > 0 && paid.contains(link) && hasStation(level, link);
    }

    @Override
    public void onStructureFormed() {
        super.onStructureFormed();
        updateActiveBlocks(recipeLogic.isWorking());
    }

    @Override
    public void updateActiveBlocks(boolean active) {
        // GT also collects ActiveBlocks in wildcard cells. Only touch the two rings of this hand.
        if (activeBlocks == null || !(getLevel() instanceof ServerLevel level)) return;
        BlockPos axis = getPos().relative(getFrontFacing().getOpposite(), 3);
        for (long packed : activeBlocks) {
            BlockPos pos = BlockPos.of(packed);
            if (!level.isLoaded(pos)) continue;
            int height = pos.getY() - axis.getY();
            int depth = Math.abs(pos.subtract(axis).get(getFrontFacing().getAxis()));
            int width = Math.abs(pos.subtract(axis).get(getFrontFacing().getClockWise().getAxis()));
            var state = level.getBlockState(pos);
            if (depth > 1 || !state.hasProperty(GTBlockStateProperties.ACTIVE)) continue;
            if ((height == 17 && Math.max(width, depth) == 1 && state.is(SkufBlocks.VP_TRANSMITTER.get())) ||
                    (height == 2 && width <= 2 && (depth == 1 || width == 2) &&
                            state.getBlock() instanceof CoilBlock)) {
                var next = state.setValue(GTBlockStateProperties.ACTIVE, active);
                if (state != next) level.setBlock(pos, next, Block.UPDATE_CLIENTS | Block.UPDATE_KNOWN_SHAPE);
            }
        }
    }

    @Override
    public void onStructureInvalid() {
        clearSupply();
        super.onStructureInvalid();
    }

    @Override
    public void onPartUnload() {
        clearSupply();
        if (recipeLogic.isWorking()) recipeLogic.setStatus(RecipeLogic.Status.IDLE);
        super.onPartUnload();
    }

    @Override
    public void onMachineRemoved() {
        if (getLevel() instanceof ServerLevel level) VpNetwork.get(level).removeController(getPos());
    }

    @Override
    public ModularUI createUI(Player player) {
        return VpPanel.controller(this, player);
    }

    @Override
    public void clientTick() {
        super.clientTick();
        if (!recipeLogic.isWorking()) return;
        var level = getLevel();
        var front = getFrontFacing();
        BlockPos axis = getPos().relative(front.getOpposite(), 3);
        long phase = level.getGameTime() % 80;
        if (phase % 5 == 0) {
            level.addParticle(ParticleTypes.ELECTRIC_SPARK, axis.getX() + 0.5, axis.getY() + 19.05,
                    axis.getZ() + 0.5, 0, 0.08, 0);
        }
        if (phase < 32) {
            double height = 2.5 + phase * 0.5;
            double radius = height < 11 ? 2.65 : 1.65;
            for (int side : new int[] { 1, -1 }) {
                level.addParticle(ParticleTypes.END_ROD, axis.getX() + 0.5 + front.getStepX() * radius * side,
                        axis.getY() + height, axis.getZ() + 0.5 + front.getStepZ() * radius * side,
                        0, 0.045, 0);
            }
        }
    }
}
