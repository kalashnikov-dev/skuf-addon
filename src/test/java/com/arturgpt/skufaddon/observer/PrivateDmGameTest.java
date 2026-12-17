package com.arturgpt.skufaddon.observer;

import com.arturgpt.skufaddon.SkufAddon;

import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.server.MinecraftServer;
import net.minecraftforge.gametest.GameTestHolder;
import net.minecraftforge.gametest.PrefixGameTestTemplate;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.sun.net.httpserver.HttpServer;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.UUID;
import java.util.concurrent.CopyOnWriteArrayList;

@PrefixGameTestTemplate(false)
@GameTestHolder(SkufAddon.MOD_ID)
public final class PrivateDmGameTest {

    private PrivateDmGameTest() {}

    @GameTest(batch = "observer_private_dm", template = "empty_5x5", timeoutTicks = 160)
    public static void extractPrivateDmAndPayloadRouting(GameTestHelper helper) {
        if (!"привет бро".equals(ObserverEvents.extractPrivateDmMessage("@а привет бро")) ||
                !"где скуфит?".equals(ObserverEvents.extractPrivateDmMessage("  @А   где скуфит? ")) ||
                !"test dm".equals(ObserverEvents.extractPrivateDmMessage("@a test dm")) ||
                !"тихо подскажи".equals(ObserverEvents.extractPrivateDmMessage("@бога тихо подскажи"))) {
            helper.fail("Unexpected DM prefix extraction for valid private prefixes");
            return;
        }
        if (ObserverEvents.extractPrivateDmMessage("@а") != null ||
                ObserverEvents.extractPrivateDmMessage("@а   ") != null ||
                ObserverEvents.extractPrivateDmMessage("привет всем") != null ||
                ObserverEvents.extractPrivateDmMessage("напиши @а потом") != null) {
            helper.fail("Non-DM or empty DM messages must return null");
            return;
        }

        if (!"[ЛС ← Бог А] ответ в личку"
                .equals(ObserverHttpClient.formatPrivateLine("Бог А", "Бог А: ответ в личку"))) {
            helper.fail("Unexpected formatPrivateLine formatting");
            return;
        }

        CopyOnWriteArrayList<JsonObject> captured = new CopyOnWriteArrayList<>();
        HttpServer mock;
        try {
            mock = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        } catch (IOException e) {
            helper.fail("Failed to bind mock HTTP server: " + e);
            return;
        }
        mock.createContext("/events", ex -> {
            String body = new String(ex.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
            try {
                captured.add(JsonParser.parseString(body).getAsJsonObject());
            } catch (Exception ignored) {}
            byte[] resp = "{\"comment\":\"тихо понял\",\"private\":true,\"recipient\":\"Dev\"}"
                    .getBytes(StandardCharsets.UTF_8);
            ex.getResponseHeaders().add("Content-Type", "application/json");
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
        ObserverHttpClient.sendPrivateChatEventPayload(
                server,
                "Dev",
                UUID.randomUUID(),
                "спрятал алмазы под дубом",
                null);

        helper.succeedWhen(() -> {
            if (captured.isEmpty()) {
                helper.fail("Waiting for private DM POST /events");
                return;
            }
            mock.stop(0);
            ObserverConfig.ENABLED.set(prevEnabled);
            ObserverConfig.BASE_URL.set(prevUrl);

            JsonObject req = captured.get(0);
            JsonArray events = req.getAsJsonArray("events");
            if (events == null || events.isEmpty()) {
                helper.fail("Missing events array: " + req);
                return;
            }
            JsonObject ev = events.get(0).getAsJsonObject();
            JsonObject payload = ev.getAsJsonObject("payload");
            if (!"chat".equals(ev.get("type").getAsString()) ||
                    !payload.get("private").getAsBoolean() ||
                    !"Dev".equals(payload.get("recipient").getAsString()) ||
                    !"спрятал алмазы под дубом".equals(payload.get("message").getAsString())) {
                helper.fail("Unexpected private DM payload: " + ev);
            }
        });
    }

    @GameTest(batch = "observer_private_dm", template = "empty_5x5", timeoutTicks = 160)
    public static void eventsStreamHandlesNdjsonAndFallsBackOn404(GameTestHelper helper) {
        CopyOnWriteArrayList<String> paths = new CopyOnWriteArrayList<>();
        HttpServer mock;
        try {
            mock = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        } catch (IOException e) {
            helper.fail("Failed to bind mock HTTP server: " + e);
            return;
        }
        mock.createContext("/events/stream", ex -> {
            ex.getRequestBody().readAllBytes();
            paths.add("/events/stream");
            byte[] err = "not found".getBytes(StandardCharsets.UTF_8);
            ex.sendResponseHeaders(404, err.length);
            ex.getResponseBody().write(err);
            ex.close();
        });
        mock.createContext("/events", ex -> {
            ex.getRequestBody().readAllBytes();
            paths.add("/events");
            byte[] resp = "{\"comment\":\"фоллбэк сработал\"}".getBytes(StandardCharsets.UTF_8);
            ex.getResponseHeaders().add("Content-Type", "application/json");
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
        ObserverHttpClient.sendPrivateChatEventPayload(
                server,
                "Dev",
                UUID.randomUUID(),
                "почему станок не работает?",
                null);

        helper.succeedWhen(() -> {
            if (paths.size() < 2) {
                helper.fail("Waiting for /events/stream then 404 fallback /events, got: " + paths);
                return;
            }
            mock.stop(0);
            ObserverConfig.ENABLED.set(prevEnabled);
            ObserverConfig.BASE_URL.set(prevUrl);

            if (!"/events/stream".equals(paths.get(0)) || !"/events".equals(paths.get(1))) {
                helper.fail("Expected [/events/stream, /events], got: " + paths);
                return;
            }
            java.util.List<String> dispatched = new java.util.ArrayList<>();
            ObserverHttpClient.consumeEventsStreamLines(
                    java.util.stream.Stream.of(
                            "{\"type\":\"interjection\",\"comment\":\"ща гляну\",\"private\":false}",
                            "{\"type\":\"result\",\"comment\":\"зеленый выход проверь\",\"private\":false}"),
                    (text, isInterjection, rawLine) -> dispatched.add(
                            (isInterjection ? "INT:" : "RES:") + text));
            if (dispatched.size() != 2 ||
                    !"INT:ща гляну".equals(dispatched.get(0)) ||
                    !"RES:зеленый выход проверь".equals(dispatched.get(1))) {
                helper.fail("Unexpected NDJSON stream dispatch: " + dispatched);
            }
        });
    }
}
