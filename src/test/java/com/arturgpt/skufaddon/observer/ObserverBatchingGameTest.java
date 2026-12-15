package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.sun.net.httpserver.HttpServer;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.atomic.AtomicInteger;

@PrefixGameTestTemplate(false)
@GameTestHolder(SkufAddon.MOD_ID)
public final class ObserverBatchingGameTest {

    private ObserverBatchingGameTest() {}

    /**
     * Verifies SKU-66 2.5s event batching window against a real local HTTP server:
     * two distinct game events fired in the same tick must arrive in ONE POST /events with 2 items.
     */
    @GameTest(batch = "observer_http", template = "empty_5x5", timeoutTicks = 400)
    public static void worldEventsBatchIntoSingleHttpRequest(GameTestHelper helper) {
        AtomicInteger requestCount = new AtomicInteger(0);
        AtomicInteger receivedEvents = new AtomicInteger(0);

        HttpServer mockServer;
        try {
            mockServer = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        } catch (IOException e) {
            helper.fail("Failed to bind local mock HTTP server: " + e);
            return;
        }

        mockServer.createContext("/events", exchange -> {
            byte[] bodyBytes = exchange.getRequestBody().readAllBytes();
            String body = new String(bodyBytes, StandardCharsets.UTF_8);
            try {
                JsonObject json = JsonParser.parseString(body).getAsJsonObject();
                if (json.has("events") && json.get("events").isJsonArray()) {
                    receivedEvents.addAndGet(json.getAsJsonArray("events").size());
                }
            } catch (Exception ignored) {}
            byte[] resp = "{\"comment\":null}".getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().add("Content-Type", "application/json");
            exchange.sendResponseHeaders(200, resp.length);
            exchange.getResponseBody().write(resp);
            exchange.close();
            requestCount.incrementAndGet();
        });
        mockServer.start();

        boolean prevEnabled = ObserverConfig.ENABLED.get();
        String prevUrl = ObserverConfig.BASE_URL.get();
        int port = mockServer.getAddress().getPort();

        ObserverHttpClient.clearPendingOnShutdown();
        ObserverHttpClient.setBatchWindowMsForTest(150L);
        ObserverConfig.ENABLED.set(true);
        ObserverConfig.BASE_URL.set("http://127.0.0.1:" + port);

        JsonObject reportPayload = new JsonObject();
        reportPayload.addProperty("reporter", "Dev");
        reportPayload.addProperty("target", "Arsen");
        ObserverHttpClient.sendWorldEvent(
                helper.getLevel().getServer(),
                null,
                "gametest_report",
                reportPayload,
                ObserverHttpClient.EventPriority.CRITICAL,
                helper.absolutePos(new net.minecraft.core.BlockPos(1, 1, 1)),
                helper.getLevel().dimension().location().toString());

        JsonObject deathPayload = new JsonObject();
        deathPayload.addProperty("cause", "lava");
        ObserverHttpClient.sendWorldEvent(
                helper.getLevel().getServer(),
                null,
                "gametest_death",
                deathPayload,
                ObserverHttpClient.EventPriority.CRITICAL,
                helper.absolutePos(new net.minecraft.core.BlockPos(1, 1, 1)),
                helper.getLevel().dimension().location().toString());

        helper.succeedWhen(() -> {
            if (requestCount.get() == 0) {
                helper.fail("Waiting for 150ms batch flush to mock /events server");
                return;
            }
            mockServer.stop(0);
            ObserverHttpClient.setBatchWindowMsForTest(0L);
            ObserverConfig.ENABLED.set(prevEnabled);
            ObserverConfig.BASE_URL.set(prevUrl);
            if (requestCount.get() != 1 || receivedEvents.get() != 2) {
                helper.fail("Expected 1 batched POST with 2 events, got requests=" +
                        requestCount.get() + " events=" + receivedEvents.get());
            }
        });
    }
}
