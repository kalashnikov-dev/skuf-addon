"""TDD regression tests for all 4 playtest fixes:
1. CORE extraction filtering + speaker framing (no facts about Arthur, no junk/questions).
2. RecentEventLedger.record_note for call_end & vision summaries.
3. VisionMemoryCache + follow-up detection + background captioner + _last_voice_reply_ts on vision.
4. End-to-end follow-up voice turn + text chat look-back on cached screenshot.
"""

from __future__ import annotations

import base64
import time
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.dossier import RecentEventLedger
from app.rag.extract import _parse_core_candidates, extract_core_candidates
from app.rag.facts import GLOBAL_SCOPE, private_scope


def _make_fake_router(content: str = '{"items": []}') -> Any:
    calls: list[dict[str, Any]] = []

    class _FakeRouter:
        ready = True

        def complete(self, messages: list[dict[str, Any]], **kwargs: Any) -> SimpleNamespace:
            calls.append({"messages": messages, "kwargs": kwargs})
            return SimpleNamespace(content=content, model_used="fake:model", latency_ms=5)

    r = _FakeRouter()
    r.calls = calls  # type: ignore[attr-defined]
    return r


def test_parse_core_candidates_rejects_arthur_self_facts_and_ephemeral_chatter() -> None:
    raw = (
        '{"items": ['
        '{"decision": "defer", "text": "Артур занимается разведением или взаимодействием с курицами", "tag": "Факт", "subject": "Артур"},'
        '{"decision": "defer", "text": "Артур выходил из игры", "tag": "Факт", "subject": "Артур"},'
        '{"decision": "defer", "text": "Артур покинул голосовой звонок", "tag": "Факт", "subject": "Артур"},'
        '{"decision": "defer", "text": "Артур ранее покидал голосовой чат", "tag": "Факт", "subject": "Артур"},'
        '{"decision": "defer", "text": "Артур знает местоположение скуфита", "tag": "Факт", "subject": "Arthur"},'
        '{"decision": "defer", "text": "Dev обращается к Артуру", "tag": "Факт", "subject": "Dev"},'
        '{"decision": "defer", "text": "Dev выходил из игры за пивом", "tag": "Факт", "subject": "Dev"},'
        '{"decision": "defer", "text": "Dev отходил за пивом", "tag": "Факт", "subject": "Dev"},'
        '{"decision": "defer", "text": "База Dev у болота на координатах -1000 500", "tag": "Факт", "subject": "Dev"},'
        '{"decision": "defer", "text": "Костян живёт в пещере на севере", "tag": "Факт", "subject": "Костян"}'
        "]}"
    )
    cands = _parse_core_candidates(raw)
    texts = [c.text for c in cands]
    assert texts == [
        "База Dev у болота на координатах -1000 500",
        "Костян живёт в пещере на севере",
    ]


def test_extract_core_candidates_skips_questions_and_adds_speaker_framing() -> None:
    router = _make_fake_router('{"items": [{"decision": "defer", "text": "База Dev у болота на -1000 500", "tag": "Факт", "subject": "Dev"}]}')

    for junk in (
        "артур петухи нападают что делать",
        "артур а ты помнишь почему ты ливнул со звонка",
        "алло артур",
        "артур смотри",
        "а что ты увидел конкретно",
        "какие квесты выполнять?",
    ):
        assert extract_core_candidates(router, junk, player="Dev") == []
    assert len(router.calls) == 0

    cands = extract_core_candidates(router, "артур я перенёс базу к болоту на -1000 500", player="Dev")
    assert len(router.calls) == 1
    user_msg = router.calls[0]["messages"][1]["content"]
    assert "Dev" in user_msg
    assert "«я» = Dev" in user_msg
    assert len(cands) == 1
    assert "База Dev" in cands[0].text


def test_recent_event_ledger_records_call_end_and_vision_notes_and_prunes() -> None:
    ledger = RecentEventLedger(window_sec=60.0)
    t0 = 1000.0
    ledger.record_note("call_end", "Бог А сбросил звонок с Dev (Dev молчал 45с)", player="Dev", now=t0)
    ledger.record_note("vision", "Экран Dev: крипер вплотную на снегу", player="Dev", now=t0 + 1)

    hint = ledger.format_factcheck_hint(["Dev"], now=t0 + 5)
    assert "сбросил звонок" in hint
    assert "крипер вплотную" in hint

    expired = ledger.format_factcheck_hint(["Dev"], now=t0 + 70)
    assert "сбросил звонок" not in expired
    assert "крипер" not in expired


def test_vision_memory_cache_scope_ttl_and_followup_detection() -> None:
    from app.vision_memory import VisionMemoryCache, is_vision_followup_query

    assert is_vision_followup_query("а что ты увидел конкретно") is True
    assert is_vision_followup_query("че там на экране было до этого") is True
    assert is_vision_followup_query("кого ты видел") is True
    assert is_vision_followup_query("где копать скуфит на глубине") is False
    assert is_vision_followup_query("как сделать дроблёнку") is False

    now = [500.0]
    cache = VisionMemoryCache(ttl_sec=60.0, clock=lambda: now[0])
    cache.store(player="Dev", scope=private_scope("Dev"), image_b64="QUJD", image_mime="image/jpeg", looking_at="Крипер")
    cache.set_caption(player="Dev", scope=private_scope("Dev"), caption="На снегу вплотную стоит крипер")

    # Strict scope isolation: private vision must NOT leak to global
    assert cache.get(player="Dev", scope=GLOBAL_SCOPE) is None
    snap = cache.get(player="Dev", scope=private_scope("Dev"))
    assert snap is not None
    assert snap.caption == "На снегу вплотную стоит крипер"

    # Global vision is readable from both global and private scopes
    cache.store(player="Dev", scope=GLOBAL_SCOPE, image_b64="WFla", image_mime="image/jpeg", looking_at="Крипер")
    assert cache.get(player="Dev", scope=GLOBAL_SCOPE) is not None
    assert cache.get(player="Dev", scope=private_scope("Dev")) is not None

    now[0] += 65.0
    assert cache.get(player="Dev", scope=GLOBAL_SCOPE) is None


def _setup_vision_test_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Any:
    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("RAG_ENABLED", "false")
    monkeypatch.setenv("LLM_ROUTES", "kilo:nvidia/nemotron-3.5-super-vl:free")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.setenv("AUTO_FACT_EXTRACTION", "false")
    monkeypatch.setenv("VOICE_ENABLED", "false")
    monkeypatch.setenv("VOICE_STT_ENABLED", "true")
    monkeypatch.setenv("VISION_MEMORY_CAPTION", "true")
    monkeypatch.setenv("VISION_LOOKBACK_TTL_SEC", "60")
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)

    from app import main as main_mod
    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings

    get_rag_settings.cache_clear()
    get_pipeline.cache_clear()
    main_mod._last_voice_reply_ts.clear()
    if hasattr(main_mod, "_vision_cache"):
        main_mod._vision_cache = None
    return main_mod


def test_vision_updates_followup_timer_caches_frame_and_recovers_on_followup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    main_mod = _setup_vision_test_env(monkeypatch, tmp_path)
    fake_jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"\xff\xd9"
    fake_b64 = base64.b64encode(fake_jpeg).decode("ascii")

    stream_calls: list[dict[str, Any]] = []
    detail_calls: list[dict[str, Any]] = []

    class _FakeRouter:
        ready = True

        def complete(self, messages: list[dict[str, Any]], **kwargs: Any) -> SimpleNamespace:
            return SimpleNamespace(
                content="В кадре зелёный крипер стоит прямо перед игроком на снегу.",
                model_used="fake:vision",
                latency_ms=10,
            )

    class _FakeBogA:
        def __init__(self) -> None:
            self.router = _FakeRouter()
            self.corpus = SimpleNamespace(
                lorebook=SimpleNamespace(resolve_nickname=lambda s: s, entities={}),
                soul_text="Ты Бог А",
            )
            self.model_id = "fake:boga"

        def observe_detailed(
            self,
            events: list[dict[str, Any]],
            online_players: list[str] | None = None,
            memory_block: str | None = None,
            **kwargs: Any,
        ) -> SimpleNamespace:
            detail_calls.append({"events": events, "kwargs": kwargs})
            return SimpleNamespace(
                reply="смотрю ща ебанет додик",
                model_used="fake:boga",
                stage="full",
                latency_ms=12,
                lorebook_entities=[],
                reticl_hits=0,
                temperature=0.7,
                events_text="vision",
            )

        def observe_stream(
            self,
            events: list[dict[str, Any]],
            online_players: list[str] | None = None,
            memory_block: str | None = None,
            **kwargs: Any,
        ):
            stream_calls.append({"events": events, "kwargs": kwargs})
            result_holder = kwargs.get("result_holder")
            reply = "крипер там был перед тобой прямо в упор"
            if isinstance(result_holder, dict):
                result_holder["result"] = SimpleNamespace(
                    reply=reply,
                    model_used="fake:boga",
                    stage="full",
                    latency_ms=11,
                    lorebook_entities=[],
                    reticl_hits=0,
                    temperature=0.7,
                    events_text="chat",
                )
            yield reply

    monkeypatch.setattr(
        main_mod,
        "get_voice_stt",
        lambda: SimpleNamespace(
            transcribe=lambda _wav: SimpleNamespace(
                text="а что ты увидел конкретно",
                model="fake-stt",
                latency_ms=15,
                error=None,
            )
        ),
    )

    fake_wav = b"RIFF" + b"\x00" * 4 + b"WAVE" + b"\x00" * 40
    with TestClient(main_mod.app) as client:
        monkeypatch.setattr(main_mod, "bog_arthur", _FakeBogA())
        # 1. Initial vision event -> updates _last_voice_reply_ts, caches frame, runs background captioner
        r1 = client.post(
            "/events",
            json={
                "online_players": ["Dev"],
                "events": [
                    {
                        "event_id": "v1",
                        "timestamp": time.time(),
                        "player": "Dev",
                        "type": "vision",
                        "payload": {"caption": "артур смотри", "image_b64": fake_b64, "looking_at": "Снег"},
                    }
                ],
            },
        )
        assert r1.status_code == 200
        assert "dev" in main_mod._last_voice_reply_ts

        # Let background caption task finish
        time.sleep(0.05)
        recent_texts = [t.text for t in main_mod.get_pipeline().session.recent(10, scope=GLOBAL_SCOPE)]
        assert any("крипер" in t.lower() for t in recent_texts)

        # 2. Immediate follow-up WITHOUT wake-word in /voice/input/stream
        r2 = client.post(
            "/voice/input/stream",
            json={
                "player": "Dev",
                "wav_b64": base64.b64encode(fake_wav).decode("ascii"),
                "mic_mode": "wake",
                "whispering": False,
                "online_players": ["Dev"],
            },
        )
        assert r2.status_code == 200
        assert '"reason": "follow_up"' in r2.text
        assert '"triggered": true' in r2.text
        assert len(stream_calls) == 1
        assert stream_calls[0]["kwargs"].get("image_b64") == fake_b64
        hints_joined = "\n".join(stream_calls[0]["kwargs"].get("dynamic_hints") or [])
        assert "крипер" in hints_joined.lower()

        # 3. Also verify text /events question within 60s receives cached screenshot + caption
        r3 = client.post(
            "/events",
            json={
                "online_players": ["Dev"],
                "events": [
                    {
                        "event_id": "c1",
                        "timestamp": time.time(),
                        "player": "Dev",
                        "type": "chat",
                        "payload": {"message": "Артур, что ты увидел на экране?"},
                    }
                ],
            },
        )
        assert r3.status_code == 200
        assert len(detail_calls) == 2
        assert detail_calls[1]["kwargs"].get("image_b64") == fake_b64


def test_vision_followup_window_extends_for_tts_playback_duration(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    main_mod = _setup_vision_test_env(monkeypatch, tmp_path)
    monkeypatch.setenv("VOICE_ENABLED", "true")
    monkeypatch.setenv("VISION_MEMORY_CAPTION", "false")
    fake_jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"\xff\xd9"
    fake_b64 = base64.b64encode(fake_jpeg).decode("ascii")

    class _FakeVoiceSvc:
        def is_active(self) -> bool:
            return True

        async def synthesize(self, text: str, **kwargs: Any) -> SimpleNamespace:
            return SimpleNamespace(
                pcm=b"\x01\x02" * 240,
                sample_rate=24000,
                voice="Orus",
                model="gemini-4-live",
                duration_s=8.5,
                ttfa_ms=50,
                latency_ms=80,
                error=None,
            )

    class _FakeBogA:
        router = _make_fake_router()
        corpus = SimpleNamespace(
            lorebook=SimpleNamespace(resolve_nickname=lambda s: s, entities={}),
            soul_text="Ты Бог А",
        )
        model_id = "fake:boga"

        def observe_detailed(self, events: list[dict[str, Any]], *args: Any, **kwargs: Any) -> SimpleNamespace:
            return SimpleNamespace(
                reply="это овца додик",
                model_used="fake:boga",
                stage="full",
                latency_ms=10,
                lorebook_entities=[],
                reticl_hits=0,
                temperature=0.7,
                events_text="vision",
            )

    monkeypatch.setattr(main_mod, "get_live_voice", lambda: _FakeVoiceSvc())
    before = time.time()
    with TestClient(main_mod.app) as client:
        monkeypatch.setattr(main_mod, "bog_arthur", _FakeBogA())
        r = client.post(
            "/events",
            json={
                "online_players": ["Dev"],
                "events": [
                    {
                        "event_id": "v-tts",
                        "timestamp": before,
                        "player": "Dev",
                        "type": "vision",
                        "payload": {"caption": "артур смотри", "image_b64": fake_b64},
                    }
                ],
            },
        )
        assert r.status_code == 200
        assert main_mod._last_voice_reply_ts["dev"] >= before + 8.0


def test_multiframe_vision_cache_retains_three_frames_180s_and_matches_sheep_followup() -> None:
    from app.vision_memory import DEFAULT_VISION_LOOKBACK_TTL_SEC, VisionMemoryCache, is_vision_followup_query

    assert DEFAULT_VISION_LOOKBACK_TTL_SEC == 180.0
    for q in (
        "а что там было справа не помнишь",
        "а какого она цвета",
        "какого она цвета артур",
        "а что ты увидел только что какая овца цветом была",
        "артура в последний раз ты овцу какого цвета видел и когда",
    ):
        assert is_vision_followup_query(q) is True, q

    for q in ("где копать скуфит", "артур петухи нападают что делать"):
        assert is_vision_followup_query(q) is False, q

    now = [1000.0]
    cache = VisionMemoryCache(clock=lambda: now[0])
    assert cache.ttl_sec == 180.0

    cache.store(player="Dev", scope=GLOBAL_SCOPE, image_b64="f1", looking_at="Нефть")
    now[0] += 10.0
    cache.store(player="Dev", scope=GLOBAL_SCOPE, image_b64="f2", looking_at="Кабель")
    now[0] += 10.0
    cache.store(player="Dev", scope=GLOBAL_SCOPE, image_b64="f3", looking_at="Снег")
    now[0] += 10.0
    cache.store(player="Dev", scope=GLOBAL_SCOPE, image_b64="f4", looking_at="Овца")
    cache.set_reply_hint(player="Dev", scope=GLOBAL_SCOPE, reply_hint="опять овца белая")

    recent = cache.recent(player="Dev", scope=GLOBAL_SCOPE)
    assert [s.image_b64 for s in recent] == ["f2", "f3", "f4"]
    latest = cache.get(player="Dev", scope=GLOBAL_SCOPE)
    assert latest is not None and latest.image_b64 == "f4"
    assert latest.reply_hint == "опять овца белая"

    now[0] += 175.0  # f2 (195s) & f3 (185s) expired (>180s), f4 was at 1030 -> now=1205 (175s) still valid!
    recent_later = cache.recent(player="Dev", scope=GLOBAL_SCOPE)
    assert [s.image_b64 for s in recent_later] == ["f4"]
    now[0] += 10.0  # 185s -> expired
    assert cache.recent(player="Dev", scope=GLOBAL_SCOPE) == []


def test_split_boga_address_and_interrogative_utterance() -> None:
    from app.security import is_interrogative_utterance, split_boga_address

    assert split_boga_address("артур ты в последний раз видел овцу или крипера") == (
        True,
        "ты в последний раз видел овцу или крипера",
    )
    assert split_boga_address("артур артур а что там было справа") == (True, "а что там было справа")
    assert split_boga_address("артур я перенёс базу к болоту на -1000 500") == (
        True,
        "я перенёс базу к болоту на -1000 500",
    )
    assert split_boga_address("артур, артур убил крипера") == (True, "артур убил крипера")
    assert split_boga_address("артур смотри") == (True, "смотри")
    assert split_boga_address("алло артур") == (True, "")
    assert split_boga_address("какого она цвета артур") == (True, "какого она цвета")
    assert split_boga_address("я иду к артуру") == (False, "я иду к артуру")
    assert split_boga_address("артур убил крипера") == (False, "артур убил крипера")
    assert split_boga_address("артур только что сломал кабель") == (False, "артур только что сломал кабель")
    assert split_boga_address("артур копает блоки рядом") == (False, "артур копает блоки рядом")

    for q in (
        "ты в последний раз видел овцу или крипера",
        "какого он цвета",
        "где скуфит",
        "арсен умер?",
    ):
        assert is_interrogative_utterance(q) is True, q

    for stmt in (
        "артур убил крипера",
        "арсен опять кабель спалил",
        "арсен уебище ломает блоки тут рядом специально",
        "я говорю арсен убил медведя здесь в игре",
    ):
        assert is_interrogative_utterance(stmt) is False, stmt


def test_query_dependent_frame_selection_lookback_hint_and_minor_filters() -> None:
    from app.bog_a import BogA
    from app.corpus import CorpusBundle, LorebookResolver
    from app.router import LLMRouter, RouteSpec
    from app.vision_memory import VisionMemoryCache, select_frame_for_query

    now = [1000.0]
    cache = VisionMemoryCache(clock=lambda: now[0])
    cache.store(player="Dev", scope=GLOBAL_SCOPE, image_b64="grass-b64", looking_at="Трава")
    cache.set_caption(player="Dev", scope=GLOBAL_SCOPE, caption="Зеленая трава на земле")
    now[0] += 10.0
    cache.store(player="Dev", scope=GLOBAL_SCOPE, image_b64="pig-b64", looking_at="Свинья")
    cache.set_caption(player="Dev", scope=GLOBAL_SCOPE, caption="Розовая свинья стоит на снегу")

    frames = cache.recent(player="Dev", scope=GLOBAL_SCOPE)
    assert [f.image_b64 for f in frames] == ["grass-b64", "pig-b64"]

    # Entity-specific recall selects matching earlier grass frame, NOT latest pig frame!
    picked_grass = select_frame_for_query(frames, "видел траву")
    assert picked_grass is not None and picked_grass.image_b64 == "grass-b64"
    picked_grass2 = cache.select_for_query(player="Dev", scope=GLOBAL_SCOPE, query_text="артур ты видел траву и какого она цвета")
    assert picked_grass2 is not None and picked_grass2.image_b64 == "grass-b64"

    # Generic question falls back to latest frame (pig)
    picked_latest = cache.select_for_query(player="Dev", scope=GLOBAL_SCOPE, query_text="какого она цвета")
    assert picked_latest is not None and picked_latest.image_b64 == "pig-b64"

    # BogA skips fresh-screenshot directive when dynamic_hints already contains look-back cue
    seen_prompts: list[str] = []
    router = LLMRouter([RouteSpec(provider="kilo", model_id="fake")])
    router.call_route = lambda route, msgs, **kw: (  # type: ignore[method-assign]
        seen_prompts.append(msgs[-1]["content"][0]["text"] if isinstance(msgs[-1]["content"], list) else msgs[-1]["content"])
        or SimpleNamespace(content="зеленая трава", route_key="kilo:fake", provider="kilo", model_used="kilo:fake", latency_ms=5)
    )
    corpus = CorpusBundle(
        corpus_dir=None,
        soul_text="Ты Бог А",
        soul_source="test",
        author_note="",
        fewshots=[],
        lorebook=LorebookResolver(),
        reticl=None,
        reticl_k=0,
    )
    bog = BogA(router=router, corpus=corpus, n_fewshots=0)
    bog.observe_detailed(
        [{"player": "Dev", "type": "chat", "payload": {"message": "видел траву?"}}],
        online_players=["Dev"],
        dynamic_hints=["[ВОПРОС ПО НЕДАВНЕМУ СКРИНШОТУ] Ответь строго по вопросу."],
        image_b64="grass-b64",
    )
    assert seen_prompts and "тебе прислали скрин из игры" not in seen_prompts[0]

    # Cave anchor in dossier + ephemeral miner chatter in extract
    ledger = RecentEventLedger(window_sec=900.0)
    contradiction = ledger.detect_contradictions(
        [{"player": "Dev", "type": "chat", "payload": {"message": "артур копает в пещере"}}],
        ["Dev"],
        known_players=["Dev", "Артур"],
    )
    assert "[ПРОТИВОРЕЧИЕ" in contradiction

    cands = _parse_core_candidates(
        '{"items": [{"decision": "defer", "text": "Игрок Сеча находится в шахте", "tag": "Факт", "subject": "Сеча"}]}'
    )
    assert cands == []


def test_present_tense_vs_past_vision_spatial_staleness_and_skip_guard(monkeypatch) -> None:
    import app.main as main_mod
    from app.vision_memory import (
        VisionMemoryCache,
        is_snapshot_spatially_stale,
        is_vision_followup_query,
    )

    # Present-tense questions must NOT be misclassified as retrospective follow-ups
    for present_q in ("а что именно на экране", "что сейчас на экране", "смотри сейчас куда я смотрю", "на что я смотрю"):
        assert is_vision_followup_query(present_q) is False, present_q
    # Retrospective questions stay True
    for past_q in (
        "че там на экране было до этого",
        "а что ты увидел конкретно",
        "кого ты видел",
        "артура в последний раз ты овцу какого цвета видел и когда",
    ):
        assert is_vision_followup_query(past_q) is True, past_q

    cache = VisionMemoryCache()
    snap = cache.store(
        player="Dev",
        scope=GLOBAL_SCOPE,
        image_b64="old-snow-jpg",
        looking_at="minecraft:snow_block",
        caption="Смотришь в окно на снег",
        pos=[0, 64, 0],
        biome="minecraft:snowy_taiga",
    )
    assert snap is not None
    assert is_snapshot_spatially_stale(snap, current_pos=[3, 64, 2], current_biome="minecraft:snowy_taiga") is False
    assert is_snapshot_spatially_stale(snap, current_pos=[50, 64, 0], current_biome="minecraft:meadow") is True
    assert is_snapshot_spatially_stale(snap, current_pos=[25, 64, 0], current_biome="minecraft:snowy_taiga") is True

    monkeypatch.setattr(main_mod, "_vision_cache", cache)
    # Moving 50 blocks + changing biome prevents attaching old snow screenshot on present-tense queries
    b64, _, hint = main_mod._resolve_vision_lookback(
        "Dev",
        GLOBAL_SCOPE,
        "а что именно на экране",
        current_pos=[50, 64, 0],
        current_biome="minecraft:meadow",
    )
    assert b64 is None
    assert "УСТАРЕЛО" in hint or "СМЕНИЛ МЕСТО" in hint

    # Cooldown/timeout skip explicitly blocks attaching stale frame even if still standing nearby
    b64_cd, _, hint_cd = main_mod._resolve_vision_lookback(
        "Dev",
        GLOBAL_SCOPE,
        "смотри сейчас",
        current_pos=[0, 64, 0],
        current_biome="minecraft:snowy_taiga",
        vision_skipped="cooldown",
    )
    assert b64_cd is None
    assert "НОВОГО СКРИНА НЕТ" in hint_cd


def test_aggregated_entities_perspective_archive_gating_recency_and_vision_embed_fallback(
    tmp_path, monkeypatch
) -> None:
    import time
    from app.guide import GameGuide, format_scene_telemetry
    from app.main import VoiceInputRequest
    import app.rag.pipeline as pipe_mod
    from app.rag.retriever import Retriever
    from app.rag.sqlite_store import SqliteMemoryStore
    from app.vision_memory import is_vision_followup_query

    # 1. Aggregated nearby_entities formatting (dict -> clean counts, no raw dicts)
    entities = [
        {"id": "minecraft:pig", "name": "Свинья", "dist": 9.5},
        {"id": "minecraft:cow", "name": "Корова", "dist": 12.5},
        {"id": "minecraft:pig", "name": "Свинья", "dist": 15.0},
    ]
    g = GameGuide.__new__(GameGuide)
    g.chapters = []
    ctx = g.build_guide_context("какие животные рядом", {"nearby_entities": entities})
    assert "Свинья x2" in ctx and "Корова x1" in ctx
    assert "{'id':" not in ctx
    _, _, _, scene_txt = format_scene_telemetry({"nearby_entities": entities})
    assert "Свинья x2" in scene_txt and "{'id':" not in scene_txt

    # 2. Perspective follow-up triggers attach non-stale RAM frame
    assert is_vision_followup_query("перспективы ты меня видишь от первого лица") is True
    assert is_vision_followup_query("с какой перспективы ты меня видишь") is True

    # 3. Retriever gates vision archive by default & SQLite applies recency preference
    db = SqliteMemoryStore(tmp_path / "m.db", vec_enabled=False)
    now = time.time()
    db.add_vision(
        player="Dev",
        scope=GLOBAL_SCOPE,
        ts=now - 3600.0,
        biome="minecraft:snowy_slopes",
        caption="Снежная гора старый кадр",
        scene_text="снег горы",
    )
    db.add_vision(
        player="Dev",
        scope=GLOBAL_SCOPE,
        ts=now - 5.0,
        biome="minecraft:plains",
        caption="Снежная гора свежий кадр в plains",
        scene_text="снег горы свежий",
    )
    ret = Retriever(db)
    no_arch = ret.retrieve("перспективы ты меня видишь", scope=GLOBAL_SCOPE, allow_vector=False)
    assert no_arch.vision == []
    with_arch = ret.retrieve(
        "снег горы",
        scope=GLOBAL_SCOPE,
        allow_vector=False,
        include_vision_archive=True,
    )
    assert len(with_arch.vision) == 2
    assert "свежий" in (with_arch.vision[0].get("caption") or "")
    db.close()

    # 4. VoiceInputRequest accepts guide_snapshot
    req = VoiceInputRequest(
        player="Dev",
        wav_b64="AAAA",
        guide_snapshot={"biome": "minecraft:plains", "nearby_entities": entities},
    )
    assert req.guide_snapshot is not None and req.guide_snapshot["biome"] == "minecraft:plains"

    # 5. _schedule_vision_vector falls back to embed_query when embed_multimodal fails/times out
    pipe = pipe_mod.RagPipeline()

    class StubStore:
        vec_ready = True

        def __init__(self) -> None:
            self.calls: list[tuple[int, str, list[float]]] = []

        def set_vision_vector(self, vid: int, scope: str, vec: list[float]) -> None:
            self.calls.append((vid, scope, vec))

    class DirectExec:
        def submit(self, fn):
            fn()

    stub = StubStore()
    pipe.store = stub  # type: ignore[assignment]
    pipe.semantic_ready = True
    pipe._vec_executor = DirectExec()  # type: ignore[assignment]
    monkeypatch.setattr(pipe_mod, "embed_multimodal", lambda *a, **kw: (_ for _ in ()).throw(TimeoutError("vpn timeout")))
    monkeypatch.setattr(pipe_mod, "embed_query", lambda text: [0.42, 0.24])
    pipe._schedule_vision_vector(7, GLOBAL_SCOPE, "подпись сцены", b"fakejpeg")
    assert stub.calls == [(7, GLOBAL_SCOPE, [0.42, 0.24])]


def test_hotbar_slots_are_listed_explicitly_for_slot_questions() -> None:
    from app.guide import GameGuide

    hotbar = [{"slot": i, "empty": True} for i in range(1, 10)]
    hotbar[0] = {"slot": 1, "name": "Яйцо призыва", "count": 1}
    hotbar[2] = {"slot": 3, "name": "Электрокусачки", "count": 1}
    hotbar[7] = {"slot": 8, "name": "Батарейка", "count": 64}
    g = GameGuide.__new__(GameGuide)
    g.chapters = []
    ctx = g.build_guide_context("что у меня в третьем слоте", {"hotbar": hotbar, "selected_slot": 3})
    assert "3=Электрокусачки" in ctx
    assert "8=Батарейка x64" in ctx
    assert "9=пусто" in ctx
    assert "выбран слот 3" in ctx
    assert "слот" in ctx.lower() and "не по картинке" in ctx.lower()


