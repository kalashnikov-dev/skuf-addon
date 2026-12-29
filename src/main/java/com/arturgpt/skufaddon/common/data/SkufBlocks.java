package com.arturgpt.skufaddon.common.data;

import com.arturgpt.skufaddon.SkufAddon;

import com.gregtechceu.gtceu.api.block.ActiveBlock;
import com.gregtechceu.gtceu.api.block.property.GTBlockStateProperties;
import com.gregtechceu.gtceu.api.data.tag.TagPrefix;
import com.gregtechceu.gtceu.common.data.GTMaterialBlocks;

import net.minecraft.ChatFormatting;
import net.minecraft.network.chat.Component;
import net.minecraft.world.item.BlockItem;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.TooltipFlag;
import net.minecraft.world.level.Level;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.SoundType;
import net.minecraft.world.level.material.MapColor;

import com.tterrag.registrate.util.entry.BlockEntry;

import java.util.List;

/**
 * GT material block helpers for multiblock structures.
 */
public final class SkufBlocks {

    public static BlockEntry<Block> COLLISION_CASING;
    public static BlockEntry<Block> SILENCE_CASING;
    public static BlockEntry<Block> SILENCE_LATTICE;
    public static BlockEntry<Block> FACTORY_CASING;
    public static BlockEntry<Block> HEART_CONDUIT;
    public static BlockEntry<Block> CHECKPOINT_CASING;
    public static BlockEntry<Block> DUSK_LANTERN;
    public static BlockEntry<Block> SILENCE_PROJECTOR;
    public static BlockEntry<Block> FACTORY_TRUSS;
    public static BlockEntry<Block> URAL_HEART_BLOCK;
    public static BlockEntry<Block> GATE_SECTION;
    public static BlockEntry<Block> UGAR_FOCUS_MODULE;
    public static BlockEntry<Block> BROKEN_MONITOR_BLOCK;
    public static BlockEntry<Block> CASING_POHUIT_REINFORCED;
    public static BlockEntry<Block> CASING_PROVAL_CONCRETE;
    public static BlockEntry<ActiveBlock> VP_TRANSMITTER;

    private SkufBlocks() {}

    private static BlockItem tippedItem(Block block, Item.Properties props, String id) {
        return new BlockItem(block, props) {

            @Override
            public void appendHoverText(ItemStack stack, Level level, List<Component> tooltip, TooltipFlag flag) {
                tooltip.add(Component.translatable("tooltip.skufaddon." + id).withStyle(ChatFormatting.GRAY));
            }
        };
    }

    public static void init() {
        COLLISION_CASING = SkufAddon.REGISTRATE.block("collision_casing", Block::new)
                .properties(props -> props.mapColor(MapColor.COLOR_GRAY).sound(SoundType.METAL)
                        .strength(5.0f, 6.0f).requiresCorrectToolForDrops())
                .item((b, p) -> tippedItem(b, p, "collision_casing")).build().register();
        SILENCE_CASING = SkufAddon.REGISTRATE.block("silence_casing", Block::new)
                .properties(props -> props.mapColor(MapColor.COLOR_GRAY).sound(SoundType.METAL)
                        .strength(5.0f, 6.0f).requiresCorrectToolForDrops())
                .item((b, p) -> tippedItem(b, p, "silence_casing")).build().register();
        SILENCE_LATTICE = SkufAddon.REGISTRATE.block("silence_lattice", Block::new)
                .properties(props -> props.noOcclusion().mapColor(MapColor.COLOR_GRAY).sound(SoundType.METAL)
                        .strength(5.0f, 6.0f).requiresCorrectToolForDrops())
                .item((b, p) -> tippedItem(b, p, "silence_lattice")).build().register();
        FACTORY_CASING = SkufAddon.REGISTRATE.block("factory_casing", Block::new)
                .properties(props -> props.mapColor(MapColor.COLOR_GRAY).sound(SoundType.METAL)
                        .strength(5.0f, 6.0f).requiresCorrectToolForDrops())
                .item((b, p) -> tippedItem(b, p, "factory_casing")).build().register();
        HEART_CONDUIT = SkufAddon.REGISTRATE.block("heart_conduit", Block::new)
                .properties(props -> props.noOcclusion().mapColor(MapColor.COLOR_GRAY).sound(SoundType.METAL)
                        .strength(5.0f, 6.0f).requiresCorrectToolForDrops())
                .item((b, p) -> tippedItem(b, p, "heart_conduit")).build().register();
        CHECKPOINT_CASING = SkufAddon.REGISTRATE.block("checkpoint_casing", Block::new)
                .properties(props -> props.mapColor(MapColor.COLOR_GRAY).sound(SoundType.METAL)
                        .strength(5.0f, 6.0f).requiresCorrectToolForDrops())
                .item((b, p) -> tippedItem(b, p, "checkpoint_casing")).build().register();
        DUSK_LANTERN = SkufAddon.REGISTRATE.block("dusk_lantern", Block::new)
                .properties(props -> props.lightLevel(state -> 14).mapColor(MapColor.COLOR_GRAY).sound(SoundType.METAL)
                        .strength(5.0f, 6.0f).requiresCorrectToolForDrops())
                .item((b, p) -> tippedItem(b, p, "dusk_lantern")).build().register();
        SILENCE_PROJECTOR = SkufAddon.REGISTRATE.block("silence_projector", Block::new)
                .properties(props -> props.mapColor(MapColor.COLOR_GRAY).sound(SoundType.METAL)
                        .strength(5.0f, 6.0f).requiresCorrectToolForDrops())
                .item((block, props) -> new BlockItem(block, props) {

                    @Override
                    public void appendHoverText(ItemStack stack, Level level, java.util.List<Component> tooltip,
                                                TooltipFlag flag) {
                        tooltip.add(Component.translatable("skufaddon.end.silence_projector"));
                    }
                }).build().register();
        FACTORY_TRUSS = SkufAddon.REGISTRATE.block("factory_truss", Block::new)
                .properties(props -> props.noOcclusion().mapColor(MapColor.COLOR_GRAY).sound(SoundType.METAL)
                        .strength(5.0f, 6.0f).requiresCorrectToolForDrops())
                .item((block, props) -> new BlockItem(block, props) {

                    @Override
                    public void appendHoverText(ItemStack stack, Level level, java.util.List<Component> tooltip,
                                                TooltipFlag flag) {
                        tooltip.add(Component.translatable("skufaddon.end.factory_truss"));
                    }
                }).build().register();
        URAL_HEART_BLOCK = SkufAddon.REGISTRATE.block("ural_heart_block", Block::new)
                .properties(props -> props.mapColor(MapColor.COLOR_GRAY).sound(SoundType.METAL)
                        .strength(5.0f, 6.0f).requiresCorrectToolForDrops())
                .item((block, props) -> new BlockItem(block, props) {

                    @Override
                    public void appendHoverText(ItemStack stack, Level level, java.util.List<Component> tooltip,
                                                TooltipFlag flag) {
                        tooltip.add(Component.translatable("skufaddon.end.ural_heart_block"));
                    }
                }).build().register();
        GATE_SECTION = SkufAddon.REGISTRATE.block("gate_section", Block::new)
                .properties(props -> props.mapColor(MapColor.COLOR_GRAY).sound(SoundType.METAL)
                        .strength(5.0f, 6.0f).requiresCorrectToolForDrops())
                .item((block, props) -> new BlockItem(block, props) {

                    @Override
                    public void appendHoverText(ItemStack stack, Level level, java.util.List<Component> tooltip,
                                                TooltipFlag flag) {
                        tooltip.add(Component.translatable("skufaddon.end.gate_section"));
                    }
                }).build().register();
        UGAR_FOCUS_MODULE = SkufAddon.REGISTRATE.block("ugar_focus_module", Block::new)
                .properties(props -> props.mapColor(MapColor.COLOR_PURPLE).sound(SoundType.METAL)
                        .strength(5.0f, 6.0f).requiresCorrectToolForDrops())
                .item((block, props) -> new BlockItem(block, props) {

                    @Override
                    public void appendHoverText(ItemStack stack,
                                                Level level,
                                                List<Component> lines,
                                                TooltipFlag flag) {
                        lines.add(Component.translatable("skufaddon.collider.module"));
                    }
                }).build().register();

        VP_TRANSMITTER = SkufAddon.REGISTRATE.block("vp_transmitter", ActiveBlock::new)
                .properties(props -> props.mapColor(MapColor.COLOR_CYAN).sound(SoundType.METAL)
                        .strength(5.0f, 6.0f).requiresCorrectToolForDrops()
                        .lightLevel(state -> state.getValue(GTBlockStateProperties.ACTIVE) ? 14 : 0))
                .item((b, p) -> tippedItem(b, p, "vp_transmitter")).build().register();

        BROKEN_MONITOR_BLOCK = SkufAddon.REGISTRATE
                .block("block_broken_monitor", Block::new)
                .properties(props -> props
                        .mapColor(MapColor.COLOR_BLACK)
                        .sound(SoundType.GLASS)
                        .strength(0.8f, 0.8f)
                        .requiresCorrectToolForDrops())
                .item((b, p) -> tippedItem(b, p, "block_broken_monitor")).build().register();

        CASING_POHUIT_REINFORCED = SkufAddon.REGISTRATE
                .block("casing_pohuit_reinforced", Block::new)
                .properties(props -> props
                        .mapColor(MapColor.COLOR_GRAY)
                        .sound(SoundType.METAL)
                        .strength(5.0f, 6.0f)
                        .requiresCorrectToolForDrops())
                .item((b, p) -> tippedItem(b, p, "casing_pohuit_reinforced")).build().register();

        CASING_PROVAL_CONCRETE = SkufAddon.REGISTRATE
                .block("casing_proval_concrete", Block::new)
                .properties(props -> props
                        .mapColor(MapColor.STONE)
                        .sound(SoundType.STONE)
                        .strength(4.0f, 5.0f)
                        .requiresCorrectToolForDrops())
                .item((b, p) -> tippedItem(b, p, "casing_proval_concrete")).build().register();
    }

    @SuppressWarnings("unchecked")
    public static BlockEntry<Block> skufitFrame() {
        return (BlockEntry<Block>) GTMaterialBlocks.MATERIAL_BLOCKS.get(TagPrefix.frameGt, SkufMaterials.skufit);
    }

    @SuppressWarnings("unchecked")
    public static BlockEntry<Block> pokhuitFrame() {
        return (BlockEntry<Block>) GTMaterialBlocks.MATERIAL_BLOCKS.get(TagPrefix.frameGt, SkufMaterials.pokhuit);
    }

    @SuppressWarnings("unchecked")
    public static BlockEntry<Block> correctMatterBlock() {
        return (BlockEntry<Block>) GTMaterialBlocks.MATERIAL_BLOCKS.get(TagPrefix.block, SkufMaterials.correctMatter);
    }

    public static BlockEntry<Block> brokenMonitorBlock() {
        return BROKEN_MONITOR_BLOCK;
    }
}
