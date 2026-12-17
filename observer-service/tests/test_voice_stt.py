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
            if fail_first and kwargs.get("model") == "gemini-transcribe-1":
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

    # Primary (gemini-transcribe-1) raises -> falls back to gemini-3.5-flash-lite with Cyrillic prompt + minimal thinking
    r1 = svc.transcribe(wav)
    assert r1.text == "Артур, где скуфит копать?"
    assert r1.model == "gemini-3.5-flash-lite"
    assert calls[0]["model"] == "gemini-transcribe-1"
    cfg0 = calls[0]["generation_config"]["transcription_config"]
    assert cfg0["language_codes"] == ["ru-RU"]
    assert "Бог А" in cfg0["custom_vocabulary"]
    assert "скуфит" in cfg0["custom_vocabulary"]
    assert calls[1]["model"] == "gemini-3.5-flash-lite"
    assert "РУССКОМ ЯЗЫКЕ" in calls[1]["input"][0]["text"]
    assert "скуфит" in calls[1]["input"][0]["text"]
    assert calls[1]["generation_config"] == {"thinking_level": "minimal"}

    # Next call hits gemini-3.5-flash-lite directly while primary is cooled down
    fail_first = False
    r2 = svc.transcribe(wav)
    assert r2.model == "gemini-3.5-flash-lite"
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


def test_post_voice_input_stream_emits_ndjson_sequence_and_isolates_whisper(monkeypatch, tmp_path: Path) -> None:
    import json

    from fastapi.testclient import TestClient

    from app import main as main_mod
    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings
    from app.voice_live import LiveVoiceService
    from app.voice_stt import DEFAULT_CUSTOM_VOCABULARY, SttResult

    assert "алло" in DEFAULT_CUSTOM_VOCABULARY
    assert "алё" in DEFAULT_CUSTOM_VOCABULARY

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_ROUTES", "kilo:nvidia/nemotron-3.5-super-vl:free")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.setenv("AUTO_FACT_EXTRACTION", "false")
    monkeypatch.setenv("VOICE_ENABLED", "false")
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)

    get_rag_settings.cache_clear()
    get_pipeline.cache_clear()

    from types import SimpleNamespace as _NS

    c1 = b"\x11\x22" * 500
    c2 = b"\x33\x44" * 500

    class FakeWsSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return None

        async def send_realtime_input(self, *, text: str):
            return None

        async def receive(self):
            yield _NS(
                server_content=_NS(
                    model_turn=_NS(parts=[_NS(inline_data=_NS(data=c1))]),
                    turn_complete=False,
                )
            )
            yield _NS(
                server_content=_NS(
                    model_turn=_NS(parts=[_NS(inline_data=_NS(data=c2))]),
                    turn_complete=True,
                )
            )

    class FakeWsClient:
        def __init__(self) -> None:
            self.aio = _NS(live=_NS(connect=lambda **kw: FakeWsSession()))

    with TestClient(main_mod.app) as client:
        assert main_mod.bog_arthur is not None
        monkeypatch.setattr(
            main_mod.get_voice_stt(),
            "transcribe",
            lambda wav: SttResult(text="алло артур где скуфит?", model="gemini-transcribe-1", latency_ms=15),
        )
        monkeypatch.setattr(
            main_mod.bog_arthur.router,
            "stream_route",
            lambda route, messages, **kwargs: iter(
                ["тильду жми\n", "в грязном дворе копай\n", "не тупи додик"]
            ),
        )
        main_mod.live_voice = LiveVoiceService(
            api_key="test-key",
            enabled=True,
            models=("gemini-4-live",),
            client_factory=lambda _k: FakeWsClient(),
        )

        wav_b64 = base64.b64encode(_make_wav_bytes()).decode("ascii")
        resp = client.post(
            "/voice/input/stream",
            json={"player": "Dev", "wav_b64": wav_b64, "whispering": True, "mic_mode": "wake"},
        )
        assert resp.status_code == 200
        events = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
        types_seq = [e["type"] for e in events]
        assert types_seq[0] == "meta"
        assert events[0]["triggered"] is True
        assert events[0]["private"] is True
        assert events[0]["transcript"] == "алло артур где скуфит?"
        assert "text" in types_seq
        assert "audio" in types_seq
        assert types_seq[-1] == "done"
        audio_events = [e for e in events if e["type"] == "audio"]
        assert len(audio_events) >= 2
        assert base64.b64decode(audio_events[0]["pcm_b64"]) == c1

    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()


def test_voice_stt_gigaam_and_groq_routing_with_fallback() -> None:
    from app.voice_stt import VoiceSttService

    state = {"fail_gigaam": False, "groq_status": 200}
    http_calls: list[dict] = []

    class FakeHttpResp:
        def __init__(self, status: int, body: dict) -> None:
            self.status_code = status
            self._body = body
            self.text = str(body)

        def json(self) -> dict:
            return self._body

    class FakeHttpClient:
        def post(self, url: str, **kwargs):
            http_calls.append({"url": url, **kwargs})
            if "groq.com" in url:
                if state["groq_status"] != 200:
                    return FakeHttpResp(state["groq_status"], {"error": "rate_limit"})
                return FakeHttpResp(200, {"text": " Алло, Артур!"})
            return FakeHttpResp(200, {"output_text": "Артур, где скуфит?"})

    def fake_gigaam(wav_bytes: bytes, rev: str) -> str:
        assert rev == "ctc"
        if state["fail_gigaam"]:
            raise RuntimeError("gigaam oops")
        return "алло артур"

    svc = VoiceSttService(
        api_key="gem-key",
        groq_api_key="groq-key",
        gigaam_device="cpu",
        models=("gigaam:ctc", "groq:whisper-large-v3-turbo", "gemini:gemini-transcribe-1"),
        http_client_factory=lambda: FakeHttpClient(),
        gigaam_transcriber=fake_gigaam,
    )
    assert svc.configured() is True
    assert svc.snapshot()["groq_configured"] is True
    assert svc.snapshot()["gigaam_device"] == "cpu"

    wav = _make_wav_bytes()

    # 1. GigaAM local runs first
    r1 = svc.transcribe(wav)
    assert r1.model == "gigaam:ctc"
    assert r1.text == "алло артур"
    assert http_calls == []

    # 2. GigaAM fails -> Groq Whisper Turbo runs via HTTP multipart
    state["fail_gigaam"] = True
    r2 = svc.transcribe(wav)
    assert r2.model == "groq:whisper-large-v3-turbo"
    assert r2.text == "Алло, Артур!"
    assert "groq.com" in http_calls[0]["url"]
    assert http_calls[0]["data"]["language"] == "ru"
    assert "скуфит" in http_calls[0]["data"]["prompt"]
    assert "file" in http_calls[0]["files"]

    # 3. Groq hits 429 -> falls back to Gemini transcribe-1
    state["groq_status"] = 429
    r3 = svc.transcribe(wav)
    assert r3.model == "gemini:gemini-transcribe-1"
    assert r3.text == "Артур, где скуфит?"


def test_is_voice_vision_trigger_and_stream_vision_shortcut(monkeypatch, tmp_path: Path) -> None:
    import json

    from fastapi.testclient import TestClient

    from app import main as main_mod
    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings
    from app.voice_stt import SttResult, is_voice_vision_trigger

    assert is_voice_vision_trigger("артур зацени") is True
    assert is_voice_vision_trigger("вот артур смотри") is True
    assert is_voice_vision_trigger("бог а глянь на базу") is True
    assert is_voice_vision_trigger("зацени что построил") is True
    assert is_voice_vision_trigger("артур где скуфит") is False
    assert is_voice_vision_trigger("артур ты долбоёб") is False
    assert is_voice_vision_trigger("алло артур") is False

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_ROUTES", "kilo:nvidia/nemotron-3.5-super-vl:free")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.setenv("AUTO_FACT_EXTRACTION", "false")
    monkeypatch.setenv("VOICE_ENABLED", "false")
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)

    get_rag_settings.cache_clear()
    get_pipeline.cache_clear()

    wav_b64 = base64.b64encode(_make_wav_bytes()).decode("ascii")

    class FakeStt:
        def is_active(self) -> bool:
            return True

        def configured(self) -> bool:
            return True

        def transcribe(self, wav_bytes: bytes) -> SttResult:
            return SttResult(text="артур зацени", model="gigaam:ctc", latency_ms=25)

        def snapshot(self) -> dict:
            return {"active": True, "configured": True}

    with TestClient(main_mod.app) as client:
        monkeypatch.setattr(main_mod, "voice_stt", FakeStt())
        with client.stream(
            "POST",
            "/voice/input/stream",
            json={"player": "Dev", "wav_b64": wav_b64, "mic_mode": "wake"},
        ) as resp:
            assert resp.status_code == 200
            events = [json.loads(line) for line in resp.iter_lines() if line.strip()]

        assert events[0]["type"] == "meta"
        assert events[0]["triggered"] is True
        assert events[0]["vision_request"] is True
        assert events[0]["reason"] == "vision_trigger"
        assert events[-1]["type"] == "done"
        assert not any(ev["type"] == "text" for ev in events)

    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()


def test_voice_vision_trigger_followup_and_addressed_object_queries(monkeypatch, tmp_path: Path) -> None:
    import json
    import time

    from fastapi.testclient import TestClient

    from app import main as main_mod
    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings
    from app.voice_stt import SttResult, is_voice_vision_trigger

    assert is_voice_vision_trigger("смотри", is_followup=True) is True
    assert is_voice_vision_trigger("по братски ответь что это такое смотри", is_followup=True) is True
    assert is_voice_vision_trigger("артур а это че такое") is True
    assert is_voice_vision_trigger("артур что это такое") is True
    assert is_voice_vision_trigger("артур что это") is True
    assert is_voice_vision_trigger("артур а что это") is True
    assert is_voice_vision_trigger("артур че это") is True
    assert is_voice_vision_trigger("артур что это было") is False
    assert is_voice_vision_trigger("смотри", is_followup=False) is False
    assert is_voice_vision_trigger("а что ты увидел только что", is_followup=True) is False
    assert is_voice_vision_trigger("артура в последний раз ты овцу какого цвета видел", is_followup=False) is False

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_ROUTES", "kilo:nvidia/nemotron-3.5-super-vl:free")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.setenv("AUTO_FACT_EXTRACTION", "false")
    monkeypatch.setenv("VOICE_ENABLED", "false")
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)
    get_rag_settings.cache_clear()
    get_pipeline.cache_clear()

    wav_b64 = base64.b64encode(_make_wav_bytes()).decode("ascii")

    class FakeStt:
        def is_active(self) -> bool:
            return True

        def configured(self) -> bool:
            return True

        def transcribe(self, wav_bytes: bytes) -> SttResult:
            return SttResult(text="смотри", model="gigaam:ctc", latency_ms=20)

        def snapshot(self) -> dict:
            return {"active": True, "configured": True}

    with TestClient(main_mod.app) as client:
        monkeypatch.setattr(main_mod, "voice_stt", FakeStt())
        main_mod._last_voice_reply_ts["dev"] = time.time()
        with client.stream(
            "POST",
            "/voice/input/stream",
            json={"player": "Dev", "wav_b64": wav_b64, "mic_mode": "wake"},
        ) as resp:
            assert resp.status_code == 200
            events = [json.loads(line) for line in resp.iter_lines() if line.strip()]

        assert events[0]["type"] == "meta"
        assert events[0]["triggered"] is True
        assert events[0]["vision_request"] is True


def test_gigaam_offline_first_cache_and_warmup(monkeypatch) -> None:
    import sys
    from types import SimpleNamespace

    from app import voice_stt as vstt

    calls: list[dict] = []
    fail_local = {"flag": False}

    class FakeAutoModel:
        @classmethod
        def from_pretrained(cls, name: str, **kwargs):
            calls.append({"name": name, **kwargs})
            if fail_local["flag"] and kwargs.get("local_files_only"):
                raise OSError("not cached yet")
            return SimpleNamespace(to=lambda dev: SimpleNamespace(device=dev))

    fake_torch = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: False))
    fake_modeling_utils = SimpleNamespace(PreTrainedModel=type("PTM", (), {}))
    fake_transformers = SimpleNamespace(AutoModel=FakeAutoModel, modeling_utils=fake_modeling_utils)

    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "transformers", fake_transformers)
    monkeypatch.setitem(sys.modules, "transformers.modeling_utils", fake_modeling_utils)
    monkeypatch.setattr(vstt.VoiceSttService, "_has_gigaam_deps", staticmethod(lambda: True))

    # 1. Warmup on disabled service or non-gigaam models is a no-op
    assert vstt.VoiceSttService(enabled=False, models=("gigaam:ctc",)).warmup() == []
    assert vstt.VoiceSttService(enabled=True, models=("groq:whisper-large-v3-turbo",)).warmup() == []
    assert calls == []

    # 2. Cached hit: calls from_pretrained ONCE with local_files_only=True (zero network checks!)
    svc = vstt.VoiceSttService(enabled=True, models=("gigaam:ctc", "gemini-3.5-flash-lite"), gigaam_device="cpu")
    loaded = svc.warmup()
    assert loaded == ["gigaam:ctc"]
    assert len(calls) == 1
    assert calls[0]["local_files_only"] is True
    assert calls[0]["revision"] == "ctc"

    # 3. Cache miss: OSError triggers one-time download fallback (local_files_only=False)
    calls.clear()
    fail_local["flag"] = True
    svc2 = vstt.VoiceSttService(enabled=True, models=("gigaam:ctc",), gigaam_device="cpu")
    assert svc2.warmup() == ["gigaam:ctc"]
    assert len(calls) == 2
    assert calls[0]["local_files_only"] is True
    assert calls[1]["local_files_only"] is False


def test_should_request_voice_screenshot_smart_skip() -> None:
    from app.voice_stt import should_request_voice_screenshot

    known_gui = {"client_gui": {"screen_open": True, "known_gui": True}}
    unknown_gui = {"client_gui": {"screen_open": True, "known_gui": False}}

    # Data questions -> Smart-Skip (no JPEG)
    assert should_request_voice_screenshot("артур посмотри что у меня в третьем слоте") is False
    assert should_request_voice_screenshot("артур от какого лица ты меня видишь") is False
    assert should_request_voice_screenshot("артур глянь почему станок не работает", known_gui) is False

    # Visual / bare look / build -> screenshot
    assert should_request_voice_screenshot("артур зацени базу") is True
    assert should_request_voice_screenshot("артур зацени") is True
    assert should_request_voice_screenshot("посмотри дом") is True

    # Unknown mod GUI forces screenshot even for craft question
    assert should_request_voice_screenshot("артур посмотри почему не крафтится", unknown_gui) is True

    # Not a vision phrase at all
    assert should_request_voice_screenshot("артур привет как дела") is False
