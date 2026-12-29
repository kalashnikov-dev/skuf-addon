from __future__ import annotations

import asyncio
import base64
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.voice_live import LiveVoiceService, prepare_spoken_text


def test_prepare_spoken_text_normalizes_slang_and_strips_emojis() -> None:
    raw = "арсен ска\nкабеля спалил / (опять) 😂👍"
    cleaned = prepare_spoken_text(raw)
    assert "сука" in cleaned
    assert "ска" not in cleaned.split()
    assert "/" not in cleaned
    assert "😂" not in cleaned
    assert len(cleaned) <= 220

    long_text = " ".join(["слово"] * 80)
    truncated = prepare_spoken_text(long_text, max_chars=50)
    assert len(truncated) <= 50


def test_prepare_spoken_text_preserves_nine_line_reply_and_clips_at_320() -> None:
    nine_lines = "\n".join(
        [
            "ты че додик стоишь тут",
            "опять смотришь на это поле",
            "я уже все видел вчера",
            "забор кривой стоит слева",
            "печка холодная без угля",
            "кабель кинул как попало",
            "сундук пустой вообще стоит",
            "руду копай иди быстрее",
            "перед тобой коровы куры овцы",
        ]
    )
    assert len(nine_lines) > 220
    cleaned = prepare_spoken_text(nine_lines)
    assert "перед тобой коровы куры овцы" in cleaned
    assert len(cleaned) <= 320

    over_320 = " ".join(["слово"] * 70)
    clipped = prepare_spoken_text(over_320)
    assert len(clipped) <= 320
    assert clipped.endswith("слово")


def test_voice_for_mood_mapping() -> None:
    assert LiveVoiceService.voice_for_mood("ugar") == "Orus"
    assert LiveVoiceService.voice_for_mood("pot") == "Fenrir"
    assert LiveVoiceService.voice_for_mood("no_sweat") == "Fenrir"
    assert LiveVoiceService.voice_for_mood("pohui") == "Fenrir"
    assert LiveVoiceService.voice_for_mood("unknown") == "Fenrir"


def test_live_voice_fallback_chain_and_cooldown() -> None:
    calls: list[tuple[str, str]] = []
    valid_pcm = b"\x01\x02" * 2400  # 4800 bytes (> MIN_AUDIO_BYTES)

    class FakeSession:
        def __init__(self, model: str) -> None:
            self.model = model

        async def __aenter__(self) -> FakeSession:
            return self

        async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            return None

        async def send_realtime_input(self, *, text: str) -> None:
            if self.model == "m-error":
                raise RuntimeError("429 quota exceeded")

        async def receive(self):
            if self.model == "m-empty":
                yield SimpleNamespace(server_content=SimpleNamespace(model_turn=None, turn_complete=True))
                return
            yield SimpleNamespace(
                server_content=SimpleNamespace(
                    model_turn=SimpleNamespace(parts=[SimpleNamespace(inline_data=SimpleNamespace(data=valid_pcm))]),
                    turn_complete=True,
                )
            )

    class FakeClient:
        def __init__(self) -> None:
            self.aio = SimpleNamespace(
                live=SimpleNamespace(
                    connect=lambda *, model, config: (
                        calls.append((model, config.speech_config.voice_config.prebuilt_voice_config.voice_name))
                        or FakeSession(model)
                    )
                )
            )

    svc = LiveVoiceService(
        api_key="test-key",
        enabled=True,
        models=("m-error", "m-empty", "m-ok"),
        cooldown_sec=30.0,
        client_factory=lambda _k: FakeClient(),
    )

    res1 = asyncio.run(svc.synthesize("ахах, кабель сгорел", mood_code="ugar", mood_label="Угар"))
    assert res1.error is None
    assert res1.model == "m-ok"
    assert res1.voice == "Orus"
    assert res1.pcm == valid_pcm
    assert [c[0] for c in calls] == ["m-error", "m-empty", "m-ok"]

    # Next call puts m-ok ahead of cooled models without retrying m-error/m-empty first.
    calls.clear()
    res2 = asyncio.run(svc.synthesize("проверка", mood_code="pot", mood_label="Пот"))
    assert res2.model == "m-ok"
    assert res2.voice == "Fenrir"
    assert calls == [("m-ok", "Fenrir")]


def test_fastapi_voice_endpoints_and_fail_open_events(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_ROUTES", "kilo:nvidia/nemotron-3.5-super-vl:free")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.setenv("AUTO_FACT_EXTRACTION", "false")
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)
    monkeypatch.setenv("VOICE_ENABLED", "false")

    from app import main as main_mod
    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings

    get_rag_settings.cache_clear()
    get_pipeline.cache_clear()

    sample_pcm = b"\x10\x20" * 1200

    class MockClient:
        def __init__(self, fail: bool = False) -> None:
            self.fail = fail
            self.aio = SimpleNamespace(live=SimpleNamespace(connect=self._connect))

        def _connect(self, *, model: str, config: Any):
            fail = self.fail

            class _Sess:
                async def __aenter__(self) -> _Sess:
                    return self

                async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
                    return None

                async def send_realtime_input(self, *, text: str) -> None:
                    if fail:
                        raise RuntimeError("boom")

                async def receive(self):
                    yield SimpleNamespace(
                        server_content=SimpleNamespace(
                            model_turn=SimpleNamespace(
                                parts=[SimpleNamespace(inline_data=SimpleNamespace(data=sample_pcm))]
                            ),
                            turn_complete=True,
                        )
                    )

            return _Sess()

    with TestClient(app) as client:
        assert main_mod.bog_arthur is not None
        monkeypatch.setattr(
            main_mod.bog_arthur.router,
            "call_route",
            lambda route, messages, **kwargs: SimpleNamespace(
                content="норм кабель спалил",
                route_key=route.key,
                provider=route.provider,
                model_used=route.key,
                latency_ms=20,
            ),
        )
        main_mod.live_voice = LiveVoiceService(
            api_key="test-key",
            enabled=True,
            models=("gemini-4-live",),
            client_factory=lambda _k: MockClient(fail=False),
        )

        # 1. /events attaches PCM base64
        ev_resp = client.post(
            "/events",
            json={
                "online_players": ["Костян"],
                "events": [
                    {
                        "event_id": "v1",
                        "timestamp": 1.0,
                        "player": "Костян",
                        "type": "chat",
                        "payload": {"message": "бог а привет"},
                    }
                ],
            },
        )
        assert ev_resp.status_code == 200
        body = ev_resp.json()
        assert body["comment"] == "норм кабель спалил"
        assert base64.b64decode(body["audio_pcm_b64"]) == sample_pcm
        assert body["audio_sample_rate"] == 24000
        assert body["voice_name"] in {"Orus", "Fenrir"}

        # 2. /boga/voice/test returns PCM even if runtime toggle is turned off
        tog_resp = client.post("/boga/voice", json={"enabled": False})
        assert tog_resp.status_code == 200
        assert tog_resp.json()["voice"]["active"] is False

        test_resp = client.post("/boga/voice/test", json={"text": "проверка", "mood": "pot"})
        assert test_resp.status_code == 200
        tb = test_resp.json()
        assert tb["ok"] is True
        assert tb["voice_name"] == "Fenrir"
        assert base64.b64decode(tb["audio_pcm_b64"]) == sample_pcm

        # 3. Fail-open: /events still returns comment if voice fails
        main_mod.live_voice = LiveVoiceService(
            api_key="test-key",
            enabled=True,
            models=("gemini-4-live",),
            client_factory=lambda _k: MockClient(fail=True),
        )
        ev_resp2 = client.post(
            "/events",
            json={
                "online_players": ["Костян"],
                "events": [
                    {
                        "event_id": "v2",
                        "timestamp": 2.0,
                        "player": "Костян",
                        "type": "chat",
                        "payload": {"message": "бог а ещё тут?"},
                    }
                ],
            },
        )
        assert ev_resp2.status_code == 200
        b2 = ev_resp2.json()
        assert b2["comment"] == "норм кабель спалил"
        assert b2["audio_pcm_b64"] is None

    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()


def test_live_voice_respects_total_budget_cap() -> None:
    attempted: list[str] = []

    class HangingSession:
        async def __aenter__(self) -> HangingSession:
            return self

        async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            return None

        async def send_realtime_input(self, *, text: str) -> None:
            await asyncio.sleep(1.0)

        async def receive(self):
            if False:
                yield None

    class HangingClient:
        def __init__(self) -> None:
            self.aio = SimpleNamespace(
                live=SimpleNamespace(
                    connect=lambda *, model, config: attempted.append(model) or HangingSession()
                )
            )

    svc = LiveVoiceService(
        api_key="test-key",
        enabled=True,
        models=("m1", "m2", "m3", "m4"),
        timeout_sec=0.15,
        total_budget_sec=0.22,
        client_factory=lambda _k: HangingClient(),
    )

    res = asyncio.run(svc.synthesize("проверка", mood_code="ugar", mood_label="Угар"))
    assert res.pcm == b""
    assert res.latency_ms < 500
    assert 1 <= len(attempted) < 4
    assert "budget_exhausted" in (res.error or "")


def test_clause_buffer_and_live_ws_synthesize_stream_fallback() -> None:
    from app.voice_live import ClauseBuffer

    cb = ClauseBuffer(min_chars=18, max_chars=50)
    assert cb.push("алло\n") == []  # below min_chars
    out = cb.push("что там с кабелем?\nдальше копай")
    assert out == ["алло\nчто там с кабелем?"]
    assert cb.flush() == "дальше копай"

    ws_c1 = b"\x0a\x0b" * 900
    ws_c2 = b"\x0c\x0d" * 900
    calls: list[str] = []

    class FakeWsSess:
        def __init__(self, model: str) -> None:
            self.model = model

        async def __aenter__(self) -> FakeWsSess:
            return self

        async def __aexit__(self, *a: Any) -> None:
            return None

        async def send_realtime_input(self, *, text: str) -> None:
            if self.model == "m-fail":
                raise RuntimeError("transient 503")

        async def receive(self):
            yield SimpleNamespace(
                server_content=SimpleNamespace(
                    model_turn=SimpleNamespace(parts=[SimpleNamespace(inline_data=SimpleNamespace(data=ws_c1))]),
                    turn_complete=False,
                )
            )
            yield SimpleNamespace(
                server_content=SimpleNamespace(
                    model_turn=SimpleNamespace(parts=[SimpleNamespace(inline_data=SimpleNamespace(data=ws_c2))]),
                    turn_complete=True,
                )
            )

    class FakeWsCli:
        def __init__(self) -> None:
            self.aio = SimpleNamespace(
                live=SimpleNamespace(connect=lambda *, model, config: calls.append(model) or FakeWsSess(model))
            )

    ws_svc = LiveVoiceService(
        api_key="test-key",
        enabled=True,
        models=("m-fail", "gemini-4-live"),
        client_factory=lambda _k: FakeWsCli(),
    )

    async def _collect_ws():
        return [item async for item in ws_svc.synthesize_stream("норм тема братан", mood_code="ugar")]

    ws_chunks = asyncio.run(_collect_ws())
    assert calls == ["m-fail", "gemini-4-live"]
    assert [c[0] for c in ws_chunks] == [ws_c1, ws_c2]
    assert ws_chunks[0][1] == "gemini-4-live"
    assert ws_chunks[0][2] == "Orus"
    assert ws_chunks[0][3] == 24000
    assert ws_svc.total_ok == 1


def test_preconnect_reuses_live_session_and_falls_back_on_error() -> None:
    ws_c1 = b"\x0e\x0f" * 900
    connect_calls: list[str] = []
    fail_first = {"flag": False}

    class FakeWsSess:
        def __init__(self, model: str) -> None:
            self.model = model
            self.exited = False

        async def __aenter__(self) -> FakeWsSess:
            return self

        async def __aexit__(self, *a: Any) -> None:
            self.exited = True

        async def send_realtime_input(self, *, text: str) -> None:
            if fail_first["flag"] and self.model == "gemini-4-live":
                raise RuntimeError("preconnected session dropped")

        async def receive(self):
            yield SimpleNamespace(
                server_content=SimpleNamespace(
                    model_turn=SimpleNamespace(parts=[SimpleNamespace(inline_data=SimpleNamespace(data=ws_c1))]),
                    turn_complete=True,
                )
            )

    class FakeWsCli:
        def __init__(self) -> None:
            self.aio = SimpleNamespace(
                live=SimpleNamespace(connect=lambda *, model, config: connect_calls.append(model) or FakeWsSess(model))
            )

    svc = LiveVoiceService(
        api_key="test-key",
        enabled=True,
        models=("gemini-4-live", "gemini-3.8-live"),
        client_factory=lambda _k: FakeWsCli(),
    )

    async def _run():
        # 1. Preconnect opens once, synthesize_stream reuses it without calling live.connect again
        pre = await svc.preconnect(mood_code="ugar", mood_label="Угар")
        assert pre is not None
        assert connect_calls == ["gemini-4-live"]
        chunks = [c async for c in svc.synthesize_stream("норм", mood_code="ugar", preconnected=pre)]
        assert connect_calls == ["gemini-4-live"]
        assert pre.closed is True
        assert [c[0] for c in chunks] == [ws_c1]

        # 2. Failed preconnected session closes and seamlessly falls back to gemini-3.8-live
        connect_calls.clear()
        fail_first["flag"] = True
        pre2 = await svc.preconnect(mood_code="pot", mood_label="Пот")
        assert pre2 is not None
        chunks2 = [c async for c in svc.synthesize_stream("норм", mood_code="pot", preconnected=pre2)]
        assert pre2.closed is True
        assert connect_calls == ["gemini-4-live", "gemini-3.8-live"]
        assert chunks2[0][1] == "gemini-3.8-live"

    asyncio.run(_run())


def test_live_voice_builds_per_model_config_minimal_thinking_for_gemini4_only() -> None:
    from google.genai import types

    seen_configs: list[tuple[str, Any]] = []
    sent_texts: list[tuple[str, str]] = []
    valid_pcm = b"\x01\x02" * 2400

    class FakeSession:
        def __init__(self, model: str) -> None:
            self.model = model

        async def __aenter__(self) -> FakeSession:
            return self

        async def __aexit__(self, *a: Any) -> None:
            return None

        async def send_realtime_input(self, *, text: str) -> None:
            sent_texts.append((self.model, text))
            if self.model == "gemini-4-live":
                raise RuntimeError("transient 503")

        async def receive(self):
            yield SimpleNamespace(
                server_content=SimpleNamespace(
                    model_turn=SimpleNamespace(parts=[SimpleNamespace(inline_data=SimpleNamespace(data=valid_pcm))]),
                    turn_complete=True,
                )
            )

    class FakeClient:
        def __init__(self) -> None:
            self.aio = SimpleNamespace(
                live=SimpleNamespace(
                    connect=lambda *, model, config: seen_configs.append((model, config)) or FakeSession(model)
                )
            )

    svc = LiveVoiceService(
        api_key="test-key",
        enabled=True,
        models=("gemini-4-live", "gemini-3.8-live"),
        client_factory=lambda _k: FakeClient(),
    )
    res = asyncio.run(svc.synthesize("тут", mood_code="ugar", mood_label="Угар"))
    assert res.error is None
    assert res.model == "gemini-3.8-live"
    assert [m for m, _ in seen_configs] == ["gemini-4-live", "gemini-3.8-live"]

    cfg_g4 = seen_configs[0][1]
    assert cfg_g4.temperature == 0.0
    assert cfg_g4.thinking_config is not None
    assert cfg_g4.thinking_config.thinking_level == types.ThinkingLevel.MINIMAL
    sys_parts_g4 = getattr(getattr(cfg_g4, "system_instruction", None), "parts", [])
    sys_text_g4 = "".join(getattr(p, "text", "") or "" for p in sys_parts_g4).lower()
    assert "дословно" in sys_text_g4
    assert "22-летний пацан артур в discord" not in sys_text_g4

    cfg_g38 = seen_configs[1][1]
    assert cfg_g38.temperature == 0.0
    assert getattr(cfg_g38, "thinking_config", None) is None

    assert sent_texts == [
        ("gemini-4-live", "Произнеси дословно: тут."),
        ("gemini-3.8-live", "Произнеси дословно: тут."),
    ]


def test_live_voice_tts_uses_verbatim_prompt_and_realtime_input() -> None:
    cfg = LiveVoiceService._build_live_config(model="gemini-4-live", voice="Orus", mood_label="Угар")
    assert getattr(cfg, "temperature", None) == 0.0
    sys_parts = getattr(getattr(cfg, "system_instruction", None), "parts", [])
    sys_text = "".join(getattr(p, "text", "") or "" for p in sys_parts).lower()
    assert "дословно" in sys_text
    assert "22-летний пацан артур в discord" not in sys_text
    assert "без единого лишнего слова" in sys_text

    sent_inputs: list[str] = []
    pcm = b"\x01\x02" * 900

    class RealtimeSess:
        async def send_realtime_input(self, *, text: str) -> None:
            sent_inputs.append(text)

        async def receive(self):
            yield SimpleNamespace(
                server_content=SimpleNamespace(
                    model_turn=SimpleNamespace(parts=[SimpleNamespace(inline_data=SimpleNamespace(data=pcm))]),
                    turn_complete=True,
                )
            )

    async def _collect():
        c1 = [c async for c in LiveVoiceService._stream_open_session_pcm(RealtimeSess(), spoken="ты один там")]
        c2 = [c async for c in LiveVoiceService._stream_open_session_pcm(RealtimeSess(), spoken="сервер пустой!")]
        return c1, c2

    got1, got2 = asyncio.run(_collect())
    assert got1 == [pcm] and got2 == [pcm]
    assert sent_inputs == ["Произнеси дословно: ты один там.", "Произнеси дословно: сервер пустой!"]


def test_live_voice_streams_long_audio_beyond_10s_and_beyond_chunk_timeout() -> None:
    chunk = b"\x05\x06" * 25_000  # 50_000 bytes per chunk

    class LongSession:
        async def __aenter__(self) -> LongSession:
            return self

        async def __aexit__(self, *a: Any) -> None:
            return None

        async def send_realtime_input(self, *, text: str) -> None:
            return None

        async def receive(self):
            for i in range(12):  # 600_000 bytes = 12.5s @ 24kHz mono PCM16 (> old 480_000 cap)
                await asyncio.sleep(0.04)  # 0.48s total > timeout_sec=0.15
                yield SimpleNamespace(
                    server_content=SimpleNamespace(
                        model_turn=SimpleNamespace(parts=[SimpleNamespace(inline_data=SimpleNamespace(data=chunk))]),
                        turn_complete=(i == 11),
                    )
                )

    class LongClient:
        def __init__(self) -> None:
            self.aio = SimpleNamespace(live=SimpleNamespace(connect=lambda *, model, config: LongSession()))

    svc = LiveVoiceService(
        api_key="test-key",
        enabled=True,
        models=("gemini-4-live",),
        timeout_sec=0.15,
        total_budget_sec=2.0,
        client_factory=lambda _k: LongClient(),
    )

    async def _collect():
        return [c[0] async for c in svc.synthesize_stream("длинная фраза", mood_code="ugar")]

    pieces = asyncio.run(_collect())
    assert sum(len(p) for p in pieces) == 600_000
    assert svc.total_ok == 1


def test_live_voice_aborts_stalled_chunk_at_timeout_sec() -> None:
    chunk = b"\x07\x08" * 1000

    class StallSession:
        async def __aenter__(self) -> StallSession:
            return self

        async def __aexit__(self, *a: Any) -> None:
            return None

        async def send_realtime_input(self, *, text: str) -> None:
            return None

        async def receive(self):
            yield SimpleNamespace(
                server_content=SimpleNamespace(
                    model_turn=SimpleNamespace(parts=[SimpleNamespace(inline_data=SimpleNamespace(data=chunk))]),
                    turn_complete=False,
                )
            )
            await asyncio.sleep(1.0)

    class StallClient:
        def __init__(self) -> None:
            self.aio = SimpleNamespace(live=SimpleNamespace(connect=lambda *, model, config: StallSession()))

    svc = LiveVoiceService(
        api_key="test-key",
        enabled=True,
        models=("gemini-4-live",),
        timeout_sec=0.12,
        total_budget_sec=2.0,
        client_factory=lambda _k: StallClient(),
    )

    async def _run():
        t0 = asyncio.get_running_loop().time()
        pieces = [c[0] async for c in svc.synthesize_stream("зависло", mood_code="ugar")]
        return pieces, asyncio.get_running_loop().time() - t0

    pieces, elapsed = asyncio.run(_run())
    assert pieces == [chunk]
    assert elapsed < 0.5
    assert svc.total_errors == 1
    assert "TimeoutError" in (svc.last_error or "")


def test_live_voice_default_model_prefers_gemini_38_live() -> None:
    from app.voice_live import DEFAULT_VOICE_MODELS

    assert DEFAULT_VOICE_MODELS[0] == "gemini-3.8-live"
    assert DEFAULT_VOICE_MODELS[1] == "gemini-4-live"


def test_live_voice_finishes_on_generation_complete_without_waiting_for_paced_turn_complete() -> None:
    chunk = b"\x09\x0a" * 1200

    class PacedSession:
        async def __aenter__(self) -> PacedSession:
            return self

        async def __aexit__(self, *a: Any) -> None:
            return None

        async def send_realtime_input(self, *, text: str) -> None:
            return None

        async def receive(self):
            yield SimpleNamespace(
                server_content=SimpleNamespace(
                    model_turn=SimpleNamespace(parts=[SimpleNamespace(inline_data=SimpleNamespace(data=chunk))]),
                    generation_complete=True,
                    turn_complete=False,
                )
            )
            await asyncio.sleep(2.0)
            yield SimpleNamespace(server_content=SimpleNamespace(turn_complete=True))

    class PacedClient:
        def __init__(self) -> None:
            self.aio = SimpleNamespace(live=SimpleNamespace(connect=lambda *, model, config: PacedSession()))

    svc = LiveVoiceService(
        api_key="test-key",
        enabled=True,
        models=("gemini-3.8-live",),
        timeout_sec=0.25,
        total_budget_sec=1.0,
        client_factory=lambda _k: PacedClient(),
    )

    async def _run():
        t0 = asyncio.get_running_loop().time()
        pieces = [c[0] async for c in svc.synthesize_stream("норм слышу", mood_code="ugar")]
        return pieces, asyncio.get_running_loop().time() - t0

    pieces, elapsed = asyncio.run(_run())
    assert pieces == [chunk]
    assert elapsed < 0.2
    assert svc.total_ok == 1
    assert svc.last_error is None

