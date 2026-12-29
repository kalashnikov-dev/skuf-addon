package com.arturgpt.skufaddon.phone;

import net.minecraft.ChatFormatting;
import net.minecraft.network.chat.Component;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.InteractionResultHolder;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.entity.player.Player;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.TooltipFlag;
import net.minecraft.world.item.UseAnim;
import net.minecraft.world.level.Level;
import net.minecraftforge.api.distmarker.Dist;
import net.minecraftforge.client.extensions.common.IClientItemExtensions;
import net.minecraftforge.fml.DistExecutor;

import java.util.List;
import java.util.function.Consumer;

import javax.annotation.Nullable;

/**
 * Interactive 3D «Айфон 13» item: Bog A calls, P2P player calls, voice reports (Shift+RMB hold),
 * F7 DM chat shortcut, and F9 camera shortcut.
 */
public class PhoneItem extends Item {

    public static final int MAX_RECORD_TICKS = 300; // 15 seconds

    public PhoneItem(Properties properties) {
        super(properties.stacksTo(1));
    }

    @Override
    public InteractionResultHolder<ItemStack> use(Level level, Player player, InteractionHand hand) {
        ItemStack stack = player.getItemInHand(hand);
        if (player.isShiftKeyDown()) {
            player.startUsingItem(hand);
            if (level.isClientSide) {
                DistExecutor.unsafeRunWhenOn(Dist.CLIENT,
                        () -> com.arturgpt.skufaddon.client.phone.PhoneClient::onShiftRecordStart);
            }
            return InteractionResultHolder.consume(stack);
        }
        if (level.isClientSide) {
            DistExecutor.unsafeRunWhenOn(Dist.CLIENT,
                    () -> com.arturgpt.skufaddon.client.phone.PhoneClient::onPhoneRightClick);
        }
        return InteractionResultHolder.sidedSuccess(stack, level.isClientSide);
    }

    @Override
    public int getUseDuration(ItemStack stack) {
        return MAX_RECORD_TICKS;
    }

    @Override
    public UseAnim getUseAnimation(ItemStack stack) {
        return UseAnim.NONE;
    }

    @Override
    public void releaseUsing(ItemStack stack, Level level, LivingEntity entity, int timeLeft) {
        if (level.isClientSide && entity instanceof Player) {
            DistExecutor.unsafeRunWhenOn(Dist.CLIENT,
                    () -> com.arturgpt.skufaddon.client.phone.PhoneClient::onShiftRecordStop);
        }
    }

    @Override
    public ItemStack finishUsingItem(ItemStack stack, Level level, LivingEntity entity) {
        if (level.isClientSide && entity instanceof Player) {
            DistExecutor.unsafeRunWhenOn(Dist.CLIENT,
                    () -> com.arturgpt.skufaddon.client.phone.PhoneClient::onShiftRecordStop);
        }
        return stack;
    }

    @Override
    public void appendHoverText(ItemStack stack, @Nullable Level level, List<Component> tooltip, TooltipFlag flag) {
        tooltip.add(Component.translatable("skufaddon.phone.tooltip.1").withStyle(ChatFormatting.GRAY));
        tooltip.add(Component.translatable("skufaddon.phone.tooltip.2").withStyle(ChatFormatting.DARK_GRAY));
    }

    @Override
    public void initializeClient(Consumer<IClientItemExtensions> consumer) {
        consumer.accept(com.arturgpt.skufaddon.client.phone.PhoneClientExtensions.INSTANCE);
    }
}
