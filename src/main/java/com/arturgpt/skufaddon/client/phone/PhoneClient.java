package com.arturgpt.skufaddon.client.phone;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.client.reports.ReportClient;
import com.arturgpt.skufaddon.common.data.SkufItems;
import com.arturgpt.skufaddon.common.data.SkufSounds;
import com.arturgpt.skufaddon.phone.PhoneCallManager;
import com.arturgpt.skufaddon.phone.PhoneNetwork;
import com.arturgpt.skufaddon.reports.ReportNetwork;

import net.minecraft.client.KeyMapping;
import net.minecraft.client.Minecraft;
import net.minecraft.client.renderer.item.ItemProperties;
import net.minecraftforge.api.distmarker.Dist;
import net.minecraftforge.client.event.ClientPlayerNetworkEvent;
import net.minecraftforge.client.event.RegisterKeyMappingsEvent;
import net.minecraftforge.client.event.RenderGuiEvent;
import net.minecraftforge.client.settings.KeyConflictContext;
import net.minecraftforge.event.TickEvent;
import net.minecraftforge.eventbus.api.SubscribeEvent;
import net.minecraftforge.fml.common.Mod;

import com.mojang.blaze3d.platform.InputConstants;
import org.lwjgl.glfw.GLFW;

import java.util.UUID;

import javax.annotation.Nullable;

/**
 * Client hooks for «Айфон 13»: ItemProperties state predicate, right-click gesture routing,
 * voice-report preview timer, cancel hotkey, and HUD overlay registration.
 */
@Mod.EventBusSubscriber(modid = SkufAddon.MOD_ID, value = Dist.CLIENT)
public final class PhoneClient {

    private static final long REPORT_PREVIEW_MS = 3_000L;

    public static final KeyMapping CANCEL_REPORT_KEY = new KeyMapping(
            "key.skufaddon.phone_cancel_report",
            KeyConflictContext.IN_GAME,
            InputConstants.Type.KEYSYM,
            GLFW.GLFW_KEY_X,
            "itemGroup.skufaddon");

    @Mod.EventBusSubscriber(modid = SkufAddon.MOD_ID, value = Dist.CLIENT, bus = Mod.EventBusSubscriber.Bus.MOD)
    public static final class Keys {

        @SubscribeEvent
        public static void register(RegisterKeyMappingsEvent event) {
            event.register(CANCEL_REPORT_KEY);
        }
    }

    private PhoneClient() {}

    public static void registerHooks() {
        ItemProperties.register(
                SkufItems.IPHONE_13.get(),
                SkufAddon.id("phone_state"),
                (stack, level, entity, seed) -> {
                    if (entity == null) {
                        return 0.0f;
                    }
                    byte state = PhoneClientState.getVisualState(entity.getUUID());
                    return switch (state) {
                        case PhoneCallManager.STATE_RINGING -> 0.25f;
                        case PhoneCallManager.STATE_IN_CALL -> 0.50f;
                        case PhoneCallManager.STATE_RECORDING -> 0.75f;
                        default -> 0.0f;
                    };
                });
    }

    public static void onPhoneRightClick() {
        Minecraft mc = Minecraft.getInstance();
        if (mc.player == null) {
            return;
        }
        // Pressing RMB while a voice-report preview is counting down cancels nothing; open/answer/hangup:
        byte state = PhoneClientState.selfState();
        if (PhoneClientState.isIncoming() && state == PhoneCallManager.STATE_RINGING) {
            PhoneNetwork.sendCallAction(PhoneNetwork.ACTION_ANSWER, null);
            return;
        }
        if (state == PhoneCallManager.STATE_IN_CALL || state == PhoneCallManager.STATE_RINGING) {
            PhoneNetwork.sendCallAction(PhoneNetwork.ACTION_HANGUP, null);
            return;
        }
        PhoneNetwork.requestContacts();
        mc.setScreen(new PhoneScreen());
    }

    public static void onShiftRecordStart() {
        // Pressing Shift+RMB cancels an active preview instead of immediately recording another one
        if (PhoneClientState.pendingReport() != null) {
            PhoneClientState.setPendingReport(null);
            return;
        }
        PhoneNetwork.sendReportRecordToggle(true);
    }

    public static void onShiftRecordStop() {
        PhoneNetwork.sendReportRecordToggle(false);
    }

    public static void onReportPreview(
                                       @Nullable UUID targetId,
                                       String targetName,
                                       int reasonMask,
                                       String customReason,
                                       boolean needsPicker) {
        Minecraft mc = Minecraft.getInstance();
        if (mc.player == null) {
            return;
        }
        if (needsPicker || targetId == null) {
            ReportClient.openPrefilled(targetId, reasonMask, customReason);
            return;
        }
        PhoneClientState.setPendingReport(new PhoneClientState.PendingReport(
                targetId,
                targetName,
                reasonMask,
                customReason,
                System.currentTimeMillis() + REPORT_PREVIEW_MS));
    }

    @SubscribeEvent
    public static void onClientTick(TickEvent.ClientTickEvent event) {
        if (event.phase != TickEvent.Phase.END) {
            return;
        }
        Minecraft mc = Minecraft.getInstance();
        PhoneClientState.PendingReport pending = PhoneClientState.pendingReport();
        while (CANCEL_REPORT_KEY.consumeClick()) {
            if (pending != null) {
                PhoneClientState.setPendingReport(null);
                pending = null;
            }
        }
        if (pending != null && System.currentTimeMillis() >= pending.expiresAtMs()) {
            PhoneClientState.setPendingReport(null);
            if (pending.targetId() != null) {
                ReportNetwork.send(pending.targetId(), pending.reasonMask(), pending.customReason());
                if (mc.player != null) {
                    mc.player.playSound(SkufSounds.PHONE_REPORT_SENT.get(), 0.8f, 1.0f);
                }
            }
        }
    }

    @SubscribeEvent
    public static void onRenderGui(RenderGuiEvent.Post event) {
        PhoneHudOverlay.render(event.getGuiGraphics(), event.getWindow().getGuiScaledWidth());
    }

    @SubscribeEvent
    public static void onLogout(ClientPlayerNetworkEvent.LoggingOut event) {
        PhoneClientState.clearAll();
    }
}
