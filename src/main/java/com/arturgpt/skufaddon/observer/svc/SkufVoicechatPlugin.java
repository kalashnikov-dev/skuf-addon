package com.arturgpt.skufaddon.observer.svc;

import com.arturgpt.skufaddon.SkufAddon;

import de.maxhenkel.voicechat.api.ForgeVoicechatPlugin;
import de.maxhenkel.voicechat.api.VoicechatApi;
import de.maxhenkel.voicechat.api.VoicechatPlugin;
import de.maxhenkel.voicechat.api.VoicechatServerApi;
import de.maxhenkel.voicechat.api.VolumeCategory;
import de.maxhenkel.voicechat.api.events.EventRegistration;
import de.maxhenkel.voicechat.api.events.MicrophonePacketEvent;
import de.maxhenkel.voicechat.api.events.VoicechatServerStartedEvent;
import de.maxhenkel.voicechat.api.events.VoicechatServerStoppedEvent;

import javax.annotation.Nullable;

/**
 * Soft-optional Simple Voice Chat plugin entry point (loaded only when SVC is installed).
 */
@ForgeVoicechatPlugin
public final class SkufVoicechatPlugin implements VoicechatPlugin {

    /** Must match SVC regex ^[a-z_]{1,16}$ so the "Бог А" volume slider registers properly. */
    public static final String CATEGORY_ID = "skuf_boga";
    public static final String PHONE_CATEGORY_ID = "skuf_phone";

    @Nullable
    private static volatile VoicechatServerApi serverApi;

    @Nullable
    public static VoicechatServerApi getServerApi() {
        return serverApi;
    }

    @Override
    public String getPluginId() {
        return SkufAddon.MOD_ID;
    }

    @Override
    public void initialize(VoicechatApi api) {
        SkufAddon.LOGGER.info("[SVC] Bog A voicechat plugin initialized");
    }

    @Override
    public void registerEvents(EventRegistration registration) {
        registration.registerEvent(VoicechatServerStartedEvent.class, event -> {
            VoicechatServerApi api = event.getVoicechat();
            serverApi = api;
            try {
                VolumeCategory category = api.volumeCategoryBuilder()
                        .setId(CATEGORY_ID)
                        .setName("Бог А")
                        .setDescription("Голос ИИ-наблюдателя Бога А")
                        .build();
                api.registerVolumeCategory(category);
                VolumeCategory phoneCategory = api.volumeCategoryBuilder()
                        .setId(PHONE_CATEGORY_ID)
                        .setName("Айфон 13")
                        .setDescription("Звонки между игроками по Айфону 13")
                        .build();
                api.registerVolumeCategory(phoneCategory);
                SkufAddon.LOGGER.info("[SVC] Registered volume categories '{}' and '{}'", CATEGORY_ID,
                        PHONE_CATEGORY_ID);
            } catch (Throwable t) {
                SkufAddon.LOGGER.error("[SVC] Failed to register volume categories: {}", t.toString());
            }
            SvcVoiceBridgeImpl.startSweepLoop();
        });
        registration.registerEvent(VoicechatServerStoppedEvent.class, event -> {
            serverApi = null;
            SvcVoiceBridgeImpl.shutdown();
        });
        // Read-only mic capture: never cancels event so normal player-to-player chat stays intact
        registration.registerEvent(MicrophonePacketEvent.class, SvcVoiceBridgeImpl::onMicrophonePacket);
    }
}
