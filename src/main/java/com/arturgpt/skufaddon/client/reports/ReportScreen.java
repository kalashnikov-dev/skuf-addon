package com.arturgpt.skufaddon.client.reports;

import com.arturgpt.skufaddon.reports.ReportLedger;
import com.arturgpt.skufaddon.reports.ReportLedger.PlayerRow;
import com.arturgpt.skufaddon.reports.ReportNetwork;
import com.arturgpt.skufaddon.reports.ReportReason;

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
        panelHeight = Math.min(234, height - 8);
        left = (width - panelWidth) / 2;
        top = (height - panelHeight) / 2;
        customReasonBox = null;
        switch (page) {
            case PLAYERS -> initPlayers();
            case REASONS -> initReasons();
            case RECEIPT -> button(left + 12, bottom(), panelWidth - 24, CommonComponents.GUI_DONE, this::onClose);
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
        button(left + panelWidth / 2 - 45, bottom(), 90, CommonComponents.GUI_DONE, this::onClose);
    }

    private void initReasons() {
        int y = top + 40;
        for (ReportReason reason : ReportReason.values()) {
            Checkbox check = new Checkbox(left + 12, y, panelWidth - 24, 20, Component.translatable(reason.key),
                    (mask & reason.bit) != 0) {

                @Override
                public void onPress() {
                    super.onPress();
                    mask = selected() ? mask | reason.bit : mask & ~reason.bit;
                    refreshSubmitActive();
                }
            };
            check.active = !sending;
            addRenderableWidget(check);
            y += 21;
        }
        customReasonBox = addRenderableWidget(new EditBox(
                font,
                left + 12,
                y + 15,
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
        if (page == Page.REASONS && !sending) back();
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
            case REASONS -> label("target", target.name());
            case RECEIPT -> label(accepted ? "thanks" : "rejected");
        };
        gui.drawString(font, heading, left + 12, top + 11, 0xFFFFCF84);
        Component description = switch (page) {
            case PLAYERS -> label("pick");
            case REASONS -> label("choose");
            case RECEIPT -> label(accepted ? "filed" : "invalid");
        };
        gui.drawWordWrap(font, description, left + 12, top + (page == Page.RECEIPT ? 42 : 26), panelWidth - 24,
                0xFFDDDDDD);
        if (page == Page.REASONS && customReasonBox != null) {
            gui.drawString(font, label("custom_label"), left + 12, customReasonBox.getY() - 11, 0xFFB8C0C8);
        }
        super.render(gui, mouseX, mouseY, partialTick);
    }

    @Override
    public boolean isPauseScreen() {
        return false;
    }
}
