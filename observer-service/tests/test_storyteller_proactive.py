"""Vertical TDD tests for Phase 1 StorytellerPacer, BogIntervention, per-player Poisson ProactiveArbiter & DM routing."""

from __future__ import annotations

import random


def test_storyteller_plans_intervention_with_relation_tone_and_on_off_cooloff() -> None:
    from app.storyteller import BogIntervention, compute_relation_tone, plan_intervention

    assert compute_relation_tone({"respect": 0.8, "annoyance": 0.1, "trust": 0.75}) == "warm"
    assert compute_relation_tone({"respect": 0.5, "annoyance": 0.5, "trust": 0.4}) == "prickly"
    assert compute_relation_tone({"respect": 0.2, "annoyance": 0.8, "trust": 0.2}) == "hostile"
    assert compute_relation_tone(None) == "neutral"

    # Warm relation + low_vitals -> boon care nudge in DM
    boon = plan_intervention(
        {"kind": "low_vitals", "player": "Dev", "hp": 4.0, "max_hp": 20.0, "food": 2},
        target_player="Dev",
        relation={"respect": 0.8, "annoyance": 0.1, "trust": 0.75, "labels": ["инженер"]},
        mood_code="ugar",
        recent_kinds=[],
    )
    assert isinstance(boon, BogIntervention)
    assert boon.kind == "boon"
    assert boon.channel == "DM"
    assert boon.relation_tone == "warm"
    assert boon.target_player == "Dev"

    # Hostile + single_mishap -> karma
    karma = plan_intervention(
        {"kind": "single_mishap", "player": "Arsen", "detail": "спалил кабель"},
        target_player="Arsen",
        relation={"respect": 0.2, "annoyance": 0.8, "trust": 0.2},
        mood_code="pohui",
        recent_kinds=["banter"],
    )
    assert karma.kind == "karma"
    assert karma.relation_tone == "hostile"

    # RimWorld On/Off cooloff: after 2 consecutive harsh interventions ('karma'/'prank'), ease off!
    cooloff = plan_intervention(
        {"kind": "single_mishap", "player": "Arsen", "detail": "опять встал станок"},
        target_player="Arsen",
        relation={"respect": 0.3, "annoyance": 0.75, "trust": 0.25},
        mood_code="pohui",
        recent_kinds=["karma", "prank"],
    )
    assert cooloff.kind == "banter"


def test_proactive_arbiter_per_player_poisson_urgent_bypass_and_commit_on_send() -> None:
    from app.persona_state import ProactiveArbiter

    now = 1_700_000_000.0
    rng = random.Random(42)
    arbiter = ProactiveArbiter(
        min_silence_sec=360.0,
        min_proactive_interval_sec=600.0,
        reason_dedup_sec=2700.0,
        global_min_spacing_sec=180.0,
        urgent_min_silence_sec=120.0,
        urgent_min_interval_sec=300.0,
        max_ceiling_sec=1500.0,
        poisson_window=True,
        rng=rng,
    )

    # Dev chatted recently (3m ago), Arsen has been silent (15m ago) -> Arsen is STILL eligible!
    arbiter.record_activity(now - 180.0, player="Dev")
    arbiter.record_activity(now - 900.0, player="Arsen")

    dec_dev_blocked = arbiter.evaluate(
        anchors=[{"kind": "player_afk", "player": "Dev", "minutes": 11}],
        online_players=["Dev", "Arsen"],
        now=now,
    )
    assert not dec_dev_blocked.allowed
    assert dec_dev_blocked.reason == "recent_activity"

    # Pity ceiling guarantees firing once elapsed >= max_ceiling_sec (25m+)
    dec_arsen = arbiter.evaluate(
        anchors=[{"kind": "player_afk", "player": "Arsen", "minutes": 30}],
        online_players=["Dev", "Arsen"],
        now=now + 1000.0,  # last activity Arsen was at now-900 -> 1900s silence > 1500s ceiling
    )
    assert dec_arsen.allowed
    assert dec_arsen.anchor is not None
    assert dec_arsen.anchor["player"] == "Arsen"

    # Before commit (simulate LLM SKIP / failure), budget must NOT be spent
    assert arbiter.total_sent == 0
    dec_arsen_retry = arbiter.evaluate(
        anchors=[{"kind": "player_afk", "player": "Arsen", "minutes": 30}],
        online_players=["Dev", "Arsen"],
        now=now + 1005.0,
    )
    assert dec_arsen_retry.allowed

    # Now commit send to Arsen
    arbiter.record_proactive_sent("player_afk", player="Arsen", intervention_kind="banter", now=now + 1005.0)
    assert arbiter.total_sent == 1

    # Global 3-minute anti-flood blocks urgent low_vitals for Dev at +60s
    dec_flood = arbiter.evaluate(
        anchors=[{"kind": "low_vitals", "player": "Dev", "hp": 4.0, "max_hp": 20.0, "food": 2}],
        online_players=["Dev", "Arsen"],
        now=now + 1065.0,
    )
    assert not dec_flood.allowed
    assert dec_flood.reason == "global_spacing"

    # After 3m global spacing & >2m Dev silence (now - 180 -> +1200s elapsed), urgent low_vitals bypasses 10m normal interval!
    dec_urgent = arbiter.evaluate(
        anchors=[{"kind": "low_vitals", "player": "Dev", "hp": 4.0, "max_hp": 20.0, "food": 2}],
        online_players=["Dev", "Arsen"],
        now=now + 1205.0,
    )
    assert dec_urgent.allowed
    assert dec_urgent.anchor is not None and dec_urgent.anchor["kind"] == "low_vitals"

    # Quiet proactive mode blocks casual AFK/auto_peek but allows urgent/memory_followup
    dec_quiet_blocked = arbiter.evaluate(
        anchors=[{"kind": "auto_peek", "player": "Dev", "proactive_mode": "quiet"}],
        online_players=["Dev", "Arsen"],
        now=now + 2000.0,
    )
    assert not dec_quiet_blocked.allowed

    dec_off = arbiter.evaluate(
        anchors=[{"kind": "low_vitals", "player": "Dev", "proactive_mode": "off"}],
        online_players=["Dev", "Arsen"],
        now=now + 2000.0,
    )
    assert not dec_off.allowed


def test_memory_followup_picks_old_unresolved_fact_over_fresh(monkeypatch, tmp_path) -> None:
    import time

    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("RAG_ENABLED", "true")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    get_rag_settings.cache_clear()
    get_pipeline.cache_clear()
    pipe = get_pipeline()
    pipe.startup()
    assert pipe.facts is not None

    pipe.remember_fact("только что нашёл железо", origin="auto", player="Dev", tier="T2", scope="private:dev")
    pipe.remember_fact("хочу достроить домну LV на базе", origin="explicit", player="Dev", tier="T1", tag="План", scope="private:dev")
    # Age the second fact in store/facts to >20m ago so it becomes eligible
    now = time.time()
    for f in pipe.facts.all(scope="private:dev"):
        if "домну" in f.text:
            f.ts = now - 3600.0

    picked = pipe.pick_proactive_memory_followup("Dev", min_age_sec=1200.0, now=now)
    assert picked is not None
    assert "домну" in picked["fact_text"]
    assert picked["tier"] == "T1"
    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()


def test_events_proactive_channel_routing_memory_followup_and_auto_peek(monkeypatch, tmp_path) -> None:
    import base64
    import time

    from fastapi.testclient import TestClient

    from app import main as main_mod
    from app.bog_a import BogA
    from app.corpus import CorpusBundle, LorebookResolver
    from app.dossier import PlayerDossierStore
    from app.persona_state import AntiRepeatTracker, MoodEngine, ProactiveArbiter
    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings
    from app.router import LLMRouter, RouteResult, RouteSpec
    from app.trajectories import TrajectoryLogger

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_ROUTES", "kilo:nvidia/nemotron-3.5-super-vl:free")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.setenv("AUTO_FACT_EXTRACTION", "false")
    monkeypatch.setenv("VOICE_ENABLED", "false")
    monkeypatch.setenv("VISION_MEMORY_CAPTION", "false")
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)

    get_rag_settings.cache_clear()
    get_pipeline.cache_clear()

    captured_prompts: list[str] = []

    class DummyRouter(LLMRouter):
        def __init__(self) -> None:
            super().__init__(routes=[RouteSpec("openrouter", "fake-model")])

        def call_route(self, route: RouteSpec, messages: list[dict], **_kw: object) -> RouteResult:
            last = messages[-1]["content"]
            txt = last[0]["text"] if isinstance(last, list) else str(last)
            captured_prompts.append(txt)
            return RouteResult(
                content="поешь сначала, чепуха",
                route_key=route.key,
                provider=route.provider,
                model_used=route.model_id,
                latency_ms=12,
            )

    corpus = CorpusBundle(
        corpus_dir=None,
        soul_text="Ты — Бог А.",
        soul_source="test",
        author_note="",
        fewshots=[],
        lorebook=LorebookResolver(entities_data={}, nicknames_data={}),
        reticl=None,
        reticl_k=0,
    )

    monkeypatch.setattr(main_mod, "bog_arthur", BogA(router=DummyRouter(), corpus=corpus, n_fewshots=0))
    monkeypatch.setattr(main_mod, "trajectory_logger", TrajectoryLogger(tmp_path))
    monkeypatch.setattr(main_mod, "anti_repeat", AntiRepeatTracker())
    monkeypatch.setattr(main_mod, "mood_engine", MoodEngine(persist_path=tmp_path / "mood.json"))
    monkeypatch.setattr(
        main_mod,
        "proactive_arbiter",
        ProactiveArbiter(
            min_silence_sec=360.0,
            min_proactive_interval_sec=600.0,
            global_min_spacing_sec=180.0,
            poisson_window=False,
        ),
    )
    monkeypatch.setattr(main_mod, "dossier_store", PlayerDossierStore(persist_path=tmp_path / "dossiers.json"))

    pipe = get_pipeline()
    pipe.startup()
    pipe.remember_fact("обещал сделать чпу lv", origin="explicit", player="Dev", tier="T1", tag="План", scope="private:dev")
    for f in pipe.facts.all(scope="private:dev"):
        f.ts = time.time() - 3600.0

    client = TestClient(main_mod.app)

    # 1. Urgent personal low_vitals with guide_snapshot -> routes strictly to F7 DM (private=True, proactive=True)
    r_vitals = client.post(
        "/events",
        json={
            "online_players": ["Dev", "Arsen"],
            "events": [
                {
                    "event_id": "sp-1",
                    "timestamp": time.time(),
                    "player": "Dev",
                    "type": "server_pulse",
                    "payload": {
                        "player": "Dev",
                        "force_proactive": True,
                        "anchor": {"kind": "low_vitals", "player": "Dev", "hp": 4.0, "max_hp": 20.0, "food": 2},
                        "guide_snapshot": {
                            "held_item": {"id": "minecraft:stick", "name": "Палка", "count": 1},
                            "dimension": "minecraft:overworld",
                            "pos": [10, 64, -5],
                            "vitals": {"hp": 4.0, "max_hp": 20.0, "food": 2},
                        },
                    },
                }
            ],
        },
    )
    assert r_vitals.status_code == 200
    v_data = r_vitals.json()
    assert v_data["private"] is True
    assert v_data["recipient"] == "Dev"
    assert v_data["proactive"] is True
    assert "[ПРОАКТИВНОЕ ЛС" in captured_prompts[-1]
    assert "Палка" in captured_prompts[-1]

    # 2. Memory followup forced pulse pulls from private:dev memory.db
    r_mem = client.post(
        "/events",
        json={
            "online_players": ["Dev"],
            "events": [
                {
                    "event_id": "sp-2",
                    "timestamp": time.time(),
                    "player": "Dev",
                    "type": "server_pulse",
                    "payload": {
                        "player": "Dev",
                        "force_proactive": True,
                        "anchor": {"kind": "memory_followup", "player": "Dev"},
                    },
                }
            ],
        },
    )
    assert r_mem.status_code == 200
    assert r_mem.json()["private"] is True
    assert "чпу lv" in captured_prompts[-1]

    # 3. Single-player auto_peek routes to F7 private DM (not global chat!)
    jpeg_b64 = base64.b64encode(
        b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\x42\xff\xd9"
    ).decode("ascii")
    r_peek = client.post(
        "/events",
        json={
            "online_players": ["Dev"],
            "events": [
                {
                    "event_id": "pk-1",
                    "timestamp": time.time(),
                    "player": "Dev",
                    "type": "vision",
                    "payload": {
                        "auto_peek": True,
                        "force_peek": True,
                        "peek_reason": "тишина 12 мин",
                        "image_mime": "image/jpeg",
                        "image_b64": jpeg_b64,
                    },
                }
            ],
        },
    )
    assert r_peek.status_code == 200
    assert r_peek.json()["private"] is True
    assert r_peek.json()["recipient"] == "Dev"
    assert r_peek.json()["proactive"] is True

    # 4. Global mishap_spree stays PUBLIC (private=False)
    r_spree = client.post(
        "/events",
        json={
            "online_players": ["Dev", "Arsen"],
            "events": [
                {
                    "event_id": "sp-3",
                    "timestamp": time.time(),
                    "player": "server",
                    "type": "server_pulse",
                    "payload": {
                        "force_proactive": True,
                        "anchor": {"kind": "mishap_spree", "count": 3},
                    },
                }
            ],
        },
    )
    assert r_spree.status_code == 200
    assert r_spree.json()["private"] is False
    assert r_spree.json()["recipient"] is None
    assert r_spree.json()["proactive"] is True
    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()
