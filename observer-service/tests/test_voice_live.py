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
