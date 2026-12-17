package com.arturgpt.skufaddon.client.observer;

/**
 * Визуальные темы окна лички F7 и мини-оверлея в HUD.
 * Не импортирует клиентские классы Minecraft, чтобы проверяться на GameTestServer.
 */
public enum DmTheme {

    NEON(
            "neon",
            "skufaddon.dm.theme.neon",
            0xEE14131B,
            0xFF1F1B2C,
            0xFF1A1824,
            0xFF4F3B78,
            0xFFE9D8FD,
            0xFF211E2E,
            0xFF7B4EC9,
            0xFFC8A4FF,
            0xFF253247,
            0xFF3E5F8A,
            0xFF8FD3FF,
            0xFFF3F3F7,
            0xFF8C86A0,
            0xFFB896E6,
            0xAA9A6EE2,
            0xFF231D33),

    GT_TERMINAL(
            "gt_terminal",
            "skufaddon.dm.theme.gt_terminal",
            0xEE0D1411,
            0xFF13201B,
            0xFF101B17,
            0xFF2E7D52,
            0xFFA7F3D0,
            0xFF13221C,
            0xFF3FB950,
            0xFF7EE787,
            0xFF262116,
            0xFFD29922,
            0xFFF2CC60,
            0xFFE6EDF3,
            0xFF6E8B7A,
            0xFF56D364,
            0xAA3FB950,
            0xFF14241E),

    MESSENGER(
            "messenger",
            "skufaddon.dm.theme.messenger",
            0xEE1E1F22,
            0xFF2B2D31,
            0xFF232428,
            0xFF4E5058,
            0xFFF2F3F5,
            0xFF2B2D31,
            0xFF5865F2,
            0xFFB5BAC1,
            0xFF243B55,
            0xFF3B82F6,
            0xFF93C5FD,
            0xFFF2F3F5,
            0xFF949BA4,
            0xFF99AAB5,
            0xAA5865F2,
            0xFF27292E),

    VANILLA(
            "vanilla",
            "skufaddon.dm.theme.vanilla",
            0xDC101010,
            0xE8181818,
            0xE8141414,
            0xFFC8A24A,
            0xFFFFE599,
            0xCC1E1E1E,
            0xFFD8A94B,
            0xFFFFD56B,
            0xCC242933,
            0xFF8AA2C0,
            0xFFBFD7F5,
            0xFFFFFFFF,
            0xFFA0A0A0,
            0xFFFFD56B,
            0xAAC8A24A,
            0xE81A1A1A);

    private final String id;
    private final String langKey;
    private final int panelBg;
    private final int headerBg;
    private final int footerBg;
    private final int borderColor;
    private final int titleColor;
    private final int bogaBubbleBg;
    private final int bogaAccent;
    private final int bogaMeta;
    private final int userBubbleBg;
    private final int userAccent;
    private final int userMeta;
    private final int bodyText;
    private final int mutedText;
    private final int thinkingText;
    private final int scrollbarThumb;
    private final int popoverBg;

    DmTheme(
            String id,
            String langKey,
            int panelBg,
            int headerBg,
            int footerBg,
            int borderColor,
            int titleColor,
            int bogaBubbleBg,
            int bogaAccent,
            int bogaMeta,
            int userBubbleBg,
            int userAccent,
            int userMeta,
            int bodyText,
            int mutedText,
            int thinkingText,
            int scrollbarThumb,
            int popoverBg) {
        this.id = id;
        this.langKey = langKey;
        this.panelBg = panelBg;
        this.headerBg = headerBg;
        this.footerBg = footerBg;
        this.borderColor = borderColor;
        this.titleColor = titleColor;
        this.bogaBubbleBg = bogaBubbleBg;
        this.bogaAccent = bogaAccent;
        this.bogaMeta = bogaMeta;
        this.userBubbleBg = userBubbleBg;
        this.userAccent = userAccent;
        this.userMeta = userMeta;
        this.bodyText = bodyText;
        this.mutedText = mutedText;
        this.thinkingText = thinkingText;
        this.scrollbarThumb = scrollbarThumb;
        this.popoverBg = popoverBg;
    }

    public String id() {
        return id;
    }

    public String langKey() {
        return langKey;
    }

    public int panelBg() {
        return panelBg;
    }

    public int headerBg() {
        return headerBg;
    }

    public int footerBg() {
        return footerBg;
    }

    public int borderColor() {
        return borderColor;
    }

    public int titleColor() {
        return titleColor;
    }

    public int bogaBubbleBg() {
        return bogaBubbleBg;
    }

    public int bogaAccent() {
        return bogaAccent;
    }

    public int bogaMeta() {
        return bogaMeta;
    }

    public int userBubbleBg() {
        return userBubbleBg;
    }

    public int userAccent() {
        return userAccent;
    }

    public int userMeta() {
        return userMeta;
    }

    public int bodyText() {
        return bodyText;
    }

    public int mutedText() {
        return mutedText;
    }

    public int thinkingText() {
        return thinkingText;
    }

    public int scrollbarThumb() {
        return scrollbarThumb;
    }

    public int popoverBg() {
        return popoverBg;
    }

    public static DmTheme byId(String id) {
        if (id != null) {
            for (DmTheme t : values()) {
                if (t.id.equalsIgnoreCase(id)) {
                    return t;
                }
            }
        }
        return NEON;
    }

    public DmTheme next() {
        DmTheme[] all = values();
        return all[(ordinal() + 1) % all.length];
    }

    public static int scaleAlpha(int argb, float factor) {
        float clamped = Math.max(0.0f, Math.min(1.0f, factor));
        int baseA = (argb >>> 24) & 0xFF;
        int outA = Math.round(baseA * clamped);
        return (outA << 24) | (argb & 0x00FFFFFF);
    }
}
