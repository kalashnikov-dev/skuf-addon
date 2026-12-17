from __future__ import annotations

import asyncio
import base64
import importlib.util
import io
import sys
import wave
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest


def _load_mp_smoke_module():
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "mp_voice_smoke.py"
    spec = importlib.util.spec_from_file_location("mp_voice_smoke", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["mp_voice_smoke"] = mod
    spec.loader.exec_module(mod)
    return mod


def _make_wav_b64(tag: bytes = b"\x01\x00", samples: int = 8000) -> str:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes((tag * (samples // 2 + 1))[: samples * 2])
    return base64.b64encode(buf.getvalue()).decode("ascii")


def test_mp_voice_harness_runs_coalesce_whisper_and_group_call(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from app import main as main_mod
    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings
    from app.voice_call import VoiceCallManager
    from app.voice_stt import SttResult

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_ROUTES", "kilo:nvidia/nemotron-3.5-super-vl:free")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.setenv("AUTO_FACT_EXTRACTION", "false")
    monkeypatch.setenv("VOICE_ENABLED", "false")
    monkeypatch.setenv("RAG_ENABLED", "false")
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)
    get_rag_settings.cache_clear()
    get_pipeline.cache_clear()

    mp_mod = _load_mp_smoke_module()

    wav_dev = _make_wav_b64(b"\x01\x00")
    wav_arsen = _make_wav_b64(b"\x02\x00")
    wav_kostyan = _make_wav_b64(b"\x03\x00")

    async def _run() -> None:
        async with main_mod.app.router.lifespan_context(main_mod.app):
            tracker = main_mod.get_playback_tracker()
            tracker.reset()
            main_mod.get_turn_coalescer().reset()

            def fake_transcribe(wav_bytes: bytes) -> SttResult:
                body = wav_bytes[44:64]
                if b"\x02\x00" in body:
                    return SttResult(text="артур запомни секрет арсена", model="gigaam:ctc", latency_ms=10)
                if b"\x03\x00" in body:
                    return SttResult(text="артур костян тоже тут", model="gigaam:ctc", latency_ms=10)
                return SttResult(text="артур запомни секрет дева", model="gigaam:ctc", latency_ms=10)

            def fake_stream(events, online_players, memory_block=None, **kwargs):
                msg = f"ответил для {', '.join(ev['player'] for ev in events)}"
                holder = kwargs.get("result_holder")
                if isinstance(holder, dict):
                    holder["result"] = SimpleNamespace(
                        reply=msg,
                        model_used="fake",
                        stage="full",
                        latency_ms=10,
                        events_text="",
                        lorebook_entities=[],
                        reticl_hits=0,
                        temperature=0.7,
                    )
                yield msg

            monkeypatch.setattr(main_mod.get_voice_stt(), "transcribe", fake_transcribe)
            monkeypatch.setattr(main_mod.bog_arthur, "observe_stream", fake_stream)

            # Fake VoiceCallManager for group call check via WebSocket
            class _FakeSess:
                async def __aenter__(self):
                    return self

                async def __aexit__(self, *a):
                    return None

                async def send_realtime_input(self, **kw):
                    return None

                async def send_client_content(self, **kw):
                    return None

                async def receive(self):
                    if False:
                        yield None
                    await asyncio.sleep(0.02)

            fake_client = SimpleNamespace(
                aio=SimpleNamespace(live=SimpleNamespace(connect=lambda **kw: _FakeSess()))
            )
            mgr = VoiceCallManager(
                api_key="test-key",
                models=("gemini-4-live",),
                client_factory=lambda _k: fake_client,
                greet_on_connect=False,
            )
            monkeypatch.setattr(main_mod.VoiceCallManager, "from_env", lambda: mgr)

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=main_mod.app),
                base_url="http://test",
            ) as client:
                tracker.record_playback(0.35, "привет всем")
                c_res = await mp_mod.run_coalesce_check(client, wav_dev, wav_arsen, wav_kostyan, delay_s=0.06)
                assert c_res["merged_count"] >= 1
                assert len(c_res["leader_texts"]) == 1

                w_res = await mp_mod.run_whisper_isolation_check(client, wav_dev, wav_arsen)
                assert w_res["isolated"] is True

            # Test group call check via Starlette TestClient WS adapter
            from starlette.testclient import TestClient

            with TestClient(main_mod.app) as sync_client:
                g_res = await mp_mod.run_group_call_with_testclient(sync_client)
                assert g_res["ready"]["mode"] == "all"
                assert g_res["ready"]["scope"] == "global"
                assert g_res["ended"]["type"] == "ended"

            tracker.reset()
            main_mod.get_turn_coalescer().reset()

    asyncio.run(_run())
    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()
