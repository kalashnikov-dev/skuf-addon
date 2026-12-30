package com.arturgpt.skufaddon.client.render;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.common.config.SkufBalanceConfig;
import com.arturgpt.skufaddon.common.data.SkufItems;
import com.arturgpt.skufaddon.common.machine.multiblock.endgame.*;

import com.gregtechceu.gtceu.api.machine.multiblock.WorkableElectricMultiblockMachine;
import com.gregtechceu.gtceu.client.renderer.machine.*;

import net.minecraft.client.Minecraft;
import net.minecraft.client.renderer.*;
import net.minecraft.core.BlockPos;
import net.minecraft.world.phys.*;

import com.mojang.blaze3d.vertex.*;
import com.mojang.math.Axis;
import com.mojang.serialization.Codec;
import org.joml.Quaternionf;

import static com.arturgpt.skufaddon.client.render.EffectGeometry.*;
import static java.lang.Math.*;

public final class EndgameRender extends DynamicRender<WorkableElectricMultiblockMachine, EndgameRender> {

    private static final DynamicRenderType<WorkableElectricMultiblockMachine, EndgameRender> TYPE = new DynamicRenderType<>(
            Codec.unit(EndgameRender::new));

    static void register() {
        DynamicRenderManager.register(SkufAddon.id("endgame"), TYPE);
    }

    @Override
    public DynamicRenderType<WorkableElectricMultiblockMachine, EndgameRender> getType() {
        return TYPE;
    }

    @Override
    public boolean shouldRenderOffScreen(WorkableElectricMultiblockMachine m) {
        return true;
    }

    @Override
    public int getViewDistance() {
        return 96;
    }

    private static boolean diagnose() {
        var p = Minecraft.getInstance().player;
        return p != null && p.isHolding(SkufItems.VP_SYNCHRONIZER.get());
    }

    @Override
    public AABB getRenderBoundingBox(WorkableElectricMultiblockMachine m) {
        if (m instanceof SilenceTransmitter tower && tower.boundary())
            return new AABB(m.getPos()).inflate(tower.radius(), m.getLevel().getHeight(), tower.radius());
        return new AABB(m.getPos()).inflate(m instanceof LinkedStation s && diagnose() ? max(18, s.radius()) : 18);
    }

    @Override
    public boolean shouldRender(WorkableElectricMultiblockMachine m, Vec3 eye) {
        return m.isFormed() &&
                (m instanceof SilenceTransmitter tower && tower.boundary() || super.shouldRender(m, eye));
    }

    private static final int SKY = 0x44fff8, ICE = 0x93dfff, RED = 0xff1745, LIME = 0x91ff31, GOLD = 0xffbc50;
    private static final double TAU = 2 * PI;
    private static final RenderType SUN = EffectLayers.surface("effect/pgt");

    @Override
    public void render(WorkableElectricMultiblockMachine m, float partial, PoseStack stack, MultiBufferSource buffers,
                       int light, int overlay) {
        if (!m.isFormed() || !EffectPass.visible()) return;

        var client = Minecraft.getInstance();
        var camera = client.gameRenderer.getMainCamera();
        double dist = camera.getPosition().distanceToSqr(Vec3.atCenterOf(m.getPos()));
        int detail = dist > 48 * 48 ? 0 : switch (client.options.particles().get()) {
            case MINIMAL -> 0;
            case DECREASED -> 1;
            default -> 2;
        };
        double time = m.getLevel().getGameTime() + partial;
        var fx = new Effects(stack, buffers.getBuffer(EffectLayers.LIGHT), camera.rotation(), time, detail);
        stack.pushPose();
        stack.translate(.5, .5, .5);
        var back = m.getFrontFacing().getOpposite();
        if (m instanceof LinkedStation s && diagnose()) fx.network(s);
        if (m instanceof SilenceTransmitter tower) {
            if (tower.boundary()) fx.cylinder(tower, camera.getPosition().y - m.getPos().getY() - .5);
            stack.translate(4 * back.getStepX(), 2, 4 * back.getStepZ());
            if (tower.fieldActive()) fx.tower(tower.collisionTick());
        } else if (m instanceof CorrectThingsFactory factory) {
            stack.translate(6 * back.getStepX(), 6, 6 * back.getStepZ());
            fx.factory(factory);
        } else if (m instanceof VillageGate gate) {
            stack.translate(4 * back.getStepX(), 5, 4 * back.getStepZ());
            stack.mulPose(Axis.YP.rotationDegrees(-gate.getFrontFacing().toYRot()));
            var facing = Axis.YP.rotationDegrees(gate.getFrontFacing().toYRot());
            new Effects(stack, fx.out(), facing.mul(camera.rotation()), time, detail).gate(gate, buffers);
        }
        stack.popPose();
    }

    private record Effects(PoseStack s, VertexConsumer out, Quaternionf camera, double t, int detail) {

        void spark(double x, double y, double z, double size, int color, double a) {
            sprite(s, out, camera, x, y, z, size, color, (int) min(255, max(0, a)));
        }

        void line(Vec3 from, Vec3 to, double w, int color, int alpha) {
            var delta = to.subtract(from);
            s.pushPose();
            s.translate(from.x, from.y, from.z);
            s.mulPose(Axis.YP.rotation((float) -atan2(delta.z, delta.x)));
            s.mulPose(Axis.ZP.rotation((float) atan2(delta.y, delta.horizontalDistance())));
            beam(s.last(), out, 0, 0, delta.length(), 0, w, color, alpha);
            s.popPose();
        }

        void ring(double r, double w, int color, int a, double fraction) {
            int n = detail == 0 ? 32 : 64;
            for (int i = 0; i < n * fraction; i++) {
                double x = i * TAU / n, y = x + TAU / n;
                beam(s.last(), out, cos(x) * r, sin(x) * r, cos(y) * r, sin(y) * r, w, color, a);
            }
        }

        void cylinder(SilenceTransmitter tower, double eyeY) {
            int r = tower.radius(), color = tower.fieldActive() ? SKY : GOLD;
            // Only render the band near the viewer. There is no upper or lower coverage limit.
            double base = floor(eyeY / 8) * 8;
            for (int i = -3; i <= 3; i++) {
                s.pushPose();
                s.translate(0, base + i * 8, 0);
                ring(r, .085, color, 170 - 36 * abs(i), 1);
                s.popPose();
            }
            for (int i = 0; i < 32; i++) {
                double angle = TAU * i / 32;
                var start = new Vec3(r * cos(angle), base - 24, r * sin(angle));
                line(start, start.add(0, 48, 0), .055, color, 105);
            }
        }

        void network(LinkedStation station) {
            int r = station.radius();
            for (int i = 0; i < 3; i++) {
                s.pushPose();
                if (i == 1) s.mulPose(Axis.XP.rotationDegrees(90));
                if (i == 2) s.mulPose(Axis.ZP.rotationDegrees(90));
                ring(r, .094, SKY, 160, 1);
                s.popPose();
            }
            for (long packed : station.links()) {
                var end = Vec3.atLowerCornerOf(BlockPos.of(packed).subtract(station.getPos()));
                line(Vec3.ZERO, end, .04, ICE, 170);
                var dot = end.scale(t % 32 / 32);
                spark(dot.x, dot.y, dot.z, .45, SKY, 255);
            }
        }

        void tower(long pulse) {
            double flash = pulse < 0 ? 0 : max(0, 1 - (t - pulse) / 14);
            for (int i = 0; i < 3; i++) {
                s.pushPose();
                s.translate(0, i * 4 + .55, 0);
                double phase = (t + 96 - i * 16) % 96;
                ring(4.16, .055, SKY, (int) (85 + 150 * flash), min(1, phase / 16));
                if (phase < 63) ring(4.5 + phase * .14, .065, ICE, (int) (95 * (1 - phase / 63)), 1);
                for (int k = 0; k < 4; k++) {
                    double a = k * PI / 2;
                    spark(4.55 * cos(a), -.55, 4.55 * sin(a), 1.35 + flash, SKY, 155 + 80 * sin(t * .17) + 175 * flash);
                }
                s.popPose();
            }
            double y = 10.6 + .16 * sin(.075 * t);
            spark(0, y, 0, 2.1, SKY, 200);
            spark(0, y, 0, .93, 0xffffff, 255);
            s.pushPose();
            s.translate(0, y, 0);
            for (int j = 0; j < 4; j++) {
                s.mulPose(Axis.YP.rotation((float) (t * .033)));
                s.mulPose(Axis.XP.rotationDegrees(57));
                ring(.71 + j * .16, .04, j % 2 == 0 ? SKY : ICE, 220, .84);
            }
            s.popPose();
            for (int k = 0; k < detail * 14; k++) {
                double h = (k * 3.13 + t * .061) % 10;
                spark(1.65 * sin(h + k), h, 1.65 * cos(h + k), .22, SKY, 195);
            }
        }

        void factory(CorrectThingsFactory f) {
            int load = f.load();
            double b = f.powered() ? 1 : .18;
            double beat = pow(.5 + .5 * cos(t * (.12 + load * .06)), 7);
            double burst = f.collisionTick() < 0 ? 1 : max(0, min(1, (t - f.collisionTick()) / 16));
            spark(0, 0, 0, 4.4 + beat, RED, 190 * b);
            // Faceted double cone with a bright equatorial seam.
            double width = 1.47 + .24 * beat;
            for (int i = 0; i < 10; i++) {
                double a = t * .034 + i * TAU / 10, next = a + TAU / 10;
                for (int sign : new int[] { 1, -1 }) {
                    int color = (i + sign) % 3 == 0 ? 0xff5882 : 0xc30932;
                    var tip = new Vec3(0, sign * width * 1.35, 0);
                    var rim = new Vec3(width * cos(a), 0, width * sin(a));
                    var edge = new Vec3(width * cos(next), 0, width * sin(next));
                    facet(s.last(), out, tip, sign > 0 ? edge : rim, sign > 0 ? rim : edge, color, (int) (b * 105));
                    line(tip, rim, .033, RED, (int) (210 * b));
                }
            }
            for (int j = 0; j < 5; j++) {
                s.pushPose();
                s.mulPose(Axis.YP.rotation((float) (j * 1.1 + t * .012 * (j + 1))));
                s.mulPose(Axis.XP.rotation((float) (j * .87 + t * .016)));
                double r = 1.75 + j * .58 + beat * .16;
                ring(r, .068, j == 3 ? LIME : RED, (int) (210 * b), .95);
                ring(r + .11, .022, j == 3 ? LIME : 0xff9aab, (int) (180 * b), 1);
                for (int i = 0; i < 6; i++) {
                    double a = i * PI / 3;
                    beam(s.last(), out, r * cos(a), r * sin(a), (r + .25) * cos(a), (r + .25) * sin(a), .105, 0xffdddd,
                            (int) (220 * b));
                }
                s.popPose();
            }
            for (int k = 0; k < 8; k++) {
                var corner = new Vec3((k & 1) == 0 ? 7 : -7, (k & 2) == 0 ? 7 : -7, (k & 4) == 0 ? 7 : -7);
                var hot = corner.scale(.104 + beat * .035);
                spark(hot.x, hot.y, hot.z, 1.15, 0xff637c, 230 * b);
                if (load > 0) {
                    for (int i = 0; i < 3; i++) if ((k & (1 << i)) == 0) {
                        var dir = corner.multiply(i == 0 ? -2 : 0, i == 1 ? -2 : 0, i == 2 ? -2 : 0);
                        var start = corner.add(dir.scale((t * .025 + k * .25) % 1));
                        line(start, start.add(dir.scale(.065)), .14, RED, 210);
                        spark(start.x, start.y, start.z, 1.45, RED, 250);
                    }
                    for (int i = 0; i < detail * (2 + load); i++) {
                        var p = corner.scale(1 - ((t * .018 + i * .243 + k * .127) % .87));
                        spark(p.x + .62, p.y, p.z - .62, .42, i % 3 == 0 ? LIME : RED, 245);
                    }
                }
                if (burst < 1) {
                    var p = corner.scale(burst);
                    spark(p.x, p.y, p.z, 2.8, 0xffe6de, 255 * (1 - burst));
                }
            }
        }

        void gate(VillageGate gate, MultiBufferSource buffers) {
            double p = gate.locked() ? 1 : min(1, (double) gate.elapsed() / SkufBalanceConfig.GATE_TICKS.get());
            // The station clock winds once over the actual calm minute, then stops at six.
            for (int face : new int[] { -1, 1 }) {
                s.pushPose();
                s.translate(0, 7.85, 2.56 * face);
                if (face < 0) s.mulPose(Axis.YP.rotationDegrees(180));
                // EffectGeometry.beam uses the local XZ plane.
                s.mulPose(Axis.XP.rotationDegrees(-90));
                ring(2.18, .16, 0x9a441e, 165, 1);
                ring(2.11, .047, GOLD, 235, 1);
                ring(1.95, .075, 0xfff0a0, 230, p);
                for (int i = 0; i < 60; i++) {
                    if (detail == 0 && i % 5 != 0) continue;
                    double a = i * TAU / 60, x = sin(a), y = cos(a), r = i % 5 == 0 ? 1.52 : 1.75;
                    beam(s.last(), out, x * r, y * r, x * 1.86, y * 1.86, i % 5 == 0 ? .096 : .03, 0xffdb82, 225);
                }
                double angle = p * TAU;
                beam(s.last(), out, 0, 0, 1.42 * sin(angle), 1.42 * cos(angle), .09, 0xfff7ce, 255);
                beam(s.last(), out, 0, 0, 1.07 * sin((5 + p) * PI / 6), 1.07 * cos((5 + p) * PI / 6), .14, GOLD, 255);
                ring(.14, .1, 0xffffee, 255, 1);
                s.popPose();
            }
            if (p <= 0) return;
            for (int side : new int[] { -1, 1 }) {
                double x = side * 6, top = 10.6 + 2.7 * p + .2 * sin(t * .08);
                line(new Vec3(x, 10.48, 0), new Vec3(x, top, 0), .19, GOLD, 156);
                spark(x, top, 0, 1.8, 0xffdf85, 220);
                for (int i = 0; i < detail * 12; i++) {
                    double a = i * 2.4 + t * .05, h = (t * .04 + i * .87) % 10;
                    spark(x + .37 * sin(a), h - 4, 3.55 + .25 * cos(a), .22, GOLD, 180);
                }
                for (int face : new int[] { -1, 1 }) {
                    s.pushPose();
                    s.translate(0, 0, .54 * face);
                    s.mulPose(Axis.XP.rotationDegrees(-90));
                    beam(s.last(), out, 4.46 * side, -4.5, 4.46 * side, -4.5 + 9 * p, .12, 0xffdf89, 225);
                    beam(s.last(), out, -4.5, 4.46 * side, 4.5, 4.46 * side, .10, GOLD, (int) (220 * p));
                    s.popPose();
                }
            }
            for (int i = 0; i < 40 * min(1, 3 * p); i++) {
                double a = (i / 10) * PI / 2, x = i % 10 - 5;
                double u = x * cos(a) - 5 * sin(a), v = x * sin(a) + 5 * cos(a);
                double glow = gate.locked() ? 65 : 125 + 100 * sin(i * .38 - t * .17);
                for (double z : new double[] { -.51, .51 }) spark(u, v, z, .92, GOLD, glow);
            }
            for (int i = 0; i < detail * 22; i++) {
                double x = 4.35 * sin(.014 * t + i * 17), y = (i * 2.39 + t * .022) % 8.8 - 4.4;
                double r = p < .33 || p > .66 ? 1 : 1 - (t * .023 + i * .15) % 1;
                spark(x * r, y * r, .4 * cos(i + t * .03), .12 + i % 4 * .042, 0xffebad, 205);
            }
            if (p > .33) {
                double fade = min(1, (p - .33) * 3);
                var sunset = buffers.getBuffer(SUN);
                quad(s.last(), sunset, 0, 4.5, 4.5 * fade, 0xffffff, (int) (234 * fade));
            }
        }
    }
}
