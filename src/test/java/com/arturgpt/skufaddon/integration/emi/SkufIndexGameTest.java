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
        var index = new ArrayList<>(List.of("last_shift_board", "other", "malyava_board", "arturian_mainframe"));
        SkufIndexOrder.sort(index, id -> id.equals("other") ? null : id);
        if (!index.equals(List.of("arturian_mainframe", "other", "malyava_board", "last_shift_board"))) {
            helper.fail("Board order or foreign slot changed " + index);
        }
        helper.succeed();
    }
}
