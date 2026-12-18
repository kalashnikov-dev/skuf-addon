package com.arturgpt.skufaddon.client.observer;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.observer.DmChatNetwork;

import net.minecraftforge.fml.loading.FMLPaths;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;

/**
 * Клиентские настройки окна лички F7 и мини-оверлея HUD (config/skufaddon-dm-ui.json).
 */
public final class DmUiConfig {

    public static final int MIN_WIN_W = 300;
    public static final int MIN_WIN_H = 210;
    public static final int DEFAULT_WIN_W = 440;
    public static final int DEFAULT_WIN_H = 300;

    public static final int MIN_OVERLAY_W = 150;
    public static final int MIN_OVERLAY_H = 64;
    public static final int DEFAULT_OVERLAY_X = 8;
    public static final int DEFAULT_OVERLAY_Y = 8;
    public static final int DEFAULT_OVERLAY_W = 230;
    public static final int DEFAULT_OVERLAY_H = 115;

    public static final String OVERLAY_AUTO = "auto";
    public static final String OVERLAY_ALWAYS = "always";
    public static final String OVERLAY_OFF = "off";

    private static final Gson GSON = new GsonBuilder().setPrettyPrinting().create();
    private static volatile DmUiConfig instance;

    public String themeId = DmTheme.NEON.id();
    public boolean dmTtsEnabled = false;
    public String proactiveMode = DmChatNetwork.PROACTIVE_ON;

    public int windowX = -1;
    public int windowY = -1;
    public int windowW = DEFAULT_WIN_W;
    public int windowH = DEFAULT_WIN_H;

    public String overlayMode = OVERLAY_AUTO;
    public int overlayX = DEFAULT_OVERLAY_X;
    public int overlayY = DEFAULT_OVERLAY_Y;
    public int overlayW = DEFAULT_OVERLAY_W;
    public int overlayH = DEFAULT_OVERLAY_H;
    public int overlayMaxMessages = 4;
    public float overlayOpacity = 0.78f;
    public int overlayFadeSeconds = 12;

    public static DmUiConfig get() {
        if (instance == null) {
            synchronized (DmUiConfig.class) {
                if (instance == null) {
                    instance = loadFrom(defaultPath());
                }
            }
        }
        return instance;
    }

    public static Path defaultPath() {
        return FMLPaths.CONFIGDIR.get().resolve("skufaddon-dm-ui.json");
    }

    public static DmUiConfig loadFrom(Path path) {
        try {
            if (Files.isRegularFile(path)) {
                String raw = Files.readString(path, StandardCharsets.UTF_8);
                DmUiConfig parsed = GSON.fromJson(raw, DmUiConfig.class);
                if (parsed != null) {
                    parsed.normalize();
                    return parsed;
                }
            }
        } catch (Exception e) {
            SkufAddon.LOGGER.warn("[Observer] Failed to read {}: {}", path, e.getMessage());
        }
        DmUiConfig fresh = new DmUiConfig();
        fresh.normalize();
        return fresh;
    }

    public void save() {
        saveTo(defaultPath());
    }

    public void saveTo(Path path) {
        try {
            normalize();
            Path parent = path.getParent();
            if (parent != null) {
                Files.createDirectories(parent);
            }
            Files.writeString(path, GSON.toJson(this), StandardCharsets.UTF_8);
        } catch (Exception e) {
            SkufAddon.LOGGER.warn("[Observer] Failed to save {}: {}", path, e.getMessage());
        }
    }

    public void normalize() {
        themeId = DmTheme.byId(themeId).id();
        proactiveMode = DmChatNetwork.normalizeProactiveMode(proactiveMode);
        if (!OVERLAY_AUTO.equals(overlayMode) && !OVERLAY_ALWAYS.equals(overlayMode) &&
                !OVERLAY_OFF.equals(overlayMode)) {
            overlayMode = OVERLAY_AUTO;
        }
        overlayMaxMessages = Math.max(2, Math.min(8, overlayMaxMessages));
        overlayOpacity = Math.max(0.25f, Math.min(1.0f, overlayOpacity));
        overlayFadeSeconds = Math.max(4, Math.min(30, overlayFadeSeconds));
    }

    public void clamp(int screenW, int screenH) {
        normalize();
        clampWindow(screenW, screenH);
        clampOverlay(screenW, screenH);
    }

    public void clampWindow(int screenW, int screenH) {
        int maxW = Math.max(MIN_WIN_W, screenW - 16);
        int maxH = Math.max(MIN_WIN_H, screenH - 16);
        windowW = Math.max(MIN_WIN_W, Math.min(maxW, windowW));
        windowH = Math.max(MIN_WIN_H, Math.min(maxH, windowH));
        if (windowX < 0 || windowY < 0) {
            windowX = (screenW - windowW) / 2;
            windowY = (screenH - windowH) / 2;
        }
        windowX = Math.max(4, Math.min(Math.max(4, screenW - windowW - 4), windowX));
        windowY = Math.max(4, Math.min(Math.max(4, screenH - windowH - 4), windowY));
    }

    public void clampOverlay(int screenW, int screenH) {
        int maxW = Math.max(MIN_OVERLAY_W, screenW - 16);
        int maxH = Math.max(MIN_OVERLAY_H, screenH - 16);
        overlayW = Math.max(MIN_OVERLAY_W, Math.min(maxW, overlayW));
        overlayH = Math.max(MIN_OVERLAY_H, Math.min(maxH, overlayH));
        overlayX = Math.max(4, Math.min(Math.max(4, screenW - overlayW - 4), overlayX));
        overlayY = Math.max(4, Math.min(Math.max(4, screenH - overlayH - 4), overlayY));
    }

    public static int computeOverlayStartY(int viewTop, int viewBottom, int totalHeight) {
        int viewH = Math.max(1, viewBottom - viewTop);
        return totalHeight > viewH ? (viewBottom - totalHeight) : viewTop;
    }

    public void resetWindow() {
        windowX = -1;
        windowY = -1;
        windowW = DEFAULT_WIN_W;
        windowH = DEFAULT_WIN_H;
    }

    public void resetOverlay() {
        overlayX = DEFAULT_OVERLAY_X;
        overlayY = DEFAULT_OVERLAY_Y;
        overlayW = DEFAULT_OVERLAY_W;
        overlayH = DEFAULT_OVERLAY_H;
    }

    public void resetAll() {
        resetWindow();
        resetOverlay();
    }

    public DmTheme theme() {
        return DmTheme.byId(themeId);
    }

    public String cycleOverlayMode() {
        overlayMode = switch (overlayMode) {
            case OVERLAY_AUTO -> OVERLAY_ALWAYS;
            case OVERLAY_ALWAYS -> OVERLAY_OFF;
            default -> OVERLAY_AUTO;
        };
        return overlayMode;
    }

    public String cycleProactiveMode() {
        proactiveMode = switch (DmChatNetwork.normalizeProactiveMode(proactiveMode)) {
            case DmChatNetwork.PROACTIVE_ON -> DmChatNetwork.PROACTIVE_QUIET;
            case DmChatNetwork.PROACTIVE_QUIET -> DmChatNetwork.PROACTIVE_OFF;
            default -> DmChatNetwork.PROACTIVE_ON;
        };
        return proactiveMode;
    }
}
