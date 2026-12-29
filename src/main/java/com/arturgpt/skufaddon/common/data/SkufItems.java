package com.arturgpt.skufaddon.common.data;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.common.machine.multiblock.vp.VpSynchronizer;

import net.minecraft.ChatFormatting;
import net.minecraft.network.chat.Component;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.TooltipFlag;
import net.minecraft.world.level.Level;

import com.tterrag.registrate.util.entry.ItemEntry;

import java.util.List;
import java.util.function.UnaryOperator;

/**
 * Standalone items that are not tied to the GregTech material system.
 * For material-based items (ingots, gears, bolts, etc.) use {@link SkufMaterials} instead.
 * Tiered hull-style blocks live in {@link SkufComponentMachines}.
 * When adding or renaming an item, place its registry path in the matching group in SkufIndexOrder.buildRanks().
 */
public class SkufItems {

    public static ItemEntry<Item> PRAVILNAYA_VESH;

    public static ItemEntry<Item> CNC_BIT;
    public static ItemEntry<Item> CNC_CUTTER;

    public static ItemEntry<Item> DODIK_CIRCUIT_BASIC;
    public static ItemEntry<Item> DODIK_CIRCUIT_ADVANCED;
    public static ItemEntry<Item> DODIK_CIRCUIT_EXTREME;

    public static ItemEntry<Item> CAPACITOR;
    public static ItemEntry<Item> BURNT_CAPACITOR;
    public static ItemEntry<Item> BURNT_CABLE_DEBRIS;
    public static ItemEntry<Item> CHARRED_DEVELOPER_CIRCUIT;

    public static ItemEntry<Item> MYPOSHKO_SCRIPT;
    public static ItemEntry<Item> EGOR_CORE;

    public static ItemEntry<Item> CORRECT_MATTER_MICROCAPSULE;
    public static ItemEntry<Item> ANTIZOOMER_CORE;
    public static ItemEntry<Item> CORRECT_DEVELOPER_SCHEMATIC;
    public static ItemEntry<Item> NORMIS_SINGULARITY;
    public static ItemEntry<Item> ABSOLUTE_POHUIT;
    public static ItemEntry<Item> ARTURIAN_MAINFRAME;
    public static ItemEntry<Item> VIBE_SINGULARITY;
    public static ItemEntry<Item> FACTORY_ORDER_CORE;

    public static ItemEntry<Item> DEMO;
    public static ItemEntry<VpSynchronizer> VP_SYNCHRONIZER;
    public static ItemEntry<com.arturgpt.skufaddon.phone.PhoneItem> IPHONE_13;

    public static ItemEntry<Item> MALYAVA_BOARD;
    public static ItemEntry<Item> POSTIRONY_LENS;
    public static ItemEntry<Item> UGAR_FOCUSER;
    public static ItemEntry<Item> MEANING_STABILIZER;
    public static ItemEntry<Item> OBSHCHAK_BOARD;
    public static ItemEntry<Item> SHUKHER_DUST;
    public static ItemEntry<Item> PRIME_RING;
    public static ItemEntry<Item> SILENCE_EMITTER;
    public static ItemEntry<Item> ZONING_CASSETTE;
    public static ItemEntry<Item> SILENCE_IMPRINT;
    public static ItemEntry<Item> BLAT_CIRCUIT;
    public static ItemEntry<Item> LATRINE_SEDIMENT;
    public static ItemEntry<Item> PRISON_BAR;
    public static ItemEntry<Item> FACTORY_FRAME;
    public static ItemEntry<Item> URAL_HEART;
    public static ItemEntry<Item> SHIV_BLANK;
    public static ItemEntry<Item> THIEVES_SEAL;
    public static ItemEntry<Item> LAST_BUS_TICKET;
    public static ItemEntry<Item> LAST_SHIFT_BOARD;
    public static ItemEntry<Item> LAST_SHIFT_DUST;
    public static ItemEntry<Item> PEACE_INGOT;
    public static ItemEntry<Item> SETTLEMENT_CROWBAR;
    public static ItemEntry<Item> BARBED_SPAN;
    public static ItemEntry<Item> END_STABILIZER;
    public static ItemEntry<Item> DEREVENSKIY_POKOY_SINGULARITY;

    private static final class TippedItem extends Item {

        private final String tooltipKey;

        TippedItem(Properties props, String id) {
            super(props);
            this.tooltipKey = "tooltip.skufaddon." + id;
        }

        @Override
        public void appendHoverText(ItemStack stack, Level level, List<Component> tooltip, TooltipFlag flag) {
            tooltip.add(Component.translatable(tooltipKey).withStyle(ChatFormatting.GRAY));
        }
    }

    private static ItemEntry<Item> tipped(String id) {
        return tipped(id, UnaryOperator.identity());
    }

    private static ItemEntry<Item> tipped(String id, UnaryOperator<Item.Properties> configure) {
        return SkufAddon.REGISTRATE
                .<Item>item(id, props -> new TippedItem(props, id))
                .properties(configure::apply)
                .register();
    }

    public static void init() {
        VP_SYNCHRONIZER = SkufAddon.REGISTRATE.item("vp_synchronizer", VpSynchronizer::new).register();
        IPHONE_13 = SkufAddon.REGISTRATE.item("iphone_13", com.arturgpt.skufaddon.phone.PhoneItem::new)
                .model((ctx, prov) -> {}).register();
        DODIK_CIRCUIT_BASIC = tipped("dodik_circuit_1");
        DODIK_CIRCUIT_ADVANCED = tipped("dodik_circuit_2");
        DODIK_CIRCUIT_EXTREME = tipped("dodik_circuit_3");
        PRAVILNAYA_VESH = tipped("pravilnaya_vesh");
        CNC_BIT = tipped("cnc_bit");
        CNC_CUTTER = tipped("cnc_cutter");
        CAPACITOR = tipped("capacitor");
        BURNT_CAPACITOR = tipped("burnt_capacitor");
        BURNT_CABLE_DEBRIS = tipped("burnt_cable_debris");
        CHARRED_DEVELOPER_CIRCUIT = tipped("charred_developer_circuit");
        MYPOSHKO_SCRIPT = tipped("myposhko_script");
        EGOR_CORE = tipped("egor_core");
        CORRECT_MATTER_MICROCAPSULE = tipped("correct_matter_microcapsule");
        ANTIZOOMER_CORE = tipped("antizoomer_core");
        CORRECT_DEVELOPER_SCHEMATIC = tipped("correct_developer_schematic");
        NORMIS_SINGULARITY = tipped("normis_singularity");
        ABSOLUTE_POHUIT = tipped("absolute_pohuit");
        ARTURIAN_MAINFRAME = tipped("arturian_mainframe");
        VIBE_SINGULARITY = tipped("vibe_singularity");
        FACTORY_ORDER_CORE = tipped("factory_order_core");
        DEMO = tipped("demo");
        MALYAVA_BOARD = tipped("malyava_board");
        POSTIRONY_LENS = tipped("postirony_lens");
        UGAR_FOCUSER = tipped("ugar_focuser");
        MEANING_STABILIZER = tipped("meaning_stabilizer");
        OBSHCHAK_BOARD = tipped("obshchak_board");
        SHUKHER_DUST = tipped("shukher_dust");
        PRIME_RING = tipped("prime_ring");
        SILENCE_EMITTER = tipped("silence_emitter");
        ZONING_CASSETTE = tipped("zoning_cassette");
        SILENCE_IMPRINT = tipped("silence_imprint");
        BLAT_CIRCUIT = tipped("blat_circuit");
        LATRINE_SEDIMENT = tipped("latrine_sediment");
        PRISON_BAR = tipped("prison_bar");
        FACTORY_FRAME = tipped("factory_frame");
        URAL_HEART = tipped("ural_heart");
        SHIV_BLANK = tipped("shiv_blank");
        THIEVES_SEAL = tipped("thieves_seal");
        LAST_BUS_TICKET = tipped("last_bus_ticket", p -> p.stacksTo(1));
        LAST_SHIFT_BOARD = tipped("last_shift_board");
        LAST_SHIFT_DUST = tipped("last_shift_dust");
        PEACE_INGOT = tipped("peace_ingot");
        SETTLEMENT_CROWBAR = tipped("settlement_crowbar");
        BARBED_SPAN = tipped("barbed_span");
        END_STABILIZER = tipped("end_stabilizer");
        DEREVENSKIY_POKOY_SINGULARITY = tipped("derevenskiy_pokoy_singularity");
    }
}
