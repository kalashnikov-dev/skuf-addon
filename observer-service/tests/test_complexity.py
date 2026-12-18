"""Tests for deterministic turn complexity classification and interjection picker."""

from __future__ import annotations

from app.complexity import InterjectionPicker, classify_turn


def test_classify_turn_assigns_effort_and_category():
    banter = classify_turn(
        [{"type": "chat", "player": "Dev", "payload": {"message": "артур нуб"}}],
        events_text="Dev: артур нуб",
    )
    assert banter.effort == "minimal"
    assert not banter.allow_interjection

    join = classify_turn(
        [{"type": "join", "player": "Dev", "payload": {}}],
        events_text="Dev -> join",
    )
    assert join.effort == "minimal"
    assert not join.allow_interjection

    report = classify_turn(
        [{"type": "player_report", "player": "Dev", "payload": {"target": "Arsen"}}],
        events_text="Dev подал рапорт F8 на Arsen",
    )
    assert report.effort == "medium"

    vision = classify_turn(
        [{"type": "vision", "player": "Dev", "payload": {"caption": "че тут на экране"}}],
        has_image=True,
        events_text="Dev показывает экран: че тут на экране",
    )
    assert vision.effort == "medium"
    assert vision.category == "vision"
    assert vision.allow_interjection

    guide = classify_turn(
        [{"type": "chat", "player": "Dev", "payload": {"message": "как скрафтить тигель"}}],
        has_guide=True,
        events_text="Dev: как скрафтить тигель",
    )
    assert guide.effort == "high"
    assert guide.category == "gt_guide"
    assert guide.allow_interjection

    why_broken = classify_turn(
        [{"type": "chat", "player": "Dev", "payload": {"message": "почему станок не работает и не берет энергию?"}}],
        events_text="Dev: почему станок не работает и не берет энергию?",
    )
    assert why_broken.effort == "high"
    assert why_broken.category in {"gt_guide", "complex"}
    assert why_broken.allow_interjection


def test_interjection_picker_rotates_mixes_common_and_enforces_cooldown():
    clock = [100.0]
    picker = InterjectionPicker(cooldown_sec=18.0, recent_window=4, time_fn=lambda: clock[0])

    first = picker.pick("gt_guide", mood_code="pot")
    assert first is not None
    assert first in {
        "ебаные заводы твои снова",
        "бля опять киберпанк ебаный",
        "я разраб дахуя чтоли?",
        "ща",
        "ща погоди",
        "бляяя ща",
        "ща гляну",
    }

    # Global cooldown blocks immediate second interjection
    clock[0] = 105.0
    assert picker.pick("vision", mood_code="ugar") is None

    # After cooldown passes, picks without repeating recent phrases back-to-back
    seen: list[str] = [first]
    for i in range(6):
        clock[0] += 20.0
        picked = picker.pick("vision" if i % 2 == 0 else "complex", mood_code="pohui" if i % 2 else "ugar")
        assert picked is not None
        assert picked != seen[-1]
        seen.append(picked)


def test_boga_and_router_propagate_dynamic_effort_and_cap_free_fallbacks(monkeypatch):
    from types import SimpleNamespace

    from app.bog_a import BogA
    from app.corpus import load_corpus
    from app.router import LLMRouter, RouteSpec

    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key")

    captured_kwargs: list[dict] = []

    class FakeCompletions:
        def create(self, **kwargs):
            captured_kwargs.append(dict(kwargs))
            if kwargs.get("stream"):
                return iter([SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="ответ"))])])
            return SimpleNamespace(
                model=kwargs["model"],
                choices=[SimpleNamespace(message=SimpleNamespace(content="ответ"), finish_reason="stop")],
            )

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()))
    router = LLMRouter(
        [
            RouteSpec("gemini", "gemini-3.1-flash-lite"),
            RouteSpec("openrouter", "nvidia/nemotron-3.5-super-vl:free"),
        ],
        client_factory=lambda _cfg, _key: fake_client,
    )
    boga = BogA(router=router, corpus=load_corpus(reticl_k=0))

    # Banter -> minimal on gemini
    res_banter = boga.observe_detailed([{"type": "chat", "player": "Dev", "payload": {"message": "здарова"}}])
    assert res_banter.reasoning_effort == "minimal"
    assert captured_kwargs[-1]["reasoning_effort"] == "minimal"

    # GT guide -> high on gemini (unary and streaming)
    res_guide = boga.observe_detailed(
        [{"type": "chat", "player": "Dev", "payload": {"message": "как скрафтить тигель"}}],
        guide_context="Рецепт: бронза",
    )
    assert res_guide.reasoning_effort == "high"
    assert captured_kwargs[-1]["reasoning_effort"] == "high"

    stream_holder: dict = {}
    list(
        boga.observe_stream(
            [{"type": "vision", "player": "Dev", "payload": {"caption": "почему станок не работает"}}],
            image_b64="aGVsbG8=",
            result_holder=stream_holder,
        )
    )
    assert captured_kwargs[-1]["reasoning_effort"] == "medium"
    assert stream_holder["result"].reasoning_effort == "medium"

    # Slow free fallback (openrouter) caps high -> medium
    router.routes = [RouteSpec("openrouter", "nvidia/nemotron-3.5-super-vl:free")]
    boga.observe_detailed(
        [{"type": "chat", "player": "Dev", "payload": {"message": "почему станок не работает?"}}],
    )
    assert captured_kwargs[-1]["extra_body"] == {"reasoning": {"effort": "medium"}}


def test_events_stream_emits_interjection_on_slow_complex_turn_only_and_skips_memory(monkeypatch, tmp_path):
    import json
    import time as pytime
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    import app.main as main_mod
    from app.bog_a import BogA
    from app.complexity import InterjectionPicker
    from app.corpus import load_corpus
    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings
    from app.router import LLMRouter, RouteSpec

    class SlowOrFastCompletions:
        def __init__(self, delay_s: float, reply_text: str):
            self.delay_s = delay_s
            self.reply_text = reply_text

        def create(self, **kwargs):
            def _gen():
                if self.delay_s > 0:
                    pytime.sleep(self.delay_s)
                yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=self.reply_text))])

            if kwargs.get("stream"):
                return _gen()
            if self.delay_s > 0:
                pytime.sleep(self.delay_s)
            return SimpleNamespace(
                model=kwargs["model"],
                choices=[SimpleNamespace(message=SimpleNamespace(content=self.reply_text), finish_reason="stop")],
            )

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_ROUTES", "gemini:gemini-3.1-flash-lite")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.setenv("AUTO_FACT_EXTRACTION", "false")
    monkeypatch.setenv("VOICE_ENABLED", "false")
    monkeypatch.setenv("VOICE_STT_ENABLED", "false")
    monkeypatch.setenv("INTERJECTION_RACE_MS", "40")
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)
    get_rag_settings.cache_clear()
    get_pipeline.cache_clear()

    with TestClient(main_mod.app) as client:
        monkeypatch.setattr(
            main_mod,
            "interjection_picker",
            InterjectionPicker(cooldown_sec=0.0, recent_window=4),
        )
        slow_client = SimpleNamespace(
            chat=SimpleNamespace(completions=SlowOrFastCompletions(0.15, "проверь зеленый выход буфера"))
        )
        slow_boga = BogA(
            router=LLMRouter([RouteSpec("gemini", "gemini-3.1-flash-lite")], client_factory=lambda _c, _k: slow_client),
            corpus=load_corpus(reticl_k=0),
        )
        monkeypatch.setattr(main_mod, "bog_arthur", slow_boga)

        r = client.post(
            "/events/stream",
            json={
                "online_players": ["Dev"],
                "events": [
                    {
                        "event_id": "s1",
                        "timestamp": pytime.time(),
                        "player": "Dev",
                        "type": "chat",
                        "payload": {"message": "почему станок не работает?"},
                    }
                ],
            },
        )
        assert r.status_code == 200
        ndjson = [json.loads(line) for line in r.text.strip().splitlines() if line.strip()]
        assert len(ndjson) == 2
        assert ndjson[0]["type"] == "interjection"
        assert ndjson[0]["comment"]
        assert ndjson[1]["type"] == "result"
        assert "проверь зеленый выход буфера" in ndjson[1]["comment"]

        # Interjection must NOT pollute history / memory.db
        recent_turns = get_pipeline().session.recent(10, scope="global")
        assert all(ndjson[0]["comment"] not in t.text for t in recent_turns)

        # Fast response (<40ms) emits NO interjection
        fast_client = SimpleNamespace(chat=SimpleNamespace(completions=SlowOrFastCompletions(0.0, "здарова нуб")))
        fast_boga = BogA(
            router=LLMRouter([RouteSpec("gemini", "gemini-3.1-flash-lite")], client_factory=lambda _c, _k: fast_client),
            corpus=load_corpus(reticl_k=0),
        )
        monkeypatch.setattr(main_mod, "bog_arthur", fast_boga)
        r_fast = client.post(
            "/events/stream",
            json={
                "online_players": ["Dev"],
                "events": [
                    {
                        "event_id": "s2",
                        "timestamp": pytime.time(),
                        "player": "Dev",
                        "type": "chat",
                        "payload": {"message": "почему опять тишина?"},
                    }
                ],
            },
        )
        assert r_fast.status_code == 200
        ndjson_fast = [json.loads(line) for line in r_fast.text.strip().splitlines() if line.strip()]
        assert [row["type"] for row in ndjson_fast] == ["result"]


def test_voice_input_stream_voices_and_emits_interjection_on_slow_complex_turn(monkeypatch, tmp_path):
    import base64
    import io
    import json
    import time as pytime
    import wave
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    import app.main as main_mod
    from app.bog_a import BogA
    from app.complexity import InterjectionPicker
    from app.corpus import load_corpus
    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings
    from app.router import LLMRouter, RouteSpec
    from app.voice_stt import SttResult, VoiceSttService

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x01\x00" * 1600)
    wav_b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    class SlowVoiceCompletions:
        def create(self, **kwargs):
            def _gen():
                pytime.sleep(0.15)
                yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="зеленый выход проверь"))])

            return _gen()

    spoken_clauses: list[str] = []

    class FakeVoiceSvc:
        def is_active(self) -> bool:
            return True

        async def preconnect(self, **_kw):
            return None

        async def synthesize_stream(self, text: str, **_kw):
            spoken_clauses.append(text)
            yield (b"\x01\x02" * 64, "gemini-4-live", "Orus", 24000)

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_ROUTES", "gemini:gemini-3.1-flash-lite")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.setenv("AUTO_FACT_EXTRACTION", "false")
    monkeypatch.setenv("INTERJECTION_RACE_MS", "40")
    monkeypatch.setenv("VOICE_STT_MODELS", "gemini-transcribe-1")
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)
    get_rag_settings.cache_clear()
    get_pipeline.cache_clear()

    with TestClient(main_mod.app) as client:
        monkeypatch.setattr(main_mod, "interjection_picker", InterjectionPicker(cooldown_sec=0.0, recent_window=4))
        monkeypatch.setattr(main_mod, "live_voice", FakeVoiceSvc())
        stt_svc = VoiceSttService(api_key="test-key", enabled=True, models=("gemini-transcribe-1",))
        monkeypatch.setattr(
            stt_svc,
            "transcribe",
            lambda _wav: SttResult(text="артур почему станок не работает?", model="gemini-transcribe-1", latency_ms=10),
        )
        monkeypatch.setattr(main_mod, "voice_stt", stt_svc)
        boga = BogA(
            router=LLMRouter(
                [RouteSpec("gemini", "gemini-3.1-flash-lite")],
                client_factory=lambda _c, _k: SimpleNamespace(
                    chat=SimpleNamespace(completions=SlowVoiceCompletions())
                ),
            ),
            corpus=load_corpus(reticl_k=0),
        )
        monkeypatch.setattr(main_mod, "bog_arthur", boga)

        resp = client.post(
            "/voice/input/stream",
            json={"player": "Dev", "wav_b64": wav_b64, "mic_mode": "wake"},
        )
        assert resp.status_code == 200
        rows = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
        text_rows = [row for row in rows if row["type"] == "text"]
        assert len(text_rows) == 2
        assert text_rows[0].get("interjection") is True
        assert "зеленый выход проверь" in text_rows[1]["comment"]
        assert len(spoken_clauses) >= 2
        assert spoken_clauses[0] == text_rows[0]["comment"]
        assert "зеленый выход проверь" in spoken_clauses[-1]


def test_passive_guide_snapshot_telemetry_keeps_banter_minimal_without_interjection(monkeypatch, tmp_path):
    import json
    import time as pytime
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    import app.main as main_mod
    from app.bog_a import BogA
    from app.complexity import InterjectionPicker
    from app.corpus import load_corpus
    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings
    from app.router import LLMRouter, RouteSpec

    captured_efforts: list[str | None] = []

    class CapturingCompletions:
        def create(self, **kwargs):
            captured_efforts.append(kwargs.get("reasoning_effort"))
            if kwargs.get("stream"):
                return iter([SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="сам нуб"))])])
            return SimpleNamespace(
                model=kwargs["model"],
                choices=[SimpleNamespace(message=SimpleNamespace(content="сам нуб"), finish_reason="stop")],
            )

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_ROUTES", "gemini:gemini-3.1-flash-lite")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.setenv("AUTO_FACT_EXTRACTION", "false")
    monkeypatch.setenv("VOICE_ENABLED", "false")
    monkeypatch.setenv("VOICE_STT_ENABLED", "false")
    monkeypatch.setenv("INTERJECTION_RACE_MS", "0")
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)
    get_rag_settings.cache_clear()
    get_pipeline.cache_clear()

    with TestClient(main_mod.app) as client:
        monkeypatch.setattr(main_mod, "interjection_picker", InterjectionPicker(cooldown_sec=0.0))
        boga = BogA(
            router=LLMRouter(
                [RouteSpec("gemini", "gemini-3.1-flash-lite")],
                client_factory=lambda _c, _k: SimpleNamespace(chat=SimpleNamespace(completions=CapturingCompletions())),
            ),
            corpus=load_corpus(reticl_k=0),
        )
        monkeypatch.setattr(main_mod, "bog_arthur", boga)

        # Banter WITH passive scene telemetry (looking_at a GT machine) must stay minimal
        resp = client.post(
            "/events/stream",
            json={
                "online_players": ["Dev"],
                "events": [
                    {
                        "event_id": "b1",
                        "timestamp": pytime.time(),
                        "player": "Dev",
                        "type": "chat",
                        "payload": {
                            "message": "артур здарова нуб",
                            "guide_snapshot": {
                                "dimension": "minecraft:overworld",
                                "biome": "minecraft:snowy_plains",
                                "looking_at": {"name": "ЧПУ-станок (LV)", "id": "gtceu:lv_cnc"},
                            },
                        },
                    }
                ],
            },
        )
        assert resp.status_code == 200
        rows = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
        assert [row["type"] for row in rows] == ["result"]
        assert captured_efforts[-1] == "minimal"
