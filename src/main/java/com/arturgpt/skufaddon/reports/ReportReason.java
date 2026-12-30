package com.arturgpt.skufaddon.reports;

import org.jetbrains.annotations.Nullable;

import java.util.ArrayList;
import java.util.List;

public enum ReportReason {

    SWEAT("sweat", 1, "Потел за ММР"),
    REPLAY("replay", 2, "Пересматривал демку втихаря"),
    VIBE("vibe", 4, "Испортил вайб в сауне"),
    RADIATION("radiation", 8, "Списал фид на радиацию"),
    DENIAL("denial", 16, "Сказал «ваще похуй» и сжёг кабель"),
    NO_REG("no_reg", 32, "Нет реги"),
    BRAIN_ROT("brain_rot", 64, "Мозг гниёт"),
    FELL_ASLEEP("fell_asleep", 128, "Спать лёг вместо катки");

    public static final int MAX_CUSTOM_REASON_LEN = 120;

    public final String key;
    public final int bit;
    public final String ruLabel;

    ReportReason(String id, int bit, String ruLabel) {
        this.key = "skufaddon.reports.reason." + id;
        this.bit = bit;
        this.ruLabel = ruLabel;
    }

    public static boolean valid(int mask) {
        int known = 0;
        for (ReportReason reason : values()) {
            known |= reason.bit;
        }
        return mask != 0 && (mask & ~known) == 0;
    }

    public static String sanitizeCustomReason(@Nullable String raw) {
        if (raw == null || raw.isBlank()) {
            return "";
        }
        String clean = raw.replaceAll("[\\p{Cntrl}\\s]+", " ").trim();
        if (clean.length() > MAX_CUSTOM_REASON_LEN) {
            return clean.substring(0, MAX_CUSTOM_REASON_LEN).trim();
        }
        return clean;
    }

    public static boolean validSubmission(int mask, @Nullable String customReason) {
        boolean hasCustom = !sanitizeCustomReason(customReason).isEmpty();
        if (mask == 0) {
            return hasCustom;
        }
        return valid(mask);
    }

    public static List<String> formatReportReasons(int mask, @Nullable String customReason) {
        List<String> out = describeMaskRu(mask);
        String custom = sanitizeCustomReason(customReason);
        if (!custom.isEmpty()) {
            out.add(custom);
        }
        return out;
    }

    public static List<String> describeMaskRu(int mask) {
        List<String> out = new ArrayList<>();
        for (ReportReason reason : values()) {
            if ((mask & reason.bit) != 0) {
                out.add(reason.ruLabel);
            }
        }
        return out;
    }
}
