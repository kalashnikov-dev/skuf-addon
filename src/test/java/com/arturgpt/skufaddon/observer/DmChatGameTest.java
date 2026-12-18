package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.client.observer.DmTheme;
import com.arturgpt.skufaddon.client.observer.DmUiConfig;

import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.network.FriendlyByteBuf;
import net.minecraft.server.MinecraftServer;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;

import com.sun.net.httpserver.HttpServer;
import io.netty.buffer.Unpooled;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.HashSet;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CopyOnWriteArrayList;

@PrefixGameTestTemplate(false)
@GameTestHolder(SkufAddon.MOD_ID)
public final class DmChatGameTest {

    private DmChatGameTest() {}

    @GameTest(batch = "observer_dm_chat", template = "empty_5x5", timeoutTicks = 120)
    public static void codecHistoryFetchAndPrivateVisionPrefix(GameTestHelper helper) {
        // 1. Packet codec round-trip for DmEntry
        DmChatNetwork.DmEntry orig = new DmChatNetwork.DmEntry(
                42L,
                true,
                true,
                1_797_508_524L,
                "первая строка\nвторая строка");
        FriendlyByteBuf buf = new FriendlyByteBuf(Unpooled.buffer());
        DmChatNetwork.DmEntry.write(orig, buf);
        DmChatNetwork.DmEntry decoded = DmChatNetwork.DmEntry.read(buf);
        if (!orig.equals(decoded)) {
            helper.fail("DmEntry codec round-trip mismatch: " + decoded);
            return;
        }

        // 2. Private vision prefix detection & extraction
        String cap = ServerVisionAssembler.DM_VISION_PREFIX + "зацени печку";
        if (!ServerVisionAssembler.isDmVisionCaption(cap) ||
                !"зацени печку".equals(ServerVisionAssembler.stripDmVisionPrefix(cap)) ||
                ServerVisionAssembler.isDmVisionCaption("обычный скрин")) {
            helper.fail("Unexpected DM_VISION_PREFIX handling");
            return;
        }

        // 3. HTTP GET /boga/dm/history parsing
        CopyOnWriteArrayList<String> queries = new CopyOnWriteArrayList<>();
        CopyOnWriteArrayList<ObserverHttpClient.DmHistoryPage> pages = new CopyOnWriteArrayList<>();
        HttpServer mock;
        try {
            mock = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        } catch (IOException e) {
            helper.fail("Failed to bind mock HTTP server: " + e);
            return;
        }
        mock.createContext("/boga/dm/history", ex -> {
            queries.add(ex.getRequestURI().getRawQuery());
            byte[] resp = ("{\"ok\":true,\"scope\":\"private:dev\",\"has_more\":true,\"oldest_id\":10," +
                    "\"messages\":[{\"id\":10,\"role\":\"user\",\"text\":\"секрет\",\"voice\":true,\"ts\":100.5}," +
                    "{\"id\":11,\"role\":\"assistant\",\"text\":\"понял\\nтихо\",\"voice\":false,\"ts\":102.0}]}")
                    .getBytes(StandardCharsets.UTF_8);
            ex.getResponseHeaders().add("Content-Type", "application/json; charset=utf-8");
            ex.sendResponseHeaders(200, resp.length);
            ex.getResponseBody().write(resp);
            ex.close();
        });
        mock.start();

        boolean prevEnabled = ObserverConfig.ENABLED.get();
        String prevUrl = ObserverConfig.BASE_URL.get();
        ObserverConfig.ENABLED.set(true);
        ObserverConfig.BASE_URL.set("http://127.0.0.1:" + mock.getAddress().getPort());

        MinecraftServer server = helper.getLevel().getServer();
        ObserverHttpClient.fetchDmHistoryPayload(server, "Dev", 100, 50L, page -> {
            if (page != null) {
                pages.add(page);
            }
        });

        helper.succeedWhen(() -> {
            if (pages.isEmpty()) {
                helper.fail("Waiting for GET /boga/dm/history callback");
                return;
            }
            mock.stop(0);
            ObserverConfig.ENABLED.set(prevEnabled);
            ObserverConfig.BASE_URL.set(prevUrl);

            if (queries.isEmpty() || !queries.get(0).contains("player=Dev") ||
                    !queries.get(0).contains("before_id=50")) {
                helper.fail("Unexpected /boga/dm/history query: " + queries);
                return;
            }
            ObserverHttpClient.DmHistoryPage p = pages.get(0);
            if (!p.hasMore() || p.oldestId() != 10L || p.entries().size() != 2) {
                helper.fail("Unexpected DmHistoryPage: " + p);
                return;
            }
            DmChatNetwork.DmEntry e0 = p.entries().get(0);
            DmChatNetwork.DmEntry e1 = p.entries().get(1);
            if (e0.fromBogA() || !e0.voice() || !"секрет".equals(e0.text()) ||
                    !e1.fromBogA() || e1.voice() || !"понял\nтихо".equals(e1.text())) {
                helper.fail("Unexpected parsed DmEntries: " + p.entries());
            }
        });
    }

    @GameTest(batch = "observer_dm_chat", template = "empty_5x5", timeoutTicks = 40)
    public static void syncPrefsThemeAndUiConfigRoundTrip(GameTestHelper helper) {
        // 1. SyncPrefs v3 packet round-trip (dmTtsEnabled + proactiveMode) + per-UUID server store
        DmChatNetwork.SyncPrefs orig = new DmChatNetwork.SyncPrefs(true, DmChatNetwork.PROACTIVE_QUIET);
        FriendlyByteBuf buf = new FriendlyByteBuf(Unpooled.buffer());
        DmChatNetwork.SyncPrefs.write(orig, buf);
        DmChatNetwork.SyncPrefs decoded = DmChatNetwork.SyncPrefs.read(buf);
        if (!decoded.dmTtsEnabled() || !DmChatNetwork.PROACTIVE_QUIET.equals(decoded.proactiveMode())) {
            helper.fail("SyncPrefs v3 codec round-trip failed");
            return;
        }
        UUID uuid = UUID.randomUUID();
        if (DmChatNetwork.isDmTtsEnabled(uuid) ||
                !DmChatNetwork.PROACTIVE_ON.equals(DmChatNetwork.getProactiveMode(uuid))) {
            helper.fail("DM TTS should default false and proactiveMode default 'on'");
            return;
        }
        DmChatNetwork.applyPrefs(uuid, decoded);
        if (!DmChatNetwork.isDmTtsEnabled(uuid) ||
                !DmChatNetwork.PROACTIVE_QUIET.equals(DmChatNetwork.getProactiveMode(uuid))) {
            helper.fail("applyPrefs did not update DM TTS and proactiveMode");
            return;
        }
        DmChatNetwork.applyPrefs(uuid, new DmChatNetwork.SyncPrefs(false, DmChatNetwork.PROACTIVE_OFF));
        if (DmChatNetwork.isDmTtsEnabled(uuid) ||
                !DmChatNetwork.PROACTIVE_OFF.equals(DmChatNetwork.getProactiveMode(uuid))) {
            helper.fail("applyPrefs(false, off) did not disable DM TTS / proactiveMode");
            return;
        }
        DmChatNetwork.setDmScreenOpen(uuid, true);
        if (!DmChatNetwork.isDmScreenOpen(uuid)) {
            helper.fail("Expected DM screen open tracking for UUID");
            return;
        }
        DmChatNetwork.setDmScreenOpen(uuid, false);

        // PushMessage proactive flag round-trip
        DmChatNetwork.PushMessage pOrig = new DmChatNetwork.PushMessage(
                new DmChatNetwork.DmEntry(7L, true, false, 123L, "че стоишь"),
                true,
                true);
        FriendlyByteBuf pBuf = new FriendlyByteBuf(Unpooled.buffer());
        pOrig.write(pBuf);
        DmChatNetwork.PushMessage pDec = DmChatNetwork.PushMessage.read(pBuf);
        if (!pDec.proactive() || !pDec.mirrorToChatIfClosed() || !"че стоишь".equals(pDec.entry().text())) {
            helper.fail("PushMessage proactive codec round-trip failed");
            return;
        }

        // 2. All 4 DmTheme presets + safe fallback
        Set<Integer> bgSet = new HashSet<>();
        for (String id : new String[] { "neon", "gt_terminal", "messenger", "vanilla" }) {
            DmTheme theme = DmTheme.byId(id);
            if (!id.equals(theme.id())) {
                helper.fail("Unexpected theme id lookup: " + theme.id());
                return;
            }
            bgSet.add(theme.panelBg());
        }
        if (bgSet.size() != 4 || DmTheme.byId("nonexistent") != DmTheme.NEON) {
            helper.fail("Theme presets must have 4 distinct backgrounds and fallback to NEON");
            return;
        }

        // 3. DmUiConfig JSON round-trip & bounds clamp
        try {
            Path tmpDir = Files.createTempDirectory("skuf_dm_ui_");
            Path cfgPath = tmpDir.resolve("dm-ui.json");
            DmUiConfig cfg = new DmUiConfig();
            if (!"neon".equals(cfg.themeId) || cfg.dmTtsEnabled || !"auto".equals(cfg.overlayMode) ||
                    cfg.overlayMaxMessages != 4 || !"on".equals(cfg.proactiveMode)) {
                helper.fail("Unexpected DmUiConfig defaults");
                return;
            }
            if (!"quiet".equals(cfg.cycleProactiveMode()) || !"off".equals(cfg.cycleProactiveMode()) ||
                    !"on".equals(cfg.cycleProactiveMode())) {
                helper.fail("Unexpected cycleProactiveMode sequence");
                return;
            }
            cfg.themeId = "gt_terminal";
            cfg.dmTtsEnabled = true;
            cfg.proactiveMode = "quiet";
            cfg.overlayMode = "always";
            cfg.windowW = 9999;
            cfg.windowH = 50;
            cfg.overlayW = 50;
            cfg.overlayH = 9999;
            cfg.overlayMaxMessages = 99;
            cfg.overlayOpacity = 0.05f;
            cfg.clamp(640, 360);
            cfg.saveTo(cfgPath);

            DmUiConfig loaded = DmUiConfig.loadFrom(cfgPath);
            if (!"gt_terminal".equals(loaded.themeId) || !loaded.dmTtsEnabled ||
                    !"quiet".equals(loaded.proactiveMode) ||
                    !"always".equals(loaded.overlayMode) ||
                    loaded.windowW != 624 || loaded.windowH != 210 ||
                    loaded.overlayW != 150 || loaded.overlayH != 344 ||
                    loaded.overlayMaxMessages != 8 || loaded.overlayOpacity < 0.24f) {
                helper.fail("Loaded/clamped DmUiConfig mismatch: w=" + loaded.windowW + " h=" + loaded.windowH);
                return;
            }
            Files.deleteIfExists(cfgPath);
            Files.deleteIfExists(tmpDir);
        } catch (Exception e) {
            helper.fail("DmUiConfig persistence threw: " + e);
            return;
        }
        // 4. HUD overlay bottom-anchor math: top when fits, anchored at viewBottom when overflows
        if (DmUiConfig.computeOverlayStartY(20, 120, 40) != 20 ||
                DmUiConfig.computeOverlayStartY(20, 120, 180) != -60) {
            helper.fail("Overlay bottom-anchor mismatch");
            return;
        }
        helper.succeed();
    }

    @GameTest(batch = "observer_dm_chat", template = "empty_5x5", timeoutTicks = 40)
    public static void statusLifecycleReadingThinkingTypingAndCodec(GameTestHelper helper) {
        DmChatNetwork.StatusUpdate orig = new DmChatNetwork.StatusUpdate(
                DmChatNetwork.STAGE_READING,
                625,
                "always",
                true);
        FriendlyByteBuf buf = new FriendlyByteBuf(Unpooled.buffer());
        orig.write(buf);
        DmChatNetwork.StatusUpdate decoded = DmChatNetwork.StatusUpdate.read(buf);
        if (decoded.stage() != DmChatNetwork.STAGE_READING ||
                decoded.readingDurationMs() != 625 ||
                !decoded.thinking() ||
                !"always".equals(decoded.micMode()) ||
                !decoded.inCall()) {
            helper.fail("StatusUpdate codec round-trip mismatch: " + decoded);
            return;
        }

        int shortRead = DmChatNetwork.computeReadingMs("че");
        int longRead = DmChatNetwork.computeReadingMs("очень длинный вопрос про грегтех буфер и провода на всю строку");
        if (shortRead < 400 || longRead > 900 || longRead <= shortRead) {
            helper.fail("Unexpected reading duration bounds: short=" + shortRead + " long=" + longRead);
            return;
        }

        long baseMs = 1_000_000L;
        long readingUntil = baseMs + 600L;
        if (DmChatNetwork.resolveStage(DmChatNetwork.STAGE_READING, readingUntil, baseMs + 200L) !=
                DmChatNetwork.STAGE_READING ||
                !"Бог А читает...".equals(DmChatNetwork.statusLabel(DmChatNetwork.STAGE_READING, 3))) {
            helper.fail("Expected STAGE_READING before reading timeout");
            return;
        }
        if (DmChatNetwork.resolveStage(DmChatNetwork.STAGE_READING, readingUntil, baseMs + 650L) !=
                DmChatNetwork.STAGE_THINKING ||
                !"Бог А думает..".equals(DmChatNetwork.statusLabel(DmChatNetwork.STAGE_THINKING, 2))) {
            helper.fail("Expected automatic promotion to STAGE_THINKING after reading window");
            return;
        }
        if (!"Бог А печатает...".equals(DmChatNetwork.statusLabel(DmChatNetwork.STAGE_TYPING, 3)) ||
                !DmChatNetwork.statusLabel(DmChatNetwork.STAGE_IDLE, 3).isEmpty()) {
            helper.fail("Unexpected TYPING or IDLE status label");
            return;
        }
        helper.succeed();
    }
}
