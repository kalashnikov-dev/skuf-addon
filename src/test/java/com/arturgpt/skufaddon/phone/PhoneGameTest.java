package com.arturgpt.skufaddon.phone;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.client.phone.PhoneUiConfig;
import com.arturgpt.skufaddon.common.data.SkufItems;

import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.crafting.Recipe;
import net.minecraft.world.level.GameType;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;

import com.mojang.authlib.GameProfile;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Optional;
import java.util.UUID;

@GameTestHolder(SkufAddon.MOD_ID)
@PrefixGameTestTemplate(false)
public class PhoneGameTest {

    private static double rms(short[] samples) {
        double sum = 0.0;
        for (int i = samples.length / 4; i < samples.length; i++) {
            double v = samples[i];
            sum += v * v;
        }
        int n = samples.length - samples.length / 4;
        return Math.sqrt(sum / Math.max(1, n));
    }

    private static short[] sine(double freqHz, int count, double amp) {
        short[] out = new short[count];
        for (int i = 0; i < count; i++) {
            out[i] = (short) Math.round(Math.sin(2.0 * Math.PI * freqHz * i / 48_000.0) * amp);
        }
        return out;
    }

    @GameTest(template = "empty_5x5", batch = "phone_craft")
    public static void iphone13_recipe_registered(GameTestHelper helper) {
        var recipeManager = helper.getLevel().getServer().getRecipeManager();
        Optional<? extends Recipe<?>> recipe = recipeManager.byKey(
                net.minecraft.resources.ResourceLocation.fromNamespaceAndPath("gtceu", "shaped/craft_iphone_13"));
        helper.assertTrue(recipe.isPresent(), "Expected recipe gtceu:shaped/craft_iphone_13");
        ItemStack result = recipe.get().getResultItem(helper.getLevel().registryAccess());
        helper.assertTrue(result.is(SkufItems.IPHONE_13.get()), "Expected recipe output skufaddon:iphone_13");
        helper.succeed();
    }

    @GameTest(template = "empty_5x5", batch = "phone_audio_filter")
    public static void phone_bandpass_filter_shapes_spectrum(GameTestHelper helper) {
        PhoneAudioFilter fLow = new PhoneAudioFilter();
        PhoneAudioFilter fMid = new PhoneAudioFilter();
        PhoneAudioFilter fHigh = new PhoneAudioFilter();

        double lowRms = rms(fLow.process(sine(50.0, 9600, 12000.0)));
        double midRms = rms(fMid.process(sine(1000.0, 9600, 12000.0)));
        double highRms = rms(fHigh.process(sine(12000.0, 9600, 12000.0)));

        helper.assertTrue(Double.isFinite(midRms) && midRms > 4000.0,
                "1 kHz voice should pass cleanly, got " + midRms);
        helper.assertTrue(lowRms < midRms * 0.25,
                "50 Hz hum should be attenuated, got low=" + lowRms + " mid=" + midRms);
        helper.assertTrue(highRms < midRms * 0.25,
                "12 kHz hiss should be attenuated, got high=" + highRms + " mid=" + midRms);
        helper.succeed();
    }

    @GameTest(template = "empty_5x5", batch = "phone_p2p_state")
    public static void phone_p2p_call_lifecycle(GameTestHelper helper) {
        PhoneCallManager.resetForTest();
        MinecraftServer server = helper.getLevel().getServer();
        ServerPlayer alice = new ServerPlayer(server, helper.getLevel(),
                new GameProfile(UUID.randomUUID(), "AlicePhoneTest"));
        ServerPlayer bob = new ServerPlayer(server, helper.getLevel(),
                new GameProfile(UUID.randomUUID(), "BobPhoneTest"));
        alice.setGameMode(GameType.SURVIVAL);
        bob.setGameMode(GameType.SURVIVAL);
        alice.getInventory().add(SkufItems.IPHONE_13.asStack());
        bob.getInventory().add(SkufItems.IPHONE_13.asStack());

        try {
            long t0 = 1_000_000L;
            boolean started = PhoneCallManager.startP2pCall(server, alice, bob, t0);
            helper.assertTrue(started, "Expected P2P call to start");
            helper.assertTrue(PhoneCallManager.getVisualState(alice.getUUID()) == PhoneCallManager.STATE_RINGING,
                    "Caller should be RINGING");
            helper.assertTrue(PhoneCallManager.getVisualState(bob.getUUID()) == PhoneCallManager.STATE_RINGING,
                    "Callee should be RINGING");

            boolean answered = PhoneCallManager.answerCall(server, bob, t0 + 1500L);
            helper.assertTrue(answered, "Expected callee to answer");
            helper.assertTrue(PhoneCallManager.getVisualState(alice.getUUID()) == PhoneCallManager.STATE_IN_CALL,
                    "Caller should be IN_CALL");
            helper.assertTrue(PhoneCallManager.getVisualState(bob.getUUID()) == PhoneCallManager.STATE_IN_CALL,
                    "Callee should be IN_CALL");

            boolean hungUp = PhoneCallManager.hangupInternal(server, alice.getUUID(), "test_done", false);
            helper.assertTrue(hungUp, "Expected hangup to succeed");
            helper.assertTrue(PhoneCallManager.getVisualState(alice.getUUID()) == PhoneCallManager.STATE_IDLE,
                    "Caller should return to IDLE");
            helper.assertTrue(PhoneCallManager.getVisualState(bob.getUUID()) == PhoneCallManager.STATE_IDLE,
                    "Callee should return to IDLE");
            helper.succeed();
        } finally {
            PhoneCallManager.resetForTest();
        }
    }

    @GameTest(template = "empty_5x5", batch = "phone_pocket_drop")
    public static void phone_missing_inventory_prevents_call(GameTestHelper helper) {
        PhoneCallManager.resetForTest();
        MinecraftServer server = helper.getLevel().getServer();
        ServerPlayer alice = new ServerPlayer(server, helper.getLevel(),
                new GameProfile(UUID.randomUUID(), "AliceNoPhone"));
        ServerPlayer bob = new ServerPlayer(server, helper.getLevel(),
                new GameProfile(UUID.randomUUID(), "BobNoPhone"));
        alice.getInventory().add(SkufItems.IPHONE_13.asStack());
        // Bob has NO phone
        try {
            boolean started = PhoneCallManager.startP2pCall(server, alice, bob, 2_000_000L);
            helper.assertTrue(!started, "Call should fail when target has no iPhone 13");
            helper.assertTrue(PhoneCallManager.getVisualState(alice.getUUID()) == PhoneCallManager.STATE_IDLE,
                    "Caller should remain IDLE");
            helper.succeed();
        } finally {
            PhoneCallManager.resetForTest();
        }
    }

    @GameTest(template = "empty_5x5", batch = "phone_ui_config")
    public static void phone_ui_config_clamp_and_save(GameTestHelper helper) {
        PhoneUiConfig cfg = new PhoneUiConfig();
        cfg.clamp(427, 240, 152, 216);
        helper.assertTrue(cfg.windowX == 257, "Expected default right-dock X=257, got " + cfg.windowX);
        helper.assertTrue(cfg.windowY == 20, "Expected default Y=20, got " + cfg.windowY);

        cfg.windowX = -500;
        cfg.windowY = 9999;
        // Note: negative triggers reset-to-default; check positive out-of-bounds too
        cfg.clamp(427, 240, 152, 216);
        helper.assertTrue(cfg.windowY == 20, "Expected clamped bottom Y=20, got " + cfg.windowY);

        cfg.windowX = 9999;
        cfg.windowY = 9999;
        cfg.clamp(427, 240, 152, 216);
        helper.assertTrue(cfg.windowX == 427 - 152 - 4, "Expected clamped max X=271, got " + cfg.windowX);
        helper.assertTrue(cfg.windowY == 240 - 216 - 4, "Expected clamped max Y=20, got " + cfg.windowY);

        cfg.windowX = 42;
        cfg.windowY = 12;
        Path tmp = null;
        try {
            tmp = Files.createTempFile("skufaddon-phone-ui-", ".json");
            cfg.saveTo(tmp);
            PhoneUiConfig loaded = PhoneUiConfig.loadFrom(tmp);
            helper.assertTrue(loaded.windowX == 42, "Expected persisted X=42, got " + loaded.windowX);
            helper.assertTrue(loaded.windowY == 12, "Expected persisted Y=12, got " + loaded.windowY);
        } catch (Exception e) {
            helper.fail("Unexpected IO error: " + e.getMessage());
            return;
        } finally {
            if (tmp != null) {
                try {
                    Files.deleteIfExists(tmp);
                } catch (Exception ignored) {}
            }
        }
        helper.succeed();
    }
}
