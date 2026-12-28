package com.arturgpt.skufaddon.integration.emi;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;
import net.minecraftforge.registries.ForgeRegistries;

import java.util.ArrayList;
import java.util.List;
import java.util.stream.Stream;

@PrefixGameTestTemplate(false)
@GameTestHolder(SkufAddon.MOD_ID)
public final class SkufIndexGameTest {

    private SkufIndexGameTest() {}

    @GameTest(template = "empty_5x5", timeoutTicks = 40)
    public static void allIndexEntriesRanked(GameTestHelper helper) {
        var missing = Stream.concat(ForgeRegistries.ITEMS.getKeys().stream(), ForgeRegistries.FLUIDS.getKeys().stream())
                .filter(id -> id.getNamespace().equals(SkufAddon.MOD_ID))
                .map(id -> id.getPath()).filter(id -> !id.startsWith("flowing_"))
                .filter(path -> SkufIndexOrder.rank(path) == Integer.MAX_VALUE).toList();
        if (!missing.isEmpty()) helper.fail("Unranked EMI paths " + missing);
        if (SkufIndexOrder.rank("memetic_collider") != SkufIndexOrder.rank("vashche_pohuy") + 1 ||
                SkufIndexOrder.rank("ugar_focus_module") != SkufIndexOrder.rank("ugar_focuser") + 1)
            helper.fail("Collider EMI order");
        var order = List.of("skufizator", "chelyabinsk_proval", "razbor_geympleya", "sauna_egora", "vashche_pohuy",
                "memetic_collider", "singular_vtykatel", "correct_things_factory", "pgt_gate");
        for (int i = 1; i < order.size(); i++)
            if (SkufIndexOrder.rank(order.get(i)) != SkufIndexOrder.rank(order.get(i - 1)) + 1)
                helper.fail("Multiblock order " + order.get(i));
        var index = new ArrayList<>(List.of("last_shift_board", "other", "malyava_board", "arturian_mainframe"));
        SkufIndexOrder.sort(index, id -> id.equals("other") ? null : id);
        if (!index.equals(List.of("arturian_mainframe", "other", "malyava_board", "last_shift_board"))) {
            helper.fail("Board order or foreign slot changed " + index);
        }
        helper.succeed();
    }
}
