package com.arturgpt.skufaddon.reports;

public enum ReportReason {

    SWEAT("sweat", 1),
    REPLAY("replay", 2),
    VIBE("vibe", 4),
    RADIATION("radiation", 8),
    DENIAL("denial", 16);

    public final String key;
    public final int bit;

    ReportReason(String id, int bit) {
        this.key = "skufaddon.reports.reason." + id;
        this.bit = bit;
    }

    public static boolean valid(int mask) {
        int known = 0;
        for (ReportReason reason : values()) {
            known |= reason.bit;
        }
        return mask != 0 && (mask & ~known) == 0;
    }
}
