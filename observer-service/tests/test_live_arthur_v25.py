"""TDD tests for Live Arthur v2.5: anti-repeat, MoodEngine, ProactiveArbiter, PlayerDossier, /feedback, /boga/*."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.bog_a import BogA, format_game_event
from app.corpus import CorpusBundle, LorebookResolver
from app.dossier import PlayerDossierStore
from app.persona_state import AntiRepeatTracker, MoodEngine, ProactiveArbiter
from app.router import LLMRouter, RouteResult, RouteSpec
from app.trajectories import TrajectoryLogger


class SpyRouter(LLMRouter):
    def __init__(self, reply: str = "ну и база\nопять кабель сгорел") -> None:
        super().__init__(routes=[RouteSpec("openrouter", "meta/muse-ember-1.1:free")])
        self.reply = reply
        self.calls: list[dict[str, Any]] = []

    def call_route(
        self,
        route: RouteSpec,
        messages: list[dict[str, str]],
        *,
        temperature: float = 1.0,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
    ) -> RouteResult:
        self.calls.append({"route": route.key, "messages": messages, "temperature": temperature})
        return RouteResult(
            content=self.reply,
            route_key=route.key,
            provider=route.provider,
            model_used=route.model_id,
            latency_ms=12,
        )


def test_anti_repeat_detects_overused_openings() -> None:
    tracker = AntiRepeatTracker(maxlen=8)
    assert tracker.build_hint() == ""

    tracker.record("ахах сам на себя вкатил\nпатит ска")
    # Single opening is fine, still warn not to repeat exact last opener if repeated twice
    tracker.record("ахаха опять кабель спалил\nкрасава")
    hint = tracker.build_hint()
    assert "АНТИ-ПОВТОР" in hint
    assert "ахах" in hint.lower()
    # Regression: snapshot() after >= 2 replies must not deadlock
    snap = tracker.snapshot()
    assert snap["window"] == 2
    assert snap["active_hint"] is True


def test_mood_engine_shifts_on_events_and_persists(tmp_path: Path) -> None:
    path = tmp_path / "mood.json"
    engine = MoodEngine(persist_path=path)
    engine.set_mood("pot", intensity=0.5)

    # Counter-phase: player burns cables -> Bog A shifts to 'ugar' (Угар)
    shift = engine.on_events([{"type": "tilt_discharge", "player": "Dev", "payload": {"cables_melted": 2}}])
    assert engine.state.current == "ugar"
    assert shift == "pot->ugar"
    prompt_line = engine.prompt_hint()
    assert "РЕЖИМ БОГА А: Угар" in prompt_line

    # Reload from disk preserves mood
    reloaded = MoodEngine(persist_path=path)
    assert reloaded.state.current == "ugar"

    # F8 report shifts to 'no_sweat' (Не потеем)
    engine.on_events([{"type": "player_report", "player": "Dev", "payload": {"target": "Arsen"}}])
    assert engine.state.current == "no_sweat"
    assert "да мне ваще похуй / реально" in engine.prompt_hint()

    # Quest milestone (players chilling/progressing) -> counter-phase 'pot' (Пот)
    engine.on_events([{"type": "quest_milestone", "player": "Dev", "payload": {"kind": "quest"}}])
    assert engine.state.current == "pot"

    # Mishap spree -> icy 'pohui' (Ваще похуй)
    engine.on_events([{"type": "server_pulse", "player": "server", "payload": {"anchor": {"kind": "mishap_spree", "count": 3}}}])
    assert engine.state.current == "pohui"
    assert "ваще пох / сгорело нахуй" in engine.prompt_hint()


def test_proactive_arbiter_gates_silence_dedup_and_cooldown() -> None:
    now = 1_700_000_000.0
    arbiter = ProactiveArbiter(
        min_silence_sec=900.0,
        min_proactive_interval_sec=1080.0,
        reason_dedup_sec=2700.0,
    )
    arbiter.record_activity(now - 200.0)  # recent chat only 3m ago

    # 1) Too recent chat -> blocked
    dec1 = arbiter.evaluate(
        anchors=[{"kind": "player_afk", "player": "Arsen", "minutes": 12}],
        online_players=["Dev", "Arsen"],
        now=now,
    )
    assert not dec1.allowed
    assert dec1.reason == "recent_activity"

    # 2) Quiet for 16m + valid anchor -> allowed!
    dec2 = arbiter.evaluate(
        anchors=[{"kind": "player_afk", "player": "Arsen", "minutes": 14}],
        online_players=["Dev", "Arsen"],
        now=now + 800.0,
    )
    assert dec2.allowed
    assert dec2.anchor is not None
    assert dec2.anchor["kind"] == "player_afk"
    arbiter.record_proactive_sent("player_afk", now=now + 800.0)

    # 3) Immediately another pulse -> blocked by proactive cooldown
    dec3 = arbiter.evaluate(
        anchors=[{"kind": "chat_silence", "minutes": 20}],
        online_players=["Dev", "Arsen"],
        now=now + 900.0,
    )
    assert not dec3.allowed
    assert dec3.reason == "proactive_cooldown"

    # 4) After 20m, same anchor kind still deduped, but different anchor kind allowed
    dec4 = arbiter.evaluate(
        anchors=[{"kind": "player_afk", "player": "Arsen", "minutes": 34}],
        online_players=["Dev", "Arsen"],
        now=now + 800.0 + 1200.0,
    )
    assert not dec4.allowed
    assert dec4.reason == "all_anchors_deduped"

    dec5 = arbiter.evaluate(
        anchors=[{"kind": "mishap_spree", "count": 3}],
        online_players=["Dev", "Arsen"],
        now=now + 800.0 + 1200.0,
    )
    assert dec5.allowed
    assert dec5.anchor is not None and dec5.anchor["kind"] == "mishap_spree"


def test_player_dossier_persists_and_formats_only_active_players(tmp_path: Path) -> None:
    path = tmp_path / "dossiers.json"
    store = PlayerDossierStore(persist_path=path)

    store.record_events(
        [
            {"type": "death", "player": "ArsenMC", "payload": {"cause": "lava"}},
            {
                "type": "player_report",
                "player": "Dev",
                "payload": {
                    "reporter": "Dev",
                    "target": "ArsenMC",
                    "reasons": ["Потел за ММР"],
                },
            },
            {
                "type": "tilt_discharge",
                "player": "ArsenMC",
                "payload": {
                    "machine": "ЧПУ-станок (LV)",
                    "cables_melted": 2,
                    "gear_exploded": 1,
                    "nearest_player": "ArsenMC",
                },
            },
            {
                "type": "quest_milestone",
                "player": "Dev",
                "payload": {"kind": "quest", "quest_title": "1.1 · Скуфит из Земли"},
            },
        ],
        resolve_name=lambda n: {"ArsenMC": "Арсен", "Dev": "Костян"}.get(n, n),
    )

    reloaded = PlayerDossierStore(persist_path=path)
    arsen_block = reloaded.format_for_players(["Арсен"])
    assert "Арсен" in arsen_block
    assert "смертей 1" in arsen_block
    assert "рапортов на него 1" in arsen_block
    assert "кабелей 2" in arsen_block
    # Inactive player not injected
    assert "Костян" not in arsen_block


def test_server_pulse_formats_clean_russian() -> None:
    line, players = format_game_event(
        "server_pulse",
        "server",
        {"anchor": {"kind": "player_afk", "player": "ArsenMC", "minutes": 14}},
        resolve_name=lambda n: {"ArsenMC": "Арсен"}.get(n, n),
    )
    assert "пульс сервера" in line
    assert "Арсен" in line
    assert "14" in line
    assert "Арсен" in players


def test_boga_injects_dynamic_hints_without_changing_static_system_prefix() -> None:
    lore = LorebookResolver(entities_data={}, nicknames_data={})
    corpus = CorpusBundle(
        corpus_dir=None,
        soul_text="ты артур.",
        soul_source="test",
        author_note="отвечай кратко",
        fewshots=[],
        lorebook=lore,
        reticl=None,
        reticl_k=0,
    )
    router = SpyRouter()
    bog = BogA(router=router, corpus=corpus, n_fewshots=0)
    prefix_before = bog.system

    bog.observe_detailed(
        events=[{"type": "chat", "player": "Dev", "payload": {"message": "здарова"}}],
        online_players=["Dev"],
        dynamic_hints=[
            "[НАСТРОЕНИЕ] на кураже",
            "[АНТИ-ПОВТОР] не начинай с «ахах»",
            "[ДОСЬЕ ИГРОКОВ]\n- Арсен: смертей 3",
        ],
    )

    assert bog.system == prefix_before
    last_user = router.calls[-1]["messages"][-1]["content"]
    assert "[НАСТРОЕНИЕ]" in last_user
    assert "[АНТИ-ПОВТОР]" in last_user
    assert "[ДОСЬЕ ИГРОКОВ]" in last_user


def test_trajectory_logger_latest_and_rated_by(tmp_path: Path) -> None:
    tl = TrajectoryLogger(tmp_path)
    rid = tl.log_turn(
        events_text="Dev: привет",
        reply="здарова",
        model_used="test",
        stage="full",
        latency_ms=10,
    )
    assert tl.last_reply_id == rid

    rec = tl.rate_reply("latest", "bad", ideal_rewrite="ну здарова че надо", rated_by="Dev")
    assert rec["reply_id"] == rid
    assert rec["rating"] == "bad"
    assert rec["ideal_rewrite"] == "ну здарова че надо"
    assert rec["rated_by"] == "Dev"

    saved_lines = (tmp_path / "ratings.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(saved_lines) == 1
    assert json.loads(saved_lines[0])["rated_by"] == "Dev"


def test_fastapi_v25_endpoints_feedback_status_dream_and_pulse_gate(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("RAG_ENABLED", "false")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)

    from app import main as m
    from app.rag.settings import get_rag_settings

    get_rag_settings.cache_clear()
    lore = LorebookResolver(entities_data={}, nicknames_data={"Dev": "Костян"})
    corpus = CorpusBundle(
        corpus_dir=None,
        soul_text="ты артур.",
        soul_source="test",
        author_note="отвечай кратко",
        fewshots=[],
        lorebook=lore,
        reticl=None,
        reticl_k=0,
    )
    spy = SpyRouter(reply="че опять стоишь\nкопай давай")
    monkeypatch.setattr(m, "bog_arthur", BogA(router=spy, corpus=corpus, n_fewshots=0))
    monkeypatch.setattr(m, "trajectory_logger", TrajectoryLogger(tmp_path))
    monkeypatch.setattr(m, "anti_repeat", AntiRepeatTracker())
    monkeypatch.setattr(m, "mood_engine", MoodEngine(persist_path=tmp_path / "mood.json"))
    monkeypatch.setattr(
        m,
        "proactive_arbiter",
        ProactiveArbiter(min_silence_sec=600.0, min_proactive_interval_sec=600.0, reason_dedup_sec=1800.0),
    )
    monkeypatch.setattr(m, "dossier_store", PlayerDossierStore(persist_path=tmp_path / "dossiers.json"))

    pipe = m.get_pipeline()
    pipe.startup()

    client = TestClient(m.app)

    # 1) Normal chat event records activity + logs trajectory
    r_chat = client.post(
        "/events",
        json={
            "events": [
                {
                    "event_id": "e1",
                    "timestamp": time.time(),
                    "player": "Dev",
                    "type": "chat",
                    "payload": {"message": "здарова бог а"},
                }
            ],
            "online_players": ["Dev"],
        },
    )
    assert r_chat.status_code == 200
    assert r_chat.json()["comment"] is not None
    assert len(spy.calls) == 1

    # 2) Immediate server_pulse right after chat must be GATED (0 extra LLM calls!)
    r_pulse_blocked = client.post(
        "/events",
        json={
            "events": [
                {
                    "event_id": "p1",
                    "timestamp": time.time(),
                    "player": "server",
                    "type": "server_pulse",
                    "payload": {"anchors": [{"kind": "chat_silence", "minutes": 16}]},
                }
            ],
            "online_players": ["Dev"],
        },
    )
    assert r_pulse_blocked.status_code == 200
    assert r_pulse_blocked.json()["comment"] is None
    assert len(spy.calls) == 1  # untouched!

    # 3) /feedback rates latest reply offline with rated_by
    r_fb = client.post(
        "/feedback",
        json={"rating": "good", "rated_by": "Dev"},
    )
    assert r_fb.status_code == 200
    assert r_fb.json()["ok"] is True
    assert r_fb.json()["rating"] == "good"

    # 4) /boga/status returns mood, memory, dossiers
    r_st = client.get("/boga/status")
    assert r_st.status_code == 200
    st_json = r_st.json()
    assert "mood" in st_json
    assert "t1_count" in st_json
    assert "dossiers" in st_json

    # 5) /boga/dream runs cleanly
    r_dr = client.post("/boga/dream", json={"dry_run": True})
    assert r_dr.status_code == 200
    assert r_dr.json()["ok"] is True

    # 6) /boga/mood switches canonical mode
    r_mood = client.post("/boga/mood", json={"mood": "pohui"})
    assert r_mood.status_code == 200
    assert r_mood.json()["mood"]["code"] == "pohui"
    assert r_mood.json()["mood"]["label"] == "Ваще похуй"
