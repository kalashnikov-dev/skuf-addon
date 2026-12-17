from __future__ import annotations

import asyncio
import base64
import io
import json
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> float:
        self.t += dt
        return self.t


def test_playback_tracker_window_and_extension() -> None:
    from app.voice_turn_queue import VoicePlaybackTracker

    clock = _FakeClock(100.0)
    tracker = VoicePlaybackTracker(clock=clock)

    assert not tracker.is_playing()
    assert tracker.remaining_playback_s() == 0.0

    end_ts = tracker.record_playback(duration_s=5.0, text="опять ты приперся кабель жечь")
    assert end_ts == pytest.approx(105.0)
    assert tracker.is_playing()
    assert tracker.remaining_playback_s() == pytest.approx(5.0)

    # Monotonic extension grows playback_until cleanly, never shrinks
    assert tracker.extend_playback_end(103.0) == pytest.approx(105.0)
    assert tracker.extend_playback_end(107.0) == pytest.approx(107.0)
    assert tracker.remaining_playback_s() == pytest.approx(7.0)

    clock.advance(7.1)
    assert not tracker.is_playing()
    assert tracker.remaining_playback_s() == 0.0


def test_playback_tracker_text_echo_filter_and_ttl() -> None:
    from app.voice_turn_queue import VoicePlaybackTracker

    clock = _FakeClock(200.0)
    tracker = VoicePlaybackTracker(clock=clock, echo_ttl_s=15.0, echo_threshold=0.65)

    tracker.record_playback(duration_s=4.0, text="опять ты приперся кабель жечь")

    assert tracker.is_echo("ты приперся кабель жечь") is True
    assert tracker.is_echo("артур что в третьем слоте") is False
    # Single content token must not falsely match as echo
    assert tracker.is_echo("кабель") is False

    clock.advance(16.0)
    assert tracker.is_echo("ты приперся кабель жечь") is False


def test_is_backchannel_filters_short_acknowledgements_without_wake_word() -> None:
    from app.voice_turn_queue import is_backchannel

    for phrase in ("ага", "ок", "понял", "да ладно", "угу!", "ахах"):
        assert is_backchannel(phrase) is True, f"expected backchannel for {phrase!r}"

    for phrase in ("артур да", "стой подожди", "где скуфит", ""):
        assert is_backchannel(phrase) is False, f"did not expect backchannel for {phrase!r}"


def test_scope_turn_coalescer_merges_same_scope_and_isolates_private_scopes() -> None:
    from app.voice_turn_queue import QueuedUtterance, ScopeTurnCoalescer

    def _utt(player: str, text: str) -> QueuedUtterance:
        return QueuedUtterance(
            player=player,
            transcript=text,
            event={"player": player, "message": text},
            event_dict={"player": player, "type": "chat", "payload": {"message": text}},
            online_players=["Dev", "Arsen"],
            guide_snapshot=None,
            pos=[0, 64, 0],
        )

    async def _run() -> None:
        coalescer = ScopeTurnCoalescer()
        u1 = _utt("Dev", "артур стой")
        u2 = _utt("Arsen", "где кабель")
        u3 = _utt("Dev", "шепот деву")
        u4 = _utt("Arsen", "шепот арсену")
        u5 = _utt("Dev", "следующий ход")

        batch1, leader1 = coalescer.submit("global", u1)
        assert leader1 is True
        assert batch1.generation == 1
        assert batch1.items == [u1]
        assert coalescer.has_pending("global") is True

        batch2, leader2 = coalescer.submit("global", u2)
        assert leader2 is False
        assert batch2 is batch1
        assert batch1.generation == 2
        assert batch1.items == [u1, u2]
        assert batch1.updated_event.is_set() is True

        priv_dev, leader_dev = coalescer.submit("private:dev", u3)
        assert leader_dev is True
        assert priv_dev is not batch1
        assert priv_dev.items == [u3]
        assert batch1.items == [u1, u2]

        priv_arsen, leader_arsen = coalescer.submit("private:arsen", u4)
        assert leader_arsen is True
        assert priv_arsen is not priv_dev
        assert priv_arsen.items == [u4]

        coalescer.close("global", batch1)
        assert coalescer.has_pending("global") is False
        batch5, leader5 = coalescer.submit("global", u5)
        assert leader5 is True
        assert batch5 is not batch1
        assert batch5.items == [u5]

    asyncio.run(_run())


def _make_wav_b64(samples: int = 8000) -> str:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x01\x00" * samples)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _parse_ndjson(raw: str) -> list[dict]:
    return [json.loads(line) for line in raw.splitlines() if line.strip()]


def test_stream_drops_echo_and_backchannel_only_during_playback(monkeypatch, tmp_path: Path) -> None:
    from app import main as main_mod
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

    wav_b64 = _make_wav_b64()
    next_text = {"val": ""}
    llm_calls: list[str] = []

    with TestClient(main_mod.app) as client:
        main_mod.get_playback_tracker().reset()
        main_mod.get_turn_coalescer().reset()

        monkeypatch.setattr(
            main_mod.get_voice_stt(),
            "transcribe",
            lambda _w: SttResult(text=next_text["val"], model="gigaam:ctc", latency_ms=20),
        )

        def fake_stream(events, online_players, memory_block=None, **kwargs):
            llm_calls.append(events[0]["payload"]["message"])
            holder = kwargs.get("result_holder")
            if isinstance(holder, dict):
                holder["result"] = SimpleNamespace(
                    reply="слышу тебя",
                    model_used="fake",
                    stage="full",
                    latency_ms=10,
                    events_text="",
                    lorebook_entities=[],
                    reticl_hits=0,
                    temperature=0.7,
                )
            yield "слышу тебя"

        monkeypatch.setattr(main_mod.bog_arthur, "observe_stream", fake_stream)
        assert isinstance(RouteSpec, type)

        main_mod.get_playback_tracker().record_playback(3.0, "опять ты приперся кабель жечь")
        next_text["val"] = "ты приперся кабель жечь"
        r_echo = client.post("/voice/input/stream", json={"player": "Dev", "wav_b64": wav_b64, "mic_mode": "wake"})
        events_echo = _parse_ndjson(r_echo.text)
        assert events_echo[0]["triggered"] is False
        assert events_echo[0]["reason"] == "echo"
        assert len(llm_calls) == 0

        next_text["val"] = "ага"
        r_bc = client.post("/voice/input/stream", json={"player": "Dev", "wav_b64": wav_b64, "mic_mode": "always"})
        events_bc = _parse_ndjson(r_bc.text)
        assert events_bc[0]["triggered"] is False
        assert events_bc[0]["reason"] == "backchannel"
        assert len(llm_calls) == 0

        main_mod.get_playback_tracker().reset()
        r_ok = client.post("/voice/input/stream", json={"player": "Dev", "wav_b64": wav_b64, "mic_mode": "always"})
        events_ok = _parse_ndjson(r_ok.text)
        assert any(ev.get("type") == "text" and ev.get("comment") == "слышу тебя" for ev in events_ok)
        assert llm_calls == ["ага"]

    main_mod.get_playback_tracker().reset()
    main_mod.get_turn_coalescer().reset()
    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()


def test_stream_preemptive_llm_and_deferred_output_during_playback(monkeypatch, tmp_path: Path) -> None:
    from app import main as main_mod
    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings
    from app.voice_stt import SttResult

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_ROUTES", "kilo:nvidia/nemotron-3.5-super-vl:free")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.setenv("AUTO_FACT_EXTRACTION", "false")
    monkeypatch.setenv("VOICE_ENABLED", "false")
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)
    get_rag_settings.cache_clear()
    get_pipeline.cache_clear()

    wav_b64 = _make_wav_b64()
    llm_starts: list[float] = []
    text_times: list[float] = []

    async def _run() -> None:
        async with main_mod.app.router.lifespan_context(main_mod.app):
            tracker = main_mod.get_playback_tracker()
            tracker.reset()
            main_mod.get_turn_coalescer().reset()

            monkeypatch.setattr(
                main_mod.get_voice_stt(),
                "transcribe",
                lambda _w: SttResult(text="артур что в третьем слоте", model="gigaam:ctc", latency_ms=15),
            )

            def fake_stream(events, online_players, memory_block=None, **kwargs):
                llm_starts.append(time.monotonic())
                time.sleep(0.05)
                holder = kwargs.get("result_holder")
                if isinstance(holder, dict):
                    holder["result"] = SimpleNamespace(
                        reply="в третьем кусачки",
                        model_used="fake",
                        stage="full",
                        latency_ms=50,
                        events_text="",
                        lorebook_entities=[],
                        reticl_hits=0,
                        temperature=0.7,
                    )
                yield "в третьем кусачки"

            monkeypatch.setattr(main_mod.bog_arthur, "observe_stream", fake_stream)
            playback_end = tracker.record_playback(0.35, "привет")

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=main_mod.app),
                base_url="http://test",
            ) as client:
                lines_parsed: list[dict] = []
                async with client.stream(
                    "POST",
                    "/voice/input/stream",
                    json={"player": "Dev", "wav_b64": wav_b64, "mic_mode": "wake"},
                ) as resp:
                    async for raw_line in resp.aiter_lines():
                        if not raw_line.strip():
                            continue
                        obj = json.loads(raw_line)
                        lines_parsed.append(obj)
                        if obj.get("type") == "text":
                            text_times.append(time.monotonic())

            assert len(llm_starts) == 1
            assert llm_starts[0] < playback_end
            assert len(text_times) == 1
            assert text_times[0] >= playback_end - 0.03
            text_ev = next(ev for ev in lines_parsed if ev.get("type") == "text")
            assert text_ev["comment"] == "в третьем кусачки"

            tracker.reset()
            main_mod.get_turn_coalescer().reset()

    asyncio.run(_run())
    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()


def test_stream_coalesces_multiplayer_global_and_isolates_private(monkeypatch, tmp_path: Path) -> None:
    from app import main as main_mod
    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings
    from app.voice_stt import SttResult

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_ROUTES", "kilo:nvidia/nemotron-3.5-super-vl:free")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.setenv("AUTO_FACT_EXTRACTION", "false")
    monkeypatch.setenv("VOICE_ENABLED", "false")
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)
    get_rag_settings.cache_clear()
    get_pipeline.cache_clear()

    def _wav_for(tag: bytes) -> str:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes((tag * 4000)[:16000])
        return base64.b64encode(buf.getvalue()).decode("ascii")

    wav_dev = _wav_for(b"\x01\x00")
    wav_arsen = _wav_for(b"\x02\x00")
    wav_priv = _wav_for(b"\x03\x00")

    async def _run() -> None:
        async with main_mod.app.router.lifespan_context(main_mod.app):
            tracker = main_mod.get_playback_tracker()
            tracker.reset()
            main_mod.get_turn_coalescer().reset()

            def fake_transcribe(wav_bytes: bytes) -> SttResult:
                if b"\x02\x00" in wav_bytes[44:60]:
                    return SttResult(text="артур где мой кабель", model="gigaam:ctc", latency_ms=10)
                if b"\x03\x00" in wav_bytes[44:60]:
                    return SttResult(text="артур секрет", model="gigaam:ctc", latency_ms=10)
                return SttResult(text="артур стой", model="gigaam:ctc", latency_ms=10)

            monkeypatch.setattr(main_mod.get_voice_stt(), "transcribe", fake_transcribe)

            observed_batches: list[list[tuple[str, str, bool]]] = []

            def fake_stream(events, online_players, memory_block=None, **kwargs):
                batch_sig = [
                    (
                        ev["player"],
                        ev["payload"]["message"],
                        bool(ev["payload"].get("private")),
                    )
                    for ev in events
                ]
                observed_batches.append(batch_sig)
                is_priv = any(x[2] for x in batch_sig)
                reply = "шепчу ответ деву" if is_priv else f"отвечаю сразу на {len(batch_sig)}"
                holder = kwargs.get("result_holder")
                if isinstance(holder, dict):
                    holder["result"] = SimpleNamespace(
                        reply=reply,
                        model_used="fake",
                        stage="full",
                        latency_ms=10,
                        events_text="",
                        lorebook_entities=[],
                        reticl_hits=0,
                        temperature=0.7,
                    )
                yield reply

            monkeypatch.setattr(main_mod.bog_arthur, "observe_stream", fake_stream)
            tracker.record_playback(0.40, "привет")

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=main_mod.app),
                base_url="http://test",
            ) as client:

                async def _post(payload: dict, delay_s: float) -> list[dict]:
                    if delay_s > 0:
                        await asyncio.sleep(delay_s)
                    r = await client.post("/voice/input/stream", json=payload)
                    return _parse_ndjson(r.text)

                res_dev, res_arsen, res_priv = await asyncio.gather(
                    _post(
                        {
                            "player": "Dev",
                            "wav_b64": wav_dev,
                            "whispering": False,
                            "mic_mode": "wake",
                            "online_players": ["Dev", "Arsen"],
                        },
                        0.0,
                    ),
                    _post(
                        {
                            "player": "Arsen",
                            "wav_b64": wav_arsen,
                            "whispering": False,
                            "mic_mode": "wake",
                            "online_players": ["Dev", "Arsen"],
                        },
                        0.08,
                    ),
                    _post(
                        {
                            "player": "Dev",
                            "wav_b64": wav_priv,
                            "whispering": True,
                            "mic_mode": "wake",
                            "online_players": ["Dev", "Arsen"],
                        },
                        0.10,
                    ),
                )

            assert res_arsen[0]["triggered"] is True
            assert res_arsen[0].get("merged") is True
            assert not any(ev.get("type") == "text" for ev in res_arsen)

            dev_texts = [ev for ev in res_dev if ev.get("type") == "text"]
            assert len(dev_texts) == 1
            assert dev_texts[0]["comment"] == "отвечаю сразу на 2"

            priv_texts = [ev for ev in res_priv if ev.get("type") == "text"]
            assert len(priv_texts) == 1
            assert priv_texts[0]["comment"] == "шепчу ответ деву"
            assert res_priv[0]["private"] is True

            assert [
                ("Dev", "артур стой", False),
                ("Arsen", "артур где мой кабель", False),
            ] in observed_batches
            assert [("Dev", "артур секрет", True)] in observed_batches

            tracker.reset()
            main_mod.get_turn_coalescer().reset()

    asyncio.run(_run())
    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()


def test_events_records_playback_for_echo_and_overlap(monkeypatch, tmp_path: Path) -> None:
    from app import main as main_mod
    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings
    from app.router import RouteSpec

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_ROUTES", "kilo:nvidia/nemotron-3.5-super-vl:free")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.setenv("AUTO_FACT_EXTRACTION", "false")
    monkeypatch.setenv("VOICE_ENABLED", "false")
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)
    get_rag_settings.cache_clear()
    get_pipeline.cache_clear()

    with TestClient(main_mod.app) as client:
        tracker = main_mod.get_playback_tracker()
        tracker.reset()
        assert main_mod.bog_arthur is not None

        def fake_call(route: RouteSpec, messages: list[dict], **kwargs: object) -> SimpleNamespace:
            return SimpleNamespace(
                content="опять кабель спалил балбес",
                route_key=route.key,
                provider=route.provider,
                model_used=route.key,
                latency_ms=5,
            )

        class FakeVoiceSvc:
            def is_active(self) -> bool:
                return True

            async def synthesize(self, text: str, **kwargs) -> SimpleNamespace:
                return SimpleNamespace(
                    pcm=b"\x01\x02" * 2400,
                    sample_rate=24000,
                    duration_s=0.5,
                    voice="Orus",
                    model="fake-live",
                    ttfa_ms=5,
                    latency_ms=10,
                    error=None,
                )

        monkeypatch.setattr(main_mod.bog_arthur.router, "call_route", fake_call)
        monkeypatch.setattr(main_mod, "get_live_voice", lambda: FakeVoiceSvc())

        resp = client.post(
            "/events",
            json={
                "online_players": ["Dev"],
                "events": [
                    {
                        "event_id": "ev-1",
                        "timestamp": 1.0,
                        "player": "Dev",
                        "type": "chat",
                        "payload": {"message": "артур проверь кабель"},
                    }
                ],
            },
        )
        assert resp.status_code == 200
        assert resp.json()["comment"] == "опять кабель спалил балбес"
        assert tracker.is_playing() is True
        assert tracker.is_echo("опять кабель спалил балбес") is True
        tracker.reset()

    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()
