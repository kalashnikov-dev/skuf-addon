package com.arturgpt.skufaddon.client.reports;

import net.minecraft.network.chat.Component;

import xaero.common.HudMod;
import xaero.hud.minimap.info.InfoDisplay;
import xaero.hud.minimap.info.codec.InfoDisplayCommonStateCodecs;
import xaero.hud.minimap.info.widget.InfoDisplayCommonWidgetFactories;

import java.util.ArrayList;

final class XaeroReportDisplay {

    private static final String ID = "skufaddon_reports";

    static void register() {
        var manager = HudMod.INSTANCE.getMinimap().getInfoDisplays().getManager();
        if (manager.get(ID) != null) return;
        var order = new ArrayList<>(manager.getOrderedStream().map(InfoDisplay::getId).toList());
        InfoDisplay.Builder.<Boolean>begin()
                .setId(ID).setName(Component.translatable("skufaddon.reports.title"))
                .setDefaultState(true).setCodec(InfoDisplayCommonStateCodecs.BOOLEAN)
                .setWidgetFactory(InfoDisplayCommonWidgetFactories.OFF_ON)
                .setCompiler((display, compiler, session, width, pos) -> {
                    if (display.getState()) ReportClient.hudLines().forEach(compiler::addLine);
                }).setDestination(manager::add).build();
        order.add(ID);
        manager.setOrder(order);
    }

    private XaeroReportDisplay() {}
}
