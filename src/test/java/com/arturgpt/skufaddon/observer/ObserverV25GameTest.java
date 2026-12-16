package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.server.MinecraftServer;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.sun.net.httpserver.HttpServer;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

@PrefixGameTestTemplate(false)
@GameTestHolder(SkufAddon.MOD_ID)
public final class ObserverV25GameTest {

    private ObserverV25GameTest() {}

    /**
     * Verifies Live Arthur v2.5 in-game /boga command end-to-end inside a real Forge server:
     * - /boga rate good -> POST /feedback {"rating":"good", ...}
     * - /boga rate bad че за кринж -> POST /feedback {"rating":"bad","ideal_rewrite":"че за кринж", ...}
     * - /boga status -> GET /boga/status
     * - /boga dream -> POST /boga/dream
     */
    @GameTest(batch = "observer_v25_cmd", template = "empty_5x5", timeoutTicks = 200)
    public static void bogaCommandHitsFeedbackStatusAndDreamEndpoints(GameTestHelper helper) {
        CopyOnWriteArrayList<JsonObject> feedbacks = new CopyOnWriteArrayList<>();
        AtomicInteger statusHits = new AtomicInteger(0);
        AtomicInteger dreamHits = new AtomicInteger(0);
        AtomicReference<String> moodSet = new AtomicReference<>(null);

        HttpServer mock;
        try {
            mock = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        } catch (IOException e) {
            helper.fail("Failed to bind mock HTTP server: " + e);
            return;
        }

        mock.createContext("/feedback", ex -> {
            String body = new String(ex.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
            try {
                feedbacks.add(JsonParser.parseString(body).getAsJsonObject());
            } catch (Exception ignored) {}
            byte[] resp = "{\"ok\":true,\"reply_id\":\"abc123\",\"rating\":\"ok\"}".getBytes(StandardCharsets.UTF_8);
            ex.getResponseHeaders().add("Content-Type", "application/json");
            ex.sendResponseHeaders(200, resp.length);
            ex.getResponseBody().write(resp);
            ex.close();
        });
        mock.createContext("/boga/status", ex -> {
            byte[] resp = "{\"ok\":true,\"mood\":{\"label\":\"Угар\"},\"t1_count\":2,\"t2_count\":1,\"dream_enabled\":true,\"dossiers\":[]}"
                    .getBytes(StandardCharsets.UTF_8);
            ex.getResponseHeaders().add("Content-Type", "application/json");
            ex.sendResponseHeaders(200, resp.length);
            ex.getResponseBody().write(resp);
            ex.close();
            statusHits.incrementAndGet();
        });
        mock.createContext("/boga/mood", ex -> {
            String body = new String(ex.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
            try {
                JsonObject obj = JsonParser.parseString(body).getAsJsonObject();
                if (obj.has("mood")) {
                    moodSet.set(obj.get("mood").getAsString());
                }
            } catch (Exception ignored) {}
            byte[] resp = "{\"ok\":true,\"mood\":{\"code\":\"pohui\",\"label\":\"Ваще похуй\"}}"
                    .getBytes(StandardCharsets.UTF_8);
            ex.getResponseHeaders().add("Content-Type", "application/json");
            ex.sendResponseHeaders(200, resp.length);
            ex.getResponseBody().write(resp);
            ex.close();
        });
        mock.createContext("/boga/dream", ex -> {
            ex.getRequestBody().readAllBytes();
            byte[] resp = "{\"ok\":true,\"dream_id\":\"dream_test_1\",\"promoted\":[\"база у болота\"],\"invalidated\":[{\"text\":\"старая база\",\"reason\":\"superseded\"}]}"
                    .getBytes(StandardCharsets.UTF_8);
            ex.getResponseHeaders().add("Content-Type", "application/json");
            ex.sendResponseHeaders(200, resp.length);
            ex.getResponseBody().write(resp);
            ex.close();
            dreamHits.incrementAndGet();
        });
        mock.start();

        boolean prevEnabled = ObserverConfig.ENABLED.get();
        String prevUrl = ObserverConfig.BASE_URL.get();
        ObserverConfig.ENABLED.set(true);
        ObserverConfig.BASE_URL.set("http://127.0.0.1:" + mock.getAddress().getPort());

        MinecraftServer server = helper.getLevel().getServer();
        var src = server.createCommandSourceStack();
        server.getCommands().performPrefixedCommand(src, "/boga rate good");
        server.getCommands().performPrefixedCommand(src, "/boga rate bad че за кринж");
        server.getCommands().performPrefixedCommand(src, "/boga status");
        server.getCommands().performPrefixedCommand(src, "/boga mood pohui");
        server.getCommands().performPrefixedCommand(src, "/boga dream");

        helper.succeedWhen(() -> {
            if (feedbacks.size() < 2 || statusHits.get() < 1 || dreamHits.get() < 1 || moodSet.get() == null) {
                helper.fail("Waiting for /boga async calls: fb=" + feedbacks.size() +
                        " status=" + statusHits.get() + " dream=" + dreamHits.get() + " mood=" + moodSet.get());
                return;
            }
            mock.stop(0);
            ObserverConfig.ENABLED.set(prevEnabled);
            ObserverConfig.BASE_URL.set(prevUrl);

            if (!"pohui".equals(moodSet.get())) {
                helper.fail("Expected /boga mood pohui, got: " + moodSet.get());
                return;
            }

            boolean sawGood = false;
            boolean sawBadRewrite = false;
            for (JsonObject fb : feedbacks) {
                String rating = fb.has("rating") ? fb.get("rating").getAsString() : "";
                if ("good".equals(rating)) {
                    sawGood = true;
                }
                if ("bad".equals(rating) && fb.has("ideal_rewrite") &&
                        "че за кринж".equals(fb.get("ideal_rewrite").getAsString())) {
                    sawBadRewrite = true;
                }
            }
            if (!sawGood || !sawBadRewrite) {
                helper.fail("Missing expected /feedback payloads: " + feedbacks);
            }
        });
    }
}
