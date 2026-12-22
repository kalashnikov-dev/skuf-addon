package com.arturgpt.skufaddon.integration.emi;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Function;

final class SkufIndexOrder {

    private static final Map<String, Integer> RANK = buildRanks();

    private SkufIndexOrder() {}

    // EMI uses a linked list. Only replace our slots, preserving NBT variants and other mods' positions.
    static <T> void sort(List<T> index, Function<T, String> path) {
        List<T> ours = new ArrayList<>();
        for (T stack : index) {
            if (path.apply(stack) != null) ours.add(stack);
        }
        ours.sort(Comparator.comparingInt(stack -> RANK.getOrDefault(path.apply(stack), Integer.MAX_VALUE)));
        var ordered = ours.iterator();
        var slots = index.listIterator();
        while (slots.hasNext() && ordered.hasNext()) {
            if (path.apply(slots.next()) != null) slots.set(ordered.next());
        }
    }

    private static Map<String, Integer> buildRanks() {
        List<String> ids = new ArrayList<>();
        List<String> tiers = List.of("lv", "mv", "hv", "ev", "iv", "luv", "zpm", "uv", "uhv");
        for (String model : List.of("normis_filtration_machine", "cnc_machine", "pot_distillery", "vibe_stabilizer")) {
            for (String tier : tiers) ids.add(tier + "_" + model);
        }

        for (String tier : tiers) ids.add(tier + "_smoldering_pukan");
        ids.addAll(List.of("skufizator", "chelyabinsk_proval", "razbor_geympleya", "sauna_egora", "vashche_pohuy"));
        ids.addAll(List.of("dodik_circuit_1", "dodik_circuit_2", "dodik_circuit_3",
                "correct_developer_schematic", "arturian_mainframe"));

        ids.addAll(List.of("casing_proval_concrete", "block_broken_monitor", "egor_core", "casing_pohuit_reinforced",
                "vp_transmitter", "vp_relay", "vp_synchronizer"));
        ids.addAll(List.of("cnc_bit", "cnc_cutter", "capacitor", "burnt_capacitor", "burnt_cable_debris",
                "myposhko_script", "pravilnaya_vesh", "charred_developer_circuit", "demo", "normis_singularity",
                "correct_matter_microcapsule", "antizoomer_core", "absolute_pohuit", "vibe_singularity",
                "factory_order_core"));

        List<String> fluids = List.of("skufit", "honest_steel",
                "sweat", "puff_smoke", "jizhnyak", "ugar_gas", "condensed_sweat",
                "pokhuit", "dense_jizhnyak", "zhizhnyak_loss", "stabilized_vibe",
                "technical_tears", "coolant_of_denial", "hidden_sweat",
                "warm_vibe_steam", "diluted_sweat", "padik_noble_gas");
        ids.addAll(fluids);
        for (String fluid : fluids) ids.add(fluid + "_bucket");

        // GT generates only the forms supported by each material. Missing forms take no slots.
        for (String material : List.of("skufit", "normie_dust", "honest_steel", "pokhuit", "correct_matter",
                "slag_ignore", "crystallized_dodik_sweat", "chelyabinsk_shale", "ural_isotope",
                "technical_tears", "memetic_neutron", "defective_meaning")) {
            ids.addAll(List.of(material + "_ingot", material + "_nugget", material + "_block",
                    material + "_dust", "small_" + material + "_dust", "tiny_" + material + "_dust"));
            for (String grade : List.of("chipped_", "flawed_", "", "flawless_", "exquisite_")) {
                ids.add(grade + material + "_gem");
            }
            ids.add(material + "_plate");
            ids.add("double_" + material + "_plate");
            for (String form : List.of("foil", "rod", "bolt", "screw", "gear", "frame")) {
                ids.add(material + "_" + form);
            }
        }
        for (String form : List.of("wire", "cable")) {
            for (String conductor : List.of("honest_steel", "pokhuit", "crystallized_dodik_sweat")) {
                for (String size : List.of("single", "double", "quadruple", "octal", "hex")) {
                    ids.add(conductor + "_" + size + "_" + form);
                }
            }
        }
        List<String> ores = List.of("skufit", "pokhuit", "chelyabinsk_shale");
        for (String ore : ores) {
            ids.addAll(List.of(ore + "_indicator", "raw_" + ore, "raw_" + ore + "_block",
                    "crushed_" + ore + "_ore", "purified_" + ore + "_ore", "refined_" + ore + "_ore",
                    "impure_" + ore + "_dust", "pure_" + ore + "_dust"));
        }
        for (String ore : ores) {
            for (String rock : List.of("", "deepslate_", "andesite_", "diorite_", "granite_", "red_granite_",
                    "marble_", "tuff_", "gravel_", "sand_", "red_sand_", "netherrack_", "basalt_",
                    "blackstone_", "endstone_")) {
                ids.add(rock + ore + "_ore");
            }
        }

        Map<String, Integer> ranks = new HashMap<>();
        for (int i = 0; i < ids.size(); i++) ranks.put(ids.get(i), i);
        return Map.copyOf(ranks);
    }
}
