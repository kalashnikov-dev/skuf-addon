from __future__ import annotations

import base64
import io
import wave
from pathlib import Path
from types import SimpleNamespace


def _make_wav_bytes(samples: int = 8000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x01\x00" * samples)
    return buf.getvalue()


def test_voice_stt_transcribes_with_primary_and_falls_back() -> None:
    from app.voice_stt import VoiceSttService

    calls: list[dict] = []
    fail_first = True

    class FakeInteractions:
        def create(self, **kwargs):
            calls.append(kwargs)
            if fail_first and kwargs.get("model") == "gemini-3.5-flash-lite":
                raise RuntimeError("transient 503")
            return SimpleNamespace(output_text="Артур, где скуфит копать?")

    class FakeClient:
        def __init__(self) -> None:
            self.interactions = FakeInteractions()

    svc = VoiceSttService(
        api_key="test-key",
        client_factory=lambda _: FakeClient(),
    )
    wav = _make_wav_bytes()

    # Primary (gemini-3.5-flash-lite with Russian Cyrillic prompt) raises -> falls back to gemini-transcribe-1
    r1 = svc.transcribe(wav)
    assert r1.text == "Артур, где скуфит копать?"
    assert r1.model == "gemini-transcribe-1"
    assert calls[0]["model"] == "gemini-3.5-flash-lite"
    assert "РУССКОМ ЯЗЫКЕ" in calls[0]["input"][0]["text"]
    assert "скуфит" in calls[0]["input"][0]["text"]
    cfg1 = calls[1]["generation_config"]["transcription_config"]
    assert cfg1["language_codes"] == ["ru-RU"]
    assert "Бог А" in cfg1["custom_vocabulary"]
    assert "скуфит" in cfg1["custom_vocabulary"]

    # Next call hits gemini-transcribe-1 directly while primary is cooled down
    fail_first = False
    r2 = svc.transcribe(wav)
    assert r2.model == "gemini-transcribe-1"
    assert r2.text == "Артур, где скуфит копать?"


def test_should_trigger_voice_turn_wake_word_followup_and_modes() -> None:
    from app.voice_stt import should_trigger_voice_turn

    now = 1000.0
    assert should_trigger_voice_turn("артур привет", mic_mode="off", now=now) == (False, "mic_off")
    assert should_trigger_voice_turn("", mic_mode="always", now=now) == (False, "empty_transcript")
    assert should_trigger_voice_turn("артур где скуфит", mic_mode="wake", last_reply_ts=0.0, now=now) == (
        True,
        "wake_word",
    )
    assert should_trigger_voice_turn("бог а глянь на цех", mic_mode="wake", last_reply_ts=0.0, now=now) == (
        True,
        "wake_word",
    )
    assert should_trigger_voice_turn("арсен подай кирку", mic_mode="wake", last_reply_ts=0.0, now=now) == (
        False,
        "no_wake_word",
    )
    assert should_trigger_voice_turn("а че дальше копать?", mic_mode="wake", last_reply_ts=992.0, follow_up_sec=15.0, now=now) == (
        True,
        "follow_up",
    )
    assert should_trigger_voice_turn("а че дальше копать?", mic_mode="wake", last_reply_ts=970.0, follow_up_sec=15.0, now=now) == (
        False,
        "no_wake_word",
    )
    assert should_trigger_voice_turn("просто болтаю", mic_mode="always", now=now) == (True, "always")
    assert should_trigger_voice_turn("Hello Arthur.", mic_mode="wake", last_reply_ts=0.0, now=now) == (
        True,
        "wake_word",
    )
    assert should_trigger_voice_turn("Artur, gdzie jest kufit?", mic_mode="wake", last_reply_ts=0.0, now=now) == (
        True,
        "wake_word",
    )


def test_post_voice_input_routes_normal_and_whisper_to_private_scope(monkeypatch, tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from app import main as main_mod
    from app.rag.extract import MemoryGateDecision
    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings
    from app.router import RouteSpec
    from app.voice_stt import SttResult

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_ROUTES", "kilo:nvidia/nemotron-3.5-super-vl:free")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.setenv("AUTO_FACT_EXTRACTION", "false")
    monkeypatch.setenv("VOICE_ENABLED", "false")
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)

    get_rag_settings.cache_clear()
    get_pipeline.cache_clear()

    wav_b64 = base64.b64encode(_make_wav_bytes()).decode("ascii")
    next_transcript = {"text": "арсен подай булыжник"}
    llm_calls: list[str] = []

    with TestClient(main_mod.app) as client:
        assert main_mod.bog_arthur is not None

        def fake_transcribe(wav_bytes: bytes) -> SttResult:
            return SttResult(text=next_transcript["text"], model="gemini-3.5-transcribe", latency_ms=25)

        def fake_call(route: RouteSpec, messages: list[dict], **kwargs: object) -> SimpleNamespace:
            last = messages[-1]["content"]
            txt = last[0]["text"] if isinstance(last, list) else str(last)
            llm_calls.append(txt)
            return SimpleNamespace(
                content="записал в тихую" if "[ЛС от Dev]" in txt else "нормально слышно",
                route_key=route.key,
                provider=route.provider,
                model_used=route.key,
                latency_ms=10,
            )

        monkeypatch.setattr(main_mod.get_voice_stt(), "transcribe", fake_transcribe)
        monkeypatch.setattr(main_mod.bog_arthur.router, "call_route", fake_call)
        monkeypatch.setattr(
            main_mod,
            "validate_explicit_memory",
            lambda *a, **kw: MemoryGateDecision(
                verdict="commit",
                fact="схрон под елью",
                tag="Факт",
                subject="Dev",
            ),
        )

        # 1. Invalid WAV bytes rejected cleanly
        bad_res = client.post(
            "/voice/input",
            json={"player": "Dev", "wav_b64": base64.b64encode(b"not-a-wav").decode("ascii")},
        )
        assert bad_res.status_code == 200
        assert bad_res.json()["triggered"] is False
        assert bad_res.json()["reason"] == "invalid_wav"

        # 2. Normal speech without wake word -> no LLM call
        r_skip = client.post("/voice/input", json={"player": "Dev", "wav_b64": wav_b64, "mic_mode": "wake"})
        assert r_skip.status_code == 200
        d_skip = r_skip.json()
        assert d_skip["triggered"] is False
        assert d_skip["reason"] == "no_wake_word"
        assert len(llm_calls) == 0

        # 3. Wake word -> triggers public reply & opens 15s follow-up window
        next_transcript["text"] = "артур привет"
        r_wake = client.post("/voice/input", json={"player": "Dev", "wav_b64": wav_b64, "mic_mode": "wake"})
        assert r_wake.status_code == 200
        d_wake = r_wake.json()
        assert d_wake["triggered"] is True
        assert d_wake["reason"] == "wake_word"
        assert d_wake["private"] is False
        assert d_wake["comment"] == "нормально слышно"

        # 4. Follow-up within 15s without repeating wake word -> triggers!
        next_transcript["text"] = "как дела"
        r_fu = client.post("/voice/input", json={"player": "Dev", "wav_b64": wav_b64, "mic_mode": "wake"})
        assert r_fu.status_code == 200
        assert r_fu.json()["triggered"] is True
        assert r_fu.json()["reason"] == "follow_up"

        # 5. Whispered speech (Shift+V) -> routes into private:dev scope, NO leak in global memory!
        next_transcript["text"] = "артур запомни: схрон под елью"
        r_wh = client.post(
            "/voice/input",
            json={"player": "Dev", "wav_b64": wav_b64, "whispering": True, "mic_mode": "wake"},
        )
        assert r_wh.status_code == 200
        d_wh = r_wh.json()
        assert d_wh["triggered"] is True
        assert d_wh["private"] is True
        assert d_wh["recipient"] == "Dev"
        assert d_wh["comment"] == "записал в тихую"

        mem_g = client.get("/memory?scope=global").json()
        assert all("схрон под елью" not in f["text"] for f in mem_g["facts"])
        mem_all = client.get("/memory?scope=all").json()
        assert any(f["scope"] == "private:dev" and "схрон под елью" in f["text"] for f in mem_all["facts"])

    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()
