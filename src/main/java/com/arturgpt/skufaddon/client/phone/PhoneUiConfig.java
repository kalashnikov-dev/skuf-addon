package com.arturgpt.skufaddon.client.phone;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraftforge.fml.loading.FMLPaths;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;

/**
 * Client-side persisted position for {@code PhoneScreen} (config/skufaddon-phone-ui.json).
 * Contains zero client-only imports so it can be unit-tested on GameTestServer.
 */
public final class PhoneUiConfig {

    private static final Gson GSON = new GsonBuilder().setPrettyPrinting().create();
    private static volatile PhoneUiConfig instance;

    public int windowX = -1;
    public int windowY = -1;

    public static PhoneUiConfig get() {
        if (instance == null) {
            synchronized (PhoneUiConfig.class) {
                if (instance == null) {
                    instance = loadFrom(defaultPath());
                }
            }
        }
        return instance;
    }

    public static Path defaultPath() {
        return FMLPaths.CONFIGDIR.get().resolve("skufaddon-phone-ui.json");
    }

    public static PhoneUiConfig loadFrom(Path path) {
        try {
            if (Files.isRegularFile(path)) {
                String raw = Files.readString(path, StandardCharsets.UTF_8);
                PhoneUiConfig parsed = GSON.fromJson(raw, PhoneUiConfig.class);
                if (parsed != null) {
                    return parsed;
                }
            }
        } catch (Exception e) {
            SkufAddon.LOGGER.warn("[Phone] Failed to read {}: {}", path, e.getMessage());
        }
        return new PhoneUiConfig();
    }

    public void save() {
        saveTo(defaultPath());
    }

    public void saveTo(Path path) {
        try {
            Path parent = path.getParent();
            if (parent != null) {
                Files.createDirectories(parent);
            }
            Files.writeString(path, GSON.toJson(this), StandardCharsets.UTF_8);
        } catch (Exception e) {
            SkufAddon.LOGGER.warn("[Phone] Failed to save {}: {}", path, e.getMessage());
        }
    }

    public void clamp(int screenW, int screenH, int phoneW, int phoneH) {
        if (windowX < 0 || windowY < 0) {
            windowX = Math.max(12, screenW - phoneW - 18);
            windowY = Math.max(20, (screenH - phoneH) / 2);
        }
        windowX = Math.max(4, Math.min(Math.max(4, screenW - phoneW - 4), windowX));
        windowY = Math.max(4, Math.min(Math.max(4, screenH - phoneH - 4), windowY));
    }

    public void reset() {
        windowX = -1;
        windowY = -1;
    }
}
