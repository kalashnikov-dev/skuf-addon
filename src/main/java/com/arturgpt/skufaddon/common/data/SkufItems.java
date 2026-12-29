package com.arturgpt.skufaddon.common.data;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.common.machine.multiblock.vp.VpSynchronizer;

import net.minecraft.world.item.Item;

import com.tterrag.registrate.util.entry.ItemEntry;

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

    public static void init() {
        VP_SYNCHRONIZER = SkufAddon.REGISTRATE.item("vp_synchronizer", VpSynchronizer::new).register();
        IPHONE_13 = SkufAddon.REGISTRATE.item("iphone_13", com.arturgpt.skufaddon.phone.PhoneItem::new)
                .model((ctx, prov) -> {}).register();
        DODIK_CIRCUIT_BASIC = SkufAddon.REGISTRATE
                .item("dodik_circuit_1", Item::new)
                .register();

        DODIK_CIRCUIT_ADVANCED = SkufAddon.REGISTRATE
                .item("dodik_circuit_2", Item::new)
                .register();

        DODIK_CIRCUIT_EXTREME = SkufAddon.REGISTRATE
                .item("dodik_circuit_3", Item::new)
                .register();

        PRAVILNAYA_VESH = SkufAddon.REGISTRATE
                .item("pravilnaya_vesh", Item::new)
                .register();

        CNC_BIT = SkufAddon.REGISTRATE
                .item("cnc_bit", Item::new)
                .register();

        CNC_CUTTER = SkufAddon.REGISTRATE
                .item("cnc_cutter", Item::new)
                .register();

        CAPACITOR = SkufAddon.REGISTRATE
                .item("capacitor", Item::new)
                .register();

        BURNT_CAPACITOR = SkufAddon.REGISTRATE
                .item("burnt_capacitor", Item::new)
                .register();

        BURNT_CABLE_DEBRIS = SkufAddon.REGISTRATE
                .item("burnt_cable_debris", Item::new)
                .register();

        CHARRED_DEVELOPER_CIRCUIT = SkufAddon.REGISTRATE
                .item("charred_developer_circuit", Item::new)
                .register();

        MYPOSHKO_SCRIPT = SkufAddon.REGISTRATE
                .item("myposhko_script", Item::new)
                .register();

        EGOR_CORE = SkufAddon.REGISTRATE
                .item("egor_core", Item::new)
                .register();

        CORRECT_MATTER_MICROCAPSULE = SkufAddon.REGISTRATE
                .item("correct_matter_microcapsule", Item::new)
                .register();

        ANTIZOOMER_CORE = SkufAddon.REGISTRATE
                .item("antizoomer_core", Item::new)
                .register();

        CORRECT_DEVELOPER_SCHEMATIC = SkufAddon.REGISTRATE
                .item("correct_developer_schematic", Item::new)
                .register();

        NORMIS_SINGULARITY = SkufAddon.REGISTRATE
                .item("normis_singularity", Item::new)
                .register();

        ABSOLUTE_POHUIT = SkufAddon.REGISTRATE
                .item("absolute_pohuit", Item::new)
                .register();

        ARTURIAN_MAINFRAME = SkufAddon.REGISTRATE
                .item("arturian_mainframe", Item::new)
                .register();

        VIBE_SINGULARITY = SkufAddon.REGISTRATE
                .item("vibe_singularity", Item::new)
                .register();

        FACTORY_ORDER_CORE = SkufAddon.REGISTRATE
                .item("factory_order_core", Item::new)
                .register();

        DEMO = SkufAddon.REGISTRATE
                .item("demo", Item::new)
                .register();

        MALYAVA_BOARD = SkufAddon.REGISTRATE.item("malyava_board", Item::new).register();
        POSTIRONY_LENS = SkufAddon.REGISTRATE.item("postirony_lens", Item::new).register();
        UGAR_FOCUSER = SkufAddon.REGISTRATE.item("ugar_focuser", Item::new).register();
        MEANING_STABILIZER = SkufAddon.REGISTRATE.item("meaning_stabilizer", Item::new).register();
        OBSHCHAK_BOARD = SkufAddon.REGISTRATE.item("obshchak_board", Item::new).register();
        SHUKHER_DUST = SkufAddon.REGISTRATE.item("shukher_dust", Item::new).register();
        PRIME_RING = SkufAddon.REGISTRATE.item("prime_ring", Item::new).register();
        SILENCE_EMITTER = SkufAddon.REGISTRATE.item("silence_emitter", Item::new).register();
        ZONING_CASSETTE = SkufAddon.REGISTRATE.item("zoning_cassette", Item::new).register();
        SILENCE_IMPRINT = SkufAddon.REGISTRATE.item("silence_imprint", Item::new).register();
        BLAT_CIRCUIT = SkufAddon.REGISTRATE.item("blat_circuit", Item::new).register();
        LATRINE_SEDIMENT = SkufAddon.REGISTRATE.item("latrine_sediment", Item::new).register();
        PRISON_BAR = SkufAddon.REGISTRATE.item("prison_bar", Item::new).register();
        FACTORY_FRAME = SkufAddon.REGISTRATE.item("factory_frame", Item::new).register();
        URAL_HEART = SkufAddon.REGISTRATE.item("ural_heart", Item::new).register();
        SHIV_BLANK = SkufAddon.REGISTRATE.item("shiv_blank", Item::new).register();
        THIEVES_SEAL = SkufAddon.REGISTRATE.item("thieves_seal", Item::new).register();
        LAST_BUS_TICKET = SkufAddon.REGISTRATE.item("last_bus_ticket", Item::new).properties(p -> p.stacksTo(1))
                .register();
        LAST_SHIFT_BOARD = SkufAddon.REGISTRATE.item("last_shift_board", Item::new).register();
        LAST_SHIFT_DUST = SkufAddon.REGISTRATE.item("last_shift_dust", Item::new).register();
        PEACE_INGOT = SkufAddon.REGISTRATE.item("peace_ingot", Item::new).register();
        SETTLEMENT_CROWBAR = SkufAddon.REGISTRATE.item("settlement_crowbar", Item::new).register();
        BARBED_SPAN = SkufAddon.REGISTRATE.item("barbed_span", Item::new).register();
        END_STABILIZER = SkufAddon.REGISTRATE.item("end_stabilizer", Item::new).register();
        DEREVENSKIY_POKOY_SINGULARITY = SkufAddon.REGISTRATE.item("derevenskiy_pokoy_singularity", Item::new)
                .register();
    }
}
