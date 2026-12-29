package com.arturgpt.skufaddon.phone;

import com.arturgpt.skufaddon.SkufAddon;
import com.arturgpt.skufaddon.observer.ObserverConfig;
import com.arturgpt.skufaddon.observer.VoicePcmCodec;
import com.arturgpt.skufaddon.reports.ReportLedger;

import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerPlayer;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import javax.annotation.Nullable;

/**
 * Async client posting recorded iPhone 13 voice reports to observer-service POST /voice/report.
 */
final class PhoneReportHttpClient {

    private static final HttpClient HTTP = HttpClient.newBuilder()
            .version(HttpClient.Version.HTTP_1_1)
            .connectTimeout(Duration.ofSeconds(5))
            .build();

    private PhoneReportHttpClient() {}

    static void submitAsync(MinecraftServer server, ServerPlayer reporter, byte[] pcm16kBytes) {
        if (server == null || reporter == null) {
            return;
        }
        if (!ObserverConfig.ENABLED.get()) {
            sendFallback(reporter, "");
            return;
        }
        if (pcm16kBytes == null || pcm16kBytes.length < 3_200) {
            sendFallback(reporter, "");
            return;
        }

        UUID reporterId = reporter.getUUID();
        String reporterName = reporter.getGameProfile().getName();
        Map<String, UUID> candidateIds = new LinkedHashMap<>();
        for (ServerPlayer online : server.getPlayerList().getPlayers()) {
            candidateIds.put(online.getGameProfile().getName(), online.getUUID());
        }
        ReportLedger ledger = ReportLedger.get(server);
        for (ReportLedger.PlayerRow row : ledger.roster()) {
            candidateIds.putIfAbsent(row.name(), row.id());
        }

        short[] pcm16kShorts = new short[pcm16kBytes.length / 2];
        java.nio.ByteBuffer.wrap(pcm16kBytes, 0, pcm16kShorts.length * 2)
                .order(java.nio.ByteOrder.LITTLE_ENDIAN)
                .asShortBuffer()
                .get(pcm16kShorts);
        byte[] wavBytes = VoicePcmCodec.encodeWav16k(pcm16kShorts);
        JsonObject payload = new JsonObject();
        payload.addProperty("player", reporterName);
        payload.addProperty("wav_b64", Base64.getEncoder().encodeToString(wavBytes));
        JsonArray cands = new JsonArray();
        List<String> candidateNames = new ArrayList<>(candidateIds.keySet());
        for (String name : candidateNames) {
            cands.add(name);
        }
        payload.add("candidates", cands);

        String baseUrl = ObserverConfig.BASE_URL.get().trim();
        while (baseUrl.endsWith("/")) {
            baseUrl = baseUrl.substring(0, baseUrl.length() - 1);
        }
        HttpRequest.Builder req = HttpRequest.newBuilder()
                .uri(URI.create(baseUrl + "/voice/report"))
                .timeout(Duration.ofSeconds(20))
                .header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString(payload.toString(), StandardCharsets.UTF_8));
        String apiKey = ObserverConfig.API_KEY.get();
        if (apiKey != null && !apiKey.isBlank()) {
            req.header("Authorization", "Bearer " + apiKey.trim());
        }

        HTTP.sendAsync(req.build(), HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8))
                .whenComplete((resp, err) -> server.execute(() -> {
                    ServerPlayer live = server.getPlayerList().getPlayer(reporterId);
                    if (live == null) {
                        return;
                    }
                    if (err != null || resp == null || resp.statusCode() < 200 || resp.statusCode() >= 300) {
                        SkufAddon.LOGGER.warn("[PhoneReport] /voice/report failed: {}",
                                err != null ? err.toString() : ("HTTP " + (resp != null ? resp.statusCode() : -1)));
                        sendFallback(live, "");
                        return;
                    }
                    handleResponse(live, resp.body(), candidateIds);
                }));
    }

    private static void handleResponse(ServerPlayer reporter, String rawBody, Map<String, UUID> candidateIds) {
        try {
            JsonObject obj = JsonParser.parseString(rawBody).getAsJsonObject();
            boolean ok = obj.has("ok") && obj.get("ok").getAsBoolean();
            String customReason = stringOrEmpty(obj, "custom_reason");
            int mask = obj.has("reasons_mask") && !obj.get("reasons_mask").isJsonNull() ?
                    obj.get("reasons_mask").getAsInt() : 0;
            boolean needsPicker = !ok || !obj.has("needs_picker") || obj.get("needs_picker").getAsBoolean();
            String targetName = stringOrEmpty(obj, "target_name");
            if (!ok) {
                sendFallback(reporter, customReason);
                return;
            }
            UUID targetId = resolveTargetUuid(targetName, candidateIds);
            if (targetId == null) {
                needsPicker = true;
            }
            String displayTarget = ReportLedger.isBogA(targetId) ? ReportLedger.BOG_A_NAME : targetName;
            PhoneNetwork.sendReportPreview(reporter, targetId, displayTarget, mask, customReason, needsPicker);
        } catch (Exception e) {
            SkufAddon.LOGGER.warn("[PhoneReport] Failed to parse /voice/report response: {}", e.toString());
            sendFallback(reporter, "");
        }
    }

    @Nullable
    private static UUID resolveTargetUuid(String targetName, Map<String, UUID> candidateIds) {
        if (targetName == null || targetName.isBlank()) {
            return null;
        }
        if (ReportLedger.BOG_A_NAME.equalsIgnoreCase(targetName.trim())) {
            return ReportLedger.BOG_A_ID;
        }
        for (Map.Entry<String, UUID> entry : candidateIds.entrySet()) {
            if (entry.getKey().equalsIgnoreCase(targetName.trim())) {
                return entry.getValue();
            }
        }
        return null;
    }

    private static String stringOrEmpty(JsonObject obj, String key) {
        JsonElement el = obj.get(key);
        if (el == null || el.isJsonNull()) {
            return "";
        }
        return el.getAsString();
    }

    private static void sendFallback(ServerPlayer reporter, String customReason) {
        PhoneNetwork.sendReportPreview(reporter, null, "", 0, customReason, true);
    }
}
