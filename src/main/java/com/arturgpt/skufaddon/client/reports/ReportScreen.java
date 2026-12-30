package com.arturgpt.skufaddon.client.reports;

import com.arturgpt.skufaddon.reports.ReportLedger;
import com.arturgpt.skufaddon.reports.ReportLedger.PlayerRow;
import com.arturgpt.skufaddon.reports.ReportNetwork;
import com.arturgpt.skufaddon.reports.ReportReason;

import net.minecraft.ChatFormatting;
import net.minecraft.client.gui.GuiGraphics;
import net.minecraft.client.gui.components.Button;
import net.minecraft.client.gui.components.Checkbox;
import net.minecraft.client.gui.components.EditBox;
import net.minecraft.client.gui.screens.Screen;
import net.minecraft.network.chat.CommonComponents;
import net.minecraft.network.chat.Component;

import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import java.util.UUID;

final class ReportScreen extends Screen {

    private enum Page {
        PLAYERS,
        SUMMARY,
        REASONS,
        RECEIPT
    }

    private Page page = Page.PLAYERS;
    private PlayerRow target;
    private int firstPlayer;
    private Set<UUID> onlinePlayers = Set.of();
    private int mask;
    private int prefillMask;
    private String customReason = "";
    private String prefillCustomReason = "";
    private EditBox customReasonBox;
    private boolean sending;
    private boolean accepted;
    private boolean allTime;
    private int left;
    private int top;
    private int panelWidth;
    private int panelHeight;
    private Button submit;

    ReportScreen() {
        super(label("title"));
    }

    ReportScreen(@org.jetbrains.annotations.Nullable UUID targetId, int reasonMask, String customReason) {
        super(label("title"));
        this.prefillMask = reasonMask;
        this.prefillCustomReason = ReportReason.sanitizeCustomReason(customReason);
        this.mask = reasonMask;
        this.customReason = this.prefillCustomReason;
        if (targetId != null) {
            if (ReportLedger.isBogA(targetId)) {
                this.target = new PlayerRow(ReportLedger.BOG_A_ID, ReportLedger.BOG_A_NAME, 0);
                this.page = Page.REASONS;
            } else {
                for (PlayerRow row : ReportClient.players()) {
                    if (row.id().equals(targetId)) {
                        this.target = row;
                        this.page = Page.REASONS;
                        break;
                    }
                }
            }
        }
    }

    private static Component label(String key, Object... args) {
        return Component.translatable("skufaddon.reports." + key, args);
    }

    @Override
    protected void init() {
        panelWidth = Math.min(290, width - 12);
        panelHeight = Math.min(page == Page.REASONS ? 286 : 234, height - 8);
        left = (width - panelWidth) / 2;
        top = (height - panelHeight) / 2;
        customReasonBox = null;
        switch (page) {
            case PLAYERS -> initPlayers();
            case SUMMARY -> initSummary();
            case REASONS -> initReasons();
            case RECEIPT -> summaryAndDone(12);
        }
    }

    private void initPlayers() {
        List<PlayerRow> playerRows = ReportClient.players();
        List<PlayerRow> rows = new ArrayList<>(playerRows.size() + 1);
        rows.add(new PlayerRow(ReportLedger.BOG_A_ID, ReportLedger.BOG_A_NAME, 0));
        rows.addAll(playerRows);
        onlinePlayers = Set.copyOf(minecraft.getConnection().getOnlinePlayerIds());
        int perPage = Math.max(1, (panelHeight - 80) / 22);
        firstPlayer = Math.min(firstPlayer, Math.max(0, rows.size() - 1));
        for (int i = firstPlayer; i < Math.min(rows.size(), firstPlayer + perPage); i++) {
            PlayerRow row = rows.get(i);
            boolean isBogA = ReportLedger.isBogA(row.id());
            boolean self = !isBogA && row.id().equals(minecraft.player.getUUID());
            boolean online = !isBogA && onlinePlayers.contains(row.id());
            Component status = label(isBogA ? "watching" : self ? "you" : online ? "online" : "offline");
            button(left + 12, top + 44 + (i - firstPlayer) * 22, panelWidth - 24,
                    label("player", row.name(), status), () -> {
                        target = row;
                        mask = prefillMask;
                        customReason = prefillCustomReason;
                        page = Page.REASONS;
                        rebuildWidgets();
                    });
        }
        if (rows.size() > perPage) {
            button(left + 12, bottom(), 24, Component.literal("<"), () -> {
                firstPlayer = Math.max(0, firstPlayer - perPage);
                rebuildWidgets();
            }).active = firstPlayer > 0;
            button(left + panelWidth - 36, bottom(), 24, Component.literal(">"), () -> {
                firstPlayer += perPage;
                rebuildWidgets();
            }).active = firstPlayer + perPage < rows.size();
        }
        summaryAndDone(rows.size() > perPage ? 40 : 12);
    }

    private void summaryAndDone(int margin) {
        button(left + margin, bottom(), panelWidth - margin * 2 - 76, label("summary"), () -> {
            page = Page.SUMMARY;
            allTime = false;
            rebuildWidgets();
        });
        button(left + panelWidth - margin - 72, bottom(), 72, CommonComponents.GUI_DONE, this::onClose);
    }

    private void initSummary() {
        int tab = (panelWidth - 28) / 2;
        button(left + 12, top + 28, tab, label("shift"), () -> selectPeriod(false)).active = allTime;
        button(left + 16 + tab, top + 28, tab, label("lifetime"), () -> selectPeriod(true)).active = !allTime;
        button(left + 12, bottom(), panelWidth - 24, CommonComponents.GUI_BACK, this::back);
    }

    private void selectPeriod(boolean lifetime) {
        allTime = lifetime;
        rebuildWidgets();
    }

    private Component reasonName(String text) {
        for (ReportReason reason : ReportReason.values()) {
            if (reason.ruLabel.equalsIgnoreCase(text)) return Component.translatable(reason.key);
        }
        return Component.literal(ChatFormatting.stripFormatting(text));
    }

    private void renderSummary(GuiGraphics gui, int mouseX, int mouseY) {
        var summary = ReportClient.summary(allTime);
        int right = left + panelWidth - 12;
        var total = label("total", summary.total());
        gui.drawString(font, total, right - font.width(total), top + 11, 0xFFE1E6EB);
        int half = (panelWidth - 28) / 2;
        int activeX = left + 12 + (allTime ? half + 4 : 0);
        gui.fill(activeX, top + 48, activeX + half, top + 50, 0xFFD8AA61);
        int y = top + 55;
        int step = (bottom() - y - 44) / 3;
        var leaders = List.of(summary.sender(), summary.player(), summary.reason());
        var titles = List.of(label("chief"), label("most_reported"), label("popular"));
        Component hovered = null;
        for (int i = 0; i < leaders.size(); i++, y += step) {
            var leader = leaders.get(i);
            gui.fill(left + 12, y, right, y + step - 3, 0xFF2C3439);
            gui.drawString(font, titles.get(i), left + 18, y + 4, 0xFFBBC7CE);
            boolean empty = leader.count() == 0;
            Component value = empty ? label("quiet") :
                    i == 2 ? reasonName(leader.label()) : Component.literal(leader.label());
            String score = empty ? "" : "× " + leader.count();
            int available = panelWidth - 44 - font.width(score);
            boolean clipped = font.width(value) > available;
            String name = clipped ? font.plainSubstrByWidth(value.getString(), available - font.width("…")) + "…" :
                    value.getString();
            gui.drawString(font, name, left + 18, y + 16, empty ? 0xFF8F9DA3 : 0xFFFFFFFF);
            gui.drawString(font, score, right - 6 - font.width(score), y + 16, 0xFFFFCF84);
            if (clipped && mouseX >= left + 12 && mouseX < right && mouseY >= y && mouseY < y + step - 3)
                hovered = value;
        }
        counter(gui, left + 12, y, half, label("self_count"), summary.selfReports());
        counter(gui, left + 16 + half, y, half, label("bog_count"), summary.bogReports());
        if (hovered != null) gui.renderTooltip(font, font.split(hovered, panelWidth - 32), mouseX, mouseY);
    }

    private void counter(GuiGraphics gui, int x, int y, int w, Component title, int value) {
        gui.fill(x, y, x + w, y + 36, 0xFF182024);
        gui.drawCenteredString(font, title, x + w / 2, y + 6, 0xFFBBC7CE);
        gui.drawCenteredString(font, Integer.toString(value), x + w / 2, y + 21, 0xFFFFCF84);
    }

    private void initReasons() {
        ReportReason[] reasons = ReportReason.values();
        int y = top + 36;
        int bottomY = bottom();
        int editY = bottomY - 24;
        int maxListHeight = (editY - 14) - y;
        int step = Math.max(16, Math.min(21, maxListHeight / Math.max(1, reasons.length)));
        int checkHeight = Math.min(20, step);
        for (ReportReason reason : reasons) {
            Checkbox check = new Checkbox(left + 12, y, panelWidth - 24, checkHeight,
                    Component.translatable(reason.key), (mask & reason.bit) != 0) {

                @Override
                public void onPress() {
                    super.onPress();
                    mask = selected() ? mask | reason.bit : mask & ~reason.bit;
                    refreshSubmitActive();
                }

                @Override
                public void renderWidget(GuiGraphics gui, int mouseX, int mouseY, float partialTick) {
                    int box = Math.min(14, Math.max(10, getHeight() - 4));
                    int bx = getX();
                    int by = getY() + (getHeight() - box) / 2;
                    int border = isHoveredOrFocused() || selected() ? 0xFFD8AA61 : 0xFF5A656C;
                    gui.fill(bx, by, bx + box, by + box, border);
                    gui.fill(bx + 1, by + 1, bx + box - 1, by + box - 1, 0xFF182024);
                    if (selected()) {
                        gui.fill(bx + 3, by + 3, bx + box - 3, by + box - 3, 0xFFD8AA61);
                    }
                    int textColor = active ? 0xFFE1E6EB : 0xFF8F9DA3;
                    gui.drawString(font, getMessage(), bx + box + 6, getY() + (getHeight() - 8) / 2, textColor);
                }
            };
            check.active = !sending;
            addRenderableWidget(check);
            y += step;
        }
        customReasonBox = addRenderableWidget(new EditBox(
                font,
                left + 12,
                editY,
                panelWidth - 24,
                18,
                label("custom_label")));
        customReasonBox.setMaxLength(ReportReason.MAX_CUSTOM_REASON_LEN);
        customReasonBox.setValue(customReason);
        customReasonBox.setHint(label("custom_hint"));
        customReasonBox.setEditable(!sending);
        customReasonBox.setResponder(val -> {
            customReason = val;
            refreshSubmitActive();
        });
        button(left + 12, bottom(), 76, CommonComponents.GUI_BACK, this::back).active = !sending;
        submit = button(left + 94, bottom(), panelWidth - 106, label(sending ? "sending" : "submit"), () -> {
            sending = true;
            rebuildWidgets();
            ReportNetwork.send(target.id(), mask, customReason);
        });
        refreshSubmitActive();
    }

    private void refreshSubmitActive() {
        if (submit != null) {
            submit.active = ReportReason.validSubmission(mask, customReason) && !sending;
        }
    }

    void rosterUpdated() {
        if (page == Page.PLAYERS) rebuildWidgets();
    }

    @Override
    public void tick() {
        if (page == Page.PLAYERS && minecraft.getConnection() != null) {
            var current = minecraft.getConnection().getOnlinePlayerIds();
            if (onlinePlayers.size() != current.size() || !onlinePlayers.containsAll(current)) rebuildWidgets();
        }
    }

    void receipt(UUID id, boolean success) {
        if (!sending || !target.id().equals(id)) return;
        sending = false;
        accepted = success;
        page = Page.RECEIPT;
        rebuildWidgets();
    }

    private void back() {
        page = Page.PLAYERS;
        rebuildWidgets();
    }

    @Override
    public void onClose() {
        if (page == Page.SUMMARY || (page == Page.REASONS && !sending)) back();
        else super.onClose();
    }

    private int bottom() {
        return top + panelHeight - 29;
    }

    private Button button(int x, int y, int w, Component text, Runnable action) {
        return addRenderableWidget(Button.builder(text, btn -> action.run()).bounds(x, y, w, 20).build());
    }

    @Override
    public void render(GuiGraphics gui, int mouseX, int mouseY, float partialTick) {
        renderBackground(gui);
        gui.fill(left, top, left + panelWidth, top + panelHeight, 0xF2202529);
        gui.fill(left, top, left + panelWidth, top + 2, 0xFFD8AA61);
        Component heading = switch (page) {
            case PLAYERS -> title;
            case SUMMARY -> label("summary");
            case REASONS -> label("target", target.name());
            case RECEIPT -> label(accepted ? "thanks" : "rejected");
        };
        gui.drawString(font, heading, left + 12, top + 11, 0xFFFFCF84);
        Component description = switch (page) {
            case PLAYERS -> label("pick");
            case SUMMARY -> CommonComponents.EMPTY;
            case REASONS -> label("choose");
            case RECEIPT -> label(accepted ? "filed" : "invalid");
        };
        gui.drawWordWrap(font, description, left + 12, top + (page == Page.RECEIPT ? 42 : 26), panelWidth - 24,
                0xFFDDDDDD);
        if (page == Page.REASONS && customReasonBox != null) {
            gui.drawString(font, label("custom_label"), left + 12, customReasonBox.getY() - 11, 0xFFB8C0C8);
        }
        super.render(gui, mouseX, mouseY, partialTick);
        if (page == Page.SUMMARY) renderSummary(gui, mouseX, mouseY);
    }

    @Override
    public boolean isPauseScreen() {
        return false;
    }
}
