package com.arturgpt.skufaddon.devbridge;

import com.arturgpt.skufaddon.SkufAddon;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;

import java.io.IOException;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.Executors;

/**
 * Localhost-only HTTP router for {@link ClientDevBridge}.
 * Binds strictly to 127.0.0.1 and enforces singleplayer/localhost guard on write operations.
 */
final class DevBridgeHttpServer {

    private static volatile HttpServer server;
    private static volatile int activePort = -1;

    private DevBridgeHttpServer() {}

    static boolean isRunning() {
        return server != null;
    }

    static synchronized void start(int port) {
        stop();
        try {
            HttpServer http = HttpServer.create(new InetSocketAddress("127.0.0.1", port), 0);
            http.createContext("/health", ex -> handleGet(ex, () -> {
                JsonObject res = new JsonObject();
                res.addProperty("status", "ok");
                res.addProperty("bridge", "skufaddon-devbridge");
                res.addProperty("port", activePort);
                return res;
            }));
            http.createContext("/state", ex -> handleGet(ex, ClientDevBridge::getState));
            http.createContext("/screen", ex -> handleGet(ex, ClientDevBridge::getScreen));
            http.createContext("/click", ex -> handlePostWrite(ex, body -> {
                Integer id = body.has("id") && !body.get("id").isJsonNull() ? body.get("id").getAsInt() : null;
                Double x = body.has("x") && !body.get("x").isJsonNull() ? body.get("x").getAsDouble() : null;
                Double y = body.has("y") && !body.get("y").isJsonNull() ? body.get("y").getAsDouble() : null;
                int button = body.has("button") ? body.get("button").getAsInt() : 0;
                return ClientDevBridge.click(id, x, y, button);
            }));
            http.createContext("/key", ex -> handlePostWrite(ex, body -> {
                String key = body.has("key") ? body.get("key").getAsString() : "";
                return ClientDevBridge.pressKey(key);
            }));
            http.createContext("/text", ex -> handlePostWrite(ex, body -> {
                int id = body.has("id") ? body.get("id").getAsInt() : -1;
                String text = body.has("text") ? body.get("text").getAsString() : "";
                return ClientDevBridge.setText(id, text);
            }));
            http.createContext("/chat", ex -> handlePostWrite(ex, body -> {
                String msg = body.has("message") ? body.get("message").getAsString() : "";
                return ClientDevBridge.sendChat(msg);
            }));
            http.createContext("/join_world", ex -> handlePostWrite(ex, body -> {
                String world = body.has("world") ? body.get("world").getAsString() : "";
                return ClientDevBridge.joinWorld(world);
            }));
            http.createContext("/join_server", ex -> handlePostWrite(ex, body -> {
                String host = body.has("host") && !body.get("host").isJsonNull() ? body.get("host").getAsString() :
                        "127.0.0.1";
                int targetPort = body.has("port") && !body.get("port").isJsonNull() ? body.get("port").getAsInt() :
                        25565;
                return ClientDevBridge.joinServer(host, targetPort);
            }));
            http.createContext("/dm_state", ex -> handleGet(ex, ClientDevBridge::getDmState));
            http.createContext("/screenshot", ex -> handlePost(ex, false, body -> {
                String label = body.has("name") ? body.get("name").getAsString() : "";
                return ClientDevBridge.takeScreenshot(label);
            }));
            http.createContext("/voice_status", ex -> handleGet(ex, ClientDevBridge::getVoiceStatus));
            http.createContext("/voice_clips", ex -> handleGet(ex, () -> {
                int since = parseIntQueryParam(ex.getRequestURI().getRawQuery(), "since", 0);
                return ClientDevBridge.getVoiceClips(since);
            }));
            http.createContext("/voice_clips/clear",
                    ex -> handlePost(ex, false, body -> ClientDevBridge.clearVoiceClips()));
            http.createContext("/record_start", ex -> handlePost(ex, false, ClientDevBridge::recordStart));
            http.createContext("/record_stop", ex -> handlePost(ex, false, body -> ClientDevBridge.recordStop()));
            http.createContext("/record_status", ex -> handleGet(ex, ClientDevBridge::recordStatus));
            http.createContext("/voice_tone", ex -> handlePostWrite(ex, body -> ClientDevBridge.playVoiceTone()));
            http.createContext("/voice_wav", ex -> handlePostWrite(ex, body -> {
                String wavPath = body.has("wav_path") ? body.get("wav_path").getAsString() : "";
                boolean whispering = body.has("whispering") && !body.get("whispering").isJsonNull() &&
                        body.get("whispering").getAsBoolean();
                String micMode = body.has("mic_mode") && !body.get("mic_mode").isJsonNull() ?
                        body.get("mic_mode").getAsString() : "wake";
                return ClientDevBridge.injectVoiceWav(wavPath, whispering, micMode);
            }));
            http.createContext("/call_wav", ex -> handlePostWrite(ex, body -> {
                String wavPath = body.has("wav_path") ? body.get("wav_path").getAsString() : "";
                return ClientDevBridge.injectCallWav(wavPath);
            }));
            http.createContext("/use_item", ex -> handlePostWrite(ex, body -> {
                boolean shift = body.has("shift") && !body.get("shift").isJsonNull() &&
                        body.get("shift").getAsBoolean();
                boolean release = body.has("release") && !body.get("release").isJsonNull() &&
                        body.get("release").getAsBoolean();
                return ClientDevBridge.useHeldItem(shift, release);
            }));
            http.createContext("/phone_state", ex -> handleGet(ex, ClientDevBridge::getPhoneState));
            http.createContext("/phone_inject_pcm", ex -> handlePostWrite(ex, body -> {
                String wavPath = body.has("wav_path") ? body.get("wav_path").getAsString() : "";
                String playerName = body.has("player") && !body.get("player").isJsonNull() ?
                        body.get("player").getAsString() : "";
                return ClientDevBridge.injectPhonePcm(wavPath, playerName);
            }));

            http.setExecutor(Executors.newCachedThreadPool(r -> {
                Thread t = new Thread(r, "skuf-client-devbridge");
                t.setDaemon(true);
                return t;
            }));
            http.start();
            server = http;
            activePort = http.getAddress().getPort();
            SkufAddon.LOGGER.info("[DevBridge] client HTTP listening on http://127.0.0.1:{}", activePort);
        } catch (IOException e) {
            SkufAddon.LOGGER.error("[DevBridge] failed to start on 127.0.0.1:{}: {}", port, e.toString());
        }
    }

    static synchronized void stop() {
        HttpServer http = server;
        server = null;
        activePort = -1;
        if (http != null) {
            http.stop(0);
            SkufAddon.LOGGER.info("[DevBridge] client HTTP stopped");
        }
    }

    @FunctionalInterface
    private interface GetHandler {

        JsonObject handle() throws Exception;
    }

    @FunctionalInterface
    private interface PostHandler {

        JsonObject handle(JsonObject body) throws Exception;
    }

    private static void handleGet(HttpExchange ex, GetHandler handler) throws IOException {
        if (!"GET".equalsIgnoreCase(ex.getRequestMethod())) {
            sendJson(ex, 405, errorObj("Use GET"));
            return;
        }
        try {
            sendJson(ex, 200, handler.handle());
        } catch (Throwable t) {
            sendJson(ex, 500, errorObj(t.getClass().getSimpleName() + ": " + t.getMessage()));
        }
    }

    private static void handlePostWrite(HttpExchange ex, PostHandler handler) throws IOException {
        handlePost(ex, true, handler);
    }

    private static void handlePost(HttpExchange ex, boolean requireWriteGuard, PostHandler handler) throws IOException {
        if (!"POST".equalsIgnoreCase(ex.getRequestMethod())) {
            sendJson(ex, 405, errorObj("Use POST"));
            return;
        }
        try {
            if (requireWriteGuard && !ClientDevBridge.isWriteAllowed()) {
                sendJson(ex, 403, errorObj("DevBridge write ops are blocked on remote multiplayer servers"));
                return;
            }
            String raw = new String(ex.getRequestBody().readAllBytes(), StandardCharsets.UTF_8).trim();
            JsonObject body = raw.isEmpty() ? new JsonObject() : JsonParser.parseString(raw).getAsJsonObject();
            sendJson(ex, 200, handler.handle(body));
        } catch (Throwable t) {
            sendJson(ex, 500, errorObj(t.getClass().getSimpleName() + ": " + t.getMessage()));
        }
    }

    private static int parseIntQueryParam(String rawQuery, String key, int defaultValue) {
        if (rawQuery == null || rawQuery.isBlank() || key == null || key.isBlank()) {
            return defaultValue;
        }
        String prefix = key + "=";
        for (String part : rawQuery.split("&")) {
            if (part.startsWith(prefix)) {
                try {
                    return Integer.parseInt(part.substring(prefix.length()).trim());
                } catch (NumberFormatException ignored) {
                    return defaultValue;
                }
            }
        }
        return defaultValue;
    }

    private static JsonObject errorObj(String msg) {
        JsonObject o = new JsonObject();
        o.addProperty("ok", false);
        o.addProperty("error", msg);
        return o;
    }

    private static void sendJson(HttpExchange ex, int status, JsonObject obj) throws IOException {
        byte[] bytes = obj.toString().getBytes(StandardCharsets.UTF_8);
        ex.getResponseHeaders().add("Content-Type", "application/json; charset=utf-8");
        ex.sendResponseHeaders(status, bytes.length);
        try (OutputStream os = ex.getResponseBody()) {
            os.write(bytes);
        }
    }
}
