package com.arturgpt.skufaddon.common.machine.multiblock.endgame;

import com.arturgpt.skufaddon.SkufAddon;

import com.gregtechceu.gtceu.api.machine.MetaMachine;

import net.minecraft.commands.Commands;
import net.minecraft.core.BlockPos;
import net.minecraft.core.registries.Registries;
import net.minecraft.nbt.CompoundTag;
import net.minecraft.network.protocol.game.*;
import net.minecraft.resources.*;
import net.minecraft.server.level.*;
import net.minecraft.world.level.Level;
import net.minecraft.world.level.levelgen.Heightmap;
import net.minecraft.world.phys.AABB;
import net.minecraftforge.event.RegisterCommandsEvent;
import net.minecraftforge.event.TickEvent;
import net.minecraftforge.eventbus.api.SubscribeEvent;
import net.minecraftforge.fml.common.Mod;

import static com.arturgpt.skufaddon.common.machine.multiblock.endgame.LinkedStation.tr;

@Mod.EventBusSubscriber(modid = SkufAddon.MOD_ID)
public final class VillageTravel {

    private VillageTravel() {}

    public static final ResourceKey<Level> PGT = ResourceKey.create(Registries.DIMENSION, SkufAddon.id("pgt"));
    private static final String TRIP = "skufaddon:bus";
    static final BlockPos ARRIVAL = new BlockPos(-658, 67, -2550);
    static final BlockPos STOP = new BlockPos(-658, 67, -2540);
    static final BlockPos SUNSET = new BlockPos(-558, 67, -2608);
    private static final BlockPos OLD_STOP = new BlockPos(0, 65, 5);
    private static final String DELAY = "skufaddon:next_bus";

    public static void cross(VillageGate gate, ServerLevel level) {
        if (level.dimension() == PGT) return;
        var front = gate.getFrontFacing();
        var passage = new AABB(gate.threshold()).expandTowards(0, 8, 0)
                .inflate(4 * Math.abs(front.getStepZ()), 0, 4 * Math.abs(front.getStepX()));
        for (var player : level.getPlayers(p -> eligible(p) && passage.intersects(p.getBoundingBox())))
            enter(player, gate);
    }

    private static boolean eligible(ServerPlayer p) {
        return p.isAlive() && !p.isPassenger() && !p.isVehicle() && !p.isSleeping() && !p.isChangingDimension() &&
                p.getPersistentData().getLong(DELAY) <= p.getServer().overworld().getGameTime();
    }

    static void enter(ServerPlayer p, VillageGate gate) {
        var level = p.getServer().getLevel(PGT);
        if (level == null || !Novokopiyskoe.seed(p.getServer())) {
            p.displayClientMessage(tr("no_village"), true);
            return;
        }
        // The original settlement stays where it was in older saves.
        level.getChunkAt(ARRIVAL);
        if (level.getHeight(Heightmap.Types.WORLD_SURFACE, ARRIVAL.getX(), ARRIVAL.getZ()) < 66 &&
                level.getHeight(Heightmap.Types.WORLD_SURFACE, STOP.getX(), STOP.getZ()) < 66) {
            p.displayClientMessage(tr("no_village"), true);
            return;
        }
        var arrival = safe(level, ARRIVAL);
        if (arrival == null) {
            p.displayClientMessage(tr("blocked"), true);
            return;
        }
        var trip = new CompoundTag();
        trip.putString("from", gate.getLevel().dimension().location().toString());
        trip.putLong("gate", gate.getPos().asLong());
        p.getPersistentData().put(TRIP, trip);
        move(p, level, arrival, 90);
        if (p.level() != level) return;
        Milestones.grant(p, "gate_peace");
        Milestones.grant(p, "gate_open");
        Milestones.grant(p, "visit_pgt");
        p.connection.send(new ClientboundSetTitlesAnimationPacket(10, 60, 10));
        p.connection.send(new ClientboundSetSubtitleTextPacket(tr("subtitle")));
        p.connection.send(new ClientboundSetTitleTextPacket(tr("title")));
        p.sendSystemMessage(tr("return"));
    }

    private static void move(ServerPlayer p, ServerLevel to, BlockPos pos, float yaw) {
        p.getPersistentData().putLong(DELAY, p.getServer().overworld().getGameTime() + 60);
        p.teleportTo(to, pos.getX() + .5, pos.getY(), pos.getZ() + .5, yaw, 0);
        p.setDeltaMovement(0, 0, 0);
        p.fallDistance = 0;
    }

    @org.jetbrains.annotations.Nullable
    static BlockPos safe(ServerLevel level, BlockPos pos) {
        level.getChunkAt(pos);
        for (var p : BlockPos.withinManhattan(pos, 5, 4, 5)) {
            if (!level.getWorldBorder().isWithinBounds(p) || !level.isInWorldBounds(p.above()) || !level.isLoaded(p))
                continue;
            var floor = level.getBlockState(p.below());
            if (floor.isFaceSturdy(level, p.below(), net.minecraft.core.Direction.UP) &&
                    !floor.is(net.minecraft.world.level.block.Blocks.MAGMA_BLOCK) &&
                    !floor.is(net.minecraft.world.level.block.Blocks.CAMPFIRE) && level.isEmptyBlock(p) &&
                    level.isEmptyBlock(p.above()))
                return p.immutable();
        }
        // Never send a returning player into a sealed gate, the void or the Nether roof.
        return null;
    }

    static void back(ServerPlayer p) {
        var trip = p.getPersistentData().getCompound(TRIP);
        var id = ResourceLocation.tryParse(trip.getString("from"));
        var source = id == null ? null : p.getServer().getLevel(ResourceKey.create(Registries.DIMENSION, id));
        var pos = BlockPos.of(trip.getLong("gate"));
        if (source != null && source.dimension() != PGT && source.getWorldBorder().isWithinBounds(pos)) {
            source.getChunkAt(pos);
            if (MetaMachine.getMachine(source, pos) instanceof VillageGate gate && gate.locked()) {
                var landing = safe(source, pos.above());
                if (landing != null) {
                    move(p, source, landing, gate.getFrontFacing().toYRot());
                    return;
                }
            }
        }
        var world = p.getServer().overworld();
        var spawn = world.getSharedSpawnPos();
        var landing = safe(world, spawn);
        for (int i = 0; landing == null && i < 9; i++) {
            var candidate = spawn.offset((i % 3 - 1) * 8, 0, (i / 3 - 1) * 8);
            landing = safe(world, world.getHeightmapPos(Heightmap.Types.MOTION_BLOCKING_NO_LEAVES, candidate));
        }
        // A shared spawn can be submerged (including in a fresh GameTest world).
        // Prefer the remains of the departure platform over a drop into open water.
        if (landing == null && source != null && source.dimension() != PGT &&
                source.getWorldBorder().isWithinBounds(pos)) {
            var platform = safe(source, pos.above());
            if (platform != null) {
                move(p, source, platform, p.getYRot());
                p.sendSystemMessage(tr("platform"));
                return;
            }
        }
        // Both the spawn and the original platform may have been destroyed.
        // Look for dry land on neighbouring surface chunks before refusing the trip.
        for (int ring = 1; landing == null && ring <= 3; ring++) {
            for (int i = 0; landing == null && i < 9; i++) {
                if (i == 4) continue;
                var column = spawn.offset((i % 3 - 1) * 16 * ring, 0, (i / 3 - 1) * 16 * ring);
                if (world.getWorldBorder().isWithinBounds(column))
                    landing = safe(world, world.getHeightmapPos(Heightmap.Types.MOTION_BLOCKING_NO_LEAVES, column));
            }
        }
        if (landing == null) {
            p.displayClientMessage(tr("blocked"), true);
            return;
        }
        move(p, world, landing, world.getSharedSpawnAngle());
        p.sendSystemMessage(tr("fallback"));
    }

    @SubscribeEvent
    public static void stop(TickEvent.PlayerTickEvent event) {
        if (event.phase != TickEvent.Phase.END || !(event.player instanceof ServerPlayer p) ||
                p.level().dimension() != PGT)
            return;
        if ((STOP.closerToCenterThan(p.position(), 1.45) || OLD_STOP.closerToCenterThan(p.position(), 1.45)) &&
                eligible(p))
            back(p);
        else if (p.tickCount % 10 == 0 && (SUNSET.closerToCenterThan(p.position(), 12) ||
                new BlockPos(-24, 65, 0).closerToCenterThan(p.position(), 4)))
            Milestones.grant(p, "sunset");
    }

    @SubscribeEvent
    public static void command(RegisterCommandsEvent event) {
        event.getDispatcher().register(Commands.literal("pgt").then(Commands.literal("home").executes(ctx -> {
            var p = ctx.getSource().getPlayerOrException();
            if (p.level().dimension() != PGT || !p.isAlive() || p.isChangingDimension()) return 0;
            back(p);
            return 1;
        })));
    }
}
