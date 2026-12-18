"""Tests for Phase 2 SkyExecutor, prank orders, and conditional pending interventions."""

from __future__ import annotations

from app.rag.sqlite_store import SqliteMemoryStore


def test_pending_interventions_crud_cap_expiry_and_cancel(tmp_path):
    db = tmp_path / "memory.db"
    store = SqliteMemoryStore(db)
    try:
        r1 = store.add_pending_intervention(
            requester="Dev",
            target="Arsen",
            effect_id="phantom_creeper",
            kind="prank",
            trigger_type="after_time",
            trigger_param="delay",
            fire_after_ts=1000.0,
            expires_ts=8200.0,
            now=100.0,
        )
        assert r1["ok"] is True
        r2 = store.add_pending_intervention(
            requester="Dev",
            target="Ivan",
            effect_id=None,
            kind="prank",
            trigger_type="on_dimension",
            trigger_param="minecraft:the_nether",
            fire_after_ts=100.0,
            expires_ts=8200.0,
            now=100.0,
        )
        assert r2["ok"] is True
        # Cap = 2 active pending orders per requester
        r3 = store.add_pending_intervention(
            requester="Dev",
            target="Arsen",
            effect_id="fart_smoke",
            kind="prank",
            trigger_type="on_afk_exit",
            trigger_param="",
            fire_after_ts=100.0,
            expires_ts=8200.0,
            now=100.0,
        )
        assert r3["ok"] is False
        assert r3["reason"] == "queue_full"
    finally:
        store.close()

    # Persisted across store reopen
    reopened = SqliteMemoryStore(db)
    try:
        rows = reopened.list_pending_interventions(status="pending")
        assert len(rows) == 2
        assert rows[0]["target"] == "Arsen"
        assert rows[1]["trigger_type"] == "on_dimension"

        reopened.mark_pending_status(rows[0]["id"], "executed")
        assert len(reopened.list_pending_interventions(status="pending")) == 1

        # Expiry pruning
        expired = reopened.prune_expired_pending(now=9000.0)
        assert expired == 1
        assert len(reopened.list_pending_interventions(status="pending")) == 0

        # Add one more and cancel by requester
        r4 = reopened.add_pending_intervention(
            requester="Dev",
            target="Arsen",
            effect_id="afk_nudge",
            kind="prank",
            trigger_type="on_afk_exit",
            trigger_param="",
            fire_after_ts=9100.0,
            expires_ts=16300.0,
            now=9100.0,
        )
        assert r4["ok"] is True
        cancelled = reopened.cancel_pending_for_requester("dev")
        assert cancelled == 1
        assert len(reopened.list_pending_interventions(status="pending")) == 0
    finally:
        reopened.close()


def test_world_catalog_cave_gating_and_anti_repeat():
    from app.storyteller import WORLD_CATALOG, BogIntervention, pick_world_effect

    assert len(WORLD_CATALOG) == 11

    boon_intv = BogIntervention(
        intervention_id="i-1",
        kind="boon",
        channel="WORLD",
        target_player="Dev",
        reason="auto_peek",
        relation_tone="warm",
        intensity=0.55,
    )
    # Outdoors (in_cave=False): ore_reveal & small_gift must NEVER be chosen
    for _ in range(12):
        act = pick_world_effect(
            boon_intv,
            scene_snap={"in_cave": False, "vitals": {"hp": 20, "food": 20}, "nearby_machines": []},
            recent_effects=[],
            allow_item_gift=True,
        )
        assert act is not None
        assert act.effect_id not in {"ore_reveal", "small_gift"}

    # In cave without recent cave boons: ore_reveal or small_gift preferred
    act_cave = pick_world_effect(
        boon_intv,
        scene_snap={"in_cave": True, "light_level": 2, "vitals": {"hp": 20, "food": 10}, "nearby_machines": []},
        recent_effects=["haste_buff", "pelmeni_care"],
        allow_item_gift=True,
    )
    assert act_cave is not None
    assert act_cave.effect_id in {"ore_reveal", "small_gift"}

    # Anti-item-gift blocks pelmeni_care and small_gift
    act_no_gift = pick_world_effect(
        boon_intv,
        scene_snap={"in_cave": True, "light_level": 2},
        recent_effects=["ore_reveal", "cool_tilt"],
        allow_item_gift=False,
    )
    assert act_no_gift is not None
    assert act_no_gift.effect_id not in {"pelmeni_care", "small_gift"}

    # Near distressed GT machines: cool_tilt can be picked when not recently repeated
    act_tilt = pick_world_effect(
        BogIntervention(
            intervention_id="i-2",
            kind="boon",
            channel="WORLD",
            target_player="Dev",
            reason="single_mishap",
            relation_tone="warm",
            intensity=0.6,
            anchor={"kind": "single_mishap", "distressed_machine": "CNC"},
        ),
        scene_snap={"in_cave": False, "nearby_machines": [{"name": "ЧПУ-станок"}]},
        recent_effects=["pelmeni_care", "haste_buff"],
        allow_item_gift=True,
    )
    assert act_tilt is not None
    assert act_tilt.effect_id == "cool_tilt"
    d = act_tilt.to_dict()
    assert d["effect_id"] == "cool_tilt"
    assert d["target_player"] == "Dev"

    # Prank: afk_nudge only for player_afk unless explicit; anti-repeat rotates effects
    prank_intv = BogIntervention(
        intervention_id="i-3",
        kind="prank",
        channel="WORLD",
        target_player="Dev",
        reason="auto_peek",
        relation_tone="neutral",
        intensity=0.55,
    )
    p1 = pick_world_effect(
        prank_intv,
        scene_snap={"in_cave": False},
        recent_effects=["phantom_creeper", "fart_smoke", "god_note"],
    )
    assert p1 is not None
    assert p1.effect_id == "peaceful_witness"


def test_parse_prank_order_triggers_and_cancel():
    from app.storyteller import parse_prank_order

    online = ["Dev", "Arsen", "Ivan"]
    aliases = {"ваня": "Ivan", "иван": "Ivan", "арсен": "Arsen", "дев": "Dev"}

    o1 = parse_prank_order(
        "артур пугни арсена крипером",
        requester="Dev",
        online_players=online,
        alias_resolver=lambda s: aliases.get(s.lower(), s),
    )
    assert o1 is not None
    assert o1.target == "Arsen"
    assert o1.effect_id == "phantom_creeper"
    assert o1.trigger_type == "immediate"

    o2 = parse_prank_order(
        "я ща спать, ебани ваню через 10 мин",
        requester="Dev",
        online_players=online,
        alias_resolver=lambda s: aliases.get(s.lower(), s),
    )
    assert o2 is not None
    assert o2.target == "Ivan"
    assert o2.trigger_type == "after_time"
    assert o2.delay_sec == 600

    o3 = parse_prank_order(
        "телепортни арсена как выйдет из афк",
        requester="Dev",
        online_players=online,
        alias_resolver=lambda s: aliases.get(s.lower(), s),
    )
    assert o3 is not None
    assert o3.target == "Arsen"
    assert o3.effect_id == "afk_nudge"
    assert o3.trigger_type == "on_afk_exit"

    o4 = parse_prank_order(
        "подкинь записку ивану когда пойдет в ад",
        requester="Dev",
        online_players=online,
        alias_resolver=lambda s: aliases.get(s.lower(), s),
    )
    assert o4 is not None
    assert o4.effect_id == "god_note"
    assert o4.trigger_type == "on_dimension"
    assert "nether" in o4.trigger_param

    o5 = parse_prank_order(
        "накури дымом арсена когда будет у реактора",
        requester="Dev",
        online_players=online,
        alias_resolver=lambda s: aliases.get(s.lower(), s),
    )
    assert o5 is not None
    assert o5.effect_id == "fart_smoke"
    assert o5.trigger_type == "on_near_machines"
    assert o5.trigger_param == "reactor"

    o6 = parse_prank_order(
        "напугай арсена как придет на базу",
        requester="Dev",
        online_players=online,
        alias_resolver=lambda s: aliases.get(s.lower(), s),
    )
    assert o6 is not None
    assert o6.trigger_type == "on_at_base"

    oc = parse_prank_order("отмени заказ", requester="Dev", online_players=online)
    assert oc is not None and oc.cancel is True

    # Normal guide/chat message without order intent -> None
    assert parse_prank_order("как скрафтить скуфит с арсеном?", requester="Dev", online_players=online) is None


def test_resolve_prank_order_backfire_refusal_cooldown_and_triggers():
    from app.storyteller import evaluate_pending_trigger, parse_prank_order, resolve_prank_order

    order = parse_prank_order("пугни Arsen крипером", requester="Dev", online_players=["Dev", "Arsen"])
    assert order is not None

    # High requester annoyance -> backfire onto requester!
    bf = resolve_prank_order(
        order,
        requester_relation={"respect": 0.3, "annoyance": 0.65, "trust": 0.2},
        target_relation={"respect": 0.6, "annoyance": 0.1, "trust": 0.7},
        target_state={"proactive_mode": "on", "in_call": False},
        target_online=True,
        requester_can_order=True,
        target_world_cd_remaining_sec=0.0,
        now=1000.0,
    )
    assert bf.outcome == "backfire"
    assert bf.world_action is not None
    assert bf.world_action.target_player == "Dev"

    # Target proactive=off -> refused
    ref = resolve_prank_order(
        order,
        requester_relation={"respect": 0.6, "annoyance": 0.1, "trust": 0.6},
        target_relation={"respect": 0.5, "annoyance": 0.2, "trust": 0.5},
        target_state={"proactive_mode": "off", "in_call": False},
        target_online=True,
        requester_can_order=True,
        target_world_cd_remaining_sec=0.0,
        now=1000.0,
    )
    assert ref.outcome == "refused"
    assert ref.world_action is None

    # Target on world cooldown -> queued automatically for cooldown_wait
    queued = resolve_prank_order(
        order,
        requester_relation={"respect": 0.6, "annoyance": 0.1, "trust": 0.6},
        target_relation={"respect": 0.5, "annoyance": 0.2, "trust": 0.5},
        target_state={"proactive_mode": "on", "in_call": False},
        target_online=True,
        requester_can_order=True,
        target_world_cd_remaining_sec=420.0,
        now=1000.0,
    )
    assert queued.outcome == "queued"
    assert queued.pending_spec is not None
    assert queued.pending_spec["trigger_type"] == "cooldown_wait"
    assert queued.pending_spec["fire_after_ts"] == 1420.0

    # Clean immediate execution
    ok = resolve_prank_order(
        order,
        requester_relation={"respect": 0.7, "annoyance": 0.1, "trust": 0.7},
        target_relation={"respect": 0.4, "annoyance": 0.3, "trust": 0.4},
        target_state={"proactive_mode": "on", "in_call": False},
        target_online=True,
        requester_can_order=True,
        target_world_cd_remaining_sec=0.0,
        now=1000.0,
    )
    assert ok.outcome == "execute_now"
    assert ok.world_action is not None
    assert ok.world_action.target_player == "Arsen"
    assert ok.world_action.effect_id == "phantom_creeper"

    # Evaluate pending triggers against online_player_states
    assert evaluate_pending_trigger(
        {"target": "Arsen", "trigger_type": "after_time", "trigger_param": "", "fire_after_ts": 1500.0},
        {"arsen": {"online": True, "proactive_mode": "on", "in_call": False}},
        now=1400.0,
    ) is False
    assert evaluate_pending_trigger(
        {"target": "Arsen", "trigger_type": "after_time", "trigger_param": "", "fire_after_ts": 1500.0},
        {"arsen": {"online": True, "proactive_mode": "on", "in_call": False}},
        now=1500.0,
    ) is True
    assert evaluate_pending_trigger(
        {"target": "Arsen", "trigger_type": "on_afk_exit", "trigger_param": "", "fire_after_ts": 1000.0},
        {"arsen": {"online": True, "proactive_mode": "on", "in_call": False, "recently_exited_afk": True}},
        now=1100.0,
    ) is True
    assert evaluate_pending_trigger(
        {"target": "Arsen", "trigger_type": "on_dimension", "trigger_param": "nether", "fire_after_ts": 1000.0},
        {"arsen": {"online": True, "proactive_mode": "on", "in_call": False, "dimension": "minecraft:the_nether"}},
        now=1100.0,
    ) is True
    assert evaluate_pending_trigger(
        {"target": "Arsen", "trigger_type": "on_near_machines", "trigger_param": "reactor", "fire_after_ts": 1000.0},
        {
            "arsen": {
                "online": True,
                "proactive_mode": "on",
                "in_call": False,
                "nearby_machines": ["Ядерный реактор Mk2"],
            }
        },
        now=1100.0,
    ) is True
    assert evaluate_pending_trigger(
        {"target": "Arsen", "trigger_type": "on_at_base", "trigger_param": "", "fire_after_ts": 1000.0},
        {
            "arsen": {
                "online": True,
                "proactive_mode": "on",
                "in_call": False,
                "nearby_machines": ["Дробилка", "Печь"],
            }
        },
        now=1100.0,
    ) is True


def test_proactive_arbiter_world_quotas_and_orders():
    import random
    from app.persona_state import ProactiveArbiter

    arb = ProactiveArbiter(
        world_min_interval_sec=1500.0,
        world_probability=0.25,
        order_cooldown_sec=900.0,
        max_gifts_per_hour=2,
        rng=random.Random(1),
    )
    t = 10_000.0
    assert arb.world_cooldown_remaining("Dev", now=t) == 0.0
    assert arb.can_place_order("Dev", now=t) is True
    assert arb.can_give_item_gift("Dev", now=t) is True

    arb.record_world_sent("Dev", "pelmeni_care", is_item_gift=True, now=t)
    assert arb.world_cooldown_remaining("Dev", now=t + 500.0) == 1000.0
    assert arb.world_cooldown_remaining("Dev", now=t + 1600.0) == 0.0
    assert arb.recent_world_effects("Dev") == ("pelmeni_care",)

    arb.record_world_sent("Dev", "small_gift", is_item_gift=True, now=t + 100.0)
    # 2 gifts within an hour hits cap=2
    assert arb.can_give_item_gift("Dev", now=t + 200.0) is False
    # Over 1h later -> allowed again
    assert arb.can_give_item_gift("Dev", now=t + 3705.0) is True

    arb.record_order_placed("Dev", now=t)
    assert arb.can_place_order("Dev", now=t + 100.0) is False
    assert arb.can_place_order("Dev", now=t + 905.0) is True

    # Quiet mode forces DM even if world_probability=1.0
    arb_always_world = ProactiveArbiter(world_probability=1.0)
    assert arb_always_world.choose_channel("Dev", proactive_mode="quiet", now=t) == "DM"
    assert arb_always_world.choose_channel("Dev", proactive_mode="on", now=t) == "WORLD"


def test_fastapi_prank_order_immediate_conditional_and_proactive_world(tmp_path, monkeypatch):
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
                content="сделано, наблюдай за дятлом",
                route_key=route.key,
                provider=route.provider,
                model_used=route.model_id,
                latency_ms=10,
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
            world_min_interval_sec=1500.0,
            world_probability=1.0,
            order_cooldown_sec=0.0,
            poisson_window=False,
        ),
    )
    monkeypatch.setattr(main_mod, "dossier_store", PlayerDossierStore(persist_path=tmp_path / "dossiers.json"))
    get_pipeline().startup()

    client = TestClient(main_mod.app)

    # 1. Immediate private prank order from Dev targeting Arsen
    r_ord = client.post(
        "/events",
        json={
            "online_players": ["Dev", "Arsen"],
            "events": [
                {
                    "event_id": "ord-1",
                    "timestamp": time.time(),
                    "player": "Dev",
                    "type": "chat",
                    "payload": {
                        "message": "пугни Arsen крипером",
                        "private": True,
                        "recipient": "Dev",
                        "online_player_states": {
                            "Dev": {"online": True, "proactive_mode": "on", "in_call": False},
                            "Arsen": {"online": True, "proactive_mode": "on", "in_call": False},
                        },
                    },
                }
            ],
        },
    )
    assert r_ord.status_code == 200
    d1 = r_ord.json()
    assert d1["private"] is True
    assert d1["recipient"] == "Dev"
    assert d1["world_action"] is not None
    assert d1["world_action"]["effect_id"] == "phantom_creeper"
    assert d1["world_action"]["target_player"] == "Arsen"

    # 2. Conditional dimension order from Dev -> queued into memory.db -> fires when Arsen enters Nether
    r_q = client.post(
        "/events",
        json={
            "online_players": ["Dev", "Arsen"],
            "events": [
                {
                    "event_id": "ord-2",
                    "timestamp": time.time(),
                    "player": "Dev",
                    "type": "chat",
                    "payload": {
                        "message": "накури дымом Arsen когда пойдет в ад",
                        "private": True,
                        "recipient": "Dev",
                    },
                }
            ],
        },
    )
    assert r_q.status_code == 200
    assert r_q.json()["world_action"] is None
    assert len(get_pipeline().list_pending_interventions()) == 1

    # Next server_pulse: Arsen is now in Nether -> pending fires!
    r_fire = client.post(
        "/events",
        json={
            "online_players": ["Dev", "Arsen"],
            "events": [
                {
                    "event_id": "sp-pending",
                    "timestamp": time.time(),
                    "player": "Arsen",
                    "type": "server_pulse",
                    "payload": {
                        "player": "Arsen",
                        "online_player_states": {
                            "Dev": {"online": True, "proactive_mode": "on", "in_call": False},
                            "Arsen": {
                                "online": True,
                                "proactive_mode": "on",
                                "in_call": False,
                                "dimension": "minecraft:the_nether",
                            },
                        },
                        "anchors": [{"kind": "player_afk", "player": "Arsen", "minutes": 1}],
                    },
                }
            ],
        },
    )
    assert r_fire.status_code == 200
    df = r_fire.json()
    assert df["world_action"] is not None
    assert df["world_action"]["effect_id"] == "fart_smoke"
    assert df["world_action"]["target_player"] == "Arsen"
    assert df["secondary_dm"] is not None
    assert df["secondary_dm"]["recipient"] == "Dev"
    assert len(get_pipeline().list_pending_interventions()) == 0

    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()


def test_prank_order_lightning_slang_and_unsupported_effect():
    from app.storyteller import WORLD_CATALOG, parse_prank_order, resolve_prank_order

    assert "safe_lightning" in WORLD_CATALOG
    assert WORLD_CATALOG["safe_lightning"]["kind"] == "prank"

    online = ["Dev", "Arsen"]
    aliases = {"арсен": "Arsen", "дев": "Dev"}
    def resolve(s: str) -> str:
        return aliases.get(s.lower(), s)

    # Slang typo verbs ("ебани", "ебашщь") + lightning keyword -> explicit safe_lightning
    for phrase in [
        "ебани по arsen молнией",
        "ебашщь по нему Arsen молнией",
        "шарахни арсена грозой",
    ]:
        ord_l = parse_prank_order(phrase, requester="Dev", online_players=online, alias_resolver=resolve)
        assert ord_l is not None, f"Failed to parse: {phrase}"
        assert ord_l.target == "Arsen"
        assert ord_l.effect_id == "safe_lightning"
        assert ord_l.unsupported_effect == ""

    # Destructive / unsupported request (e.g. kill / explode) must NOT silently fall back to phantom_creeper
    ord_kill = parse_prank_order(
        "убей Arsen или взорви ему базу",
        requester="Dev",
        online_players=online,
        alias_resolver=resolve,
    )
    assert ord_kill is not None
    assert ord_kill.unsupported_effect != ""
    res_kill = resolve_prank_order(
        ord_kill,
        target_state={"proactive_mode": "on", "in_call": False},
        target_online=True,
        requester_can_order=True,
        now=1000.0,
    )
    assert res_kill.outcome == "refused"
    assert res_kill.reason == "unsupported_effect"
    assert res_kill.world_action is None


def test_truthful_order_prompt_hints_and_shorter_target_order_cooldown():
    from app.persona_state import ProactiveArbiter
    from app.storyteller import format_prank_order_prompt_hint, parse_prank_order, resolve_prank_order

    # Friend-order target cooldown is shorter than 25m ambient world cooldown
    arb = ProactiveArbiter(world_min_interval_sec=1500.0, world_order_interval_sec=180.0, order_cooldown_sec=10.0)
    t = 5000.0
    arb.record_world_sent("Dev", "phantom_creeper", now=t)
    assert arb.world_cooldown_remaining("Dev", now=t + 60.0) == 1440.0
    assert arb.world_order_cooldown_remaining("Dev", now=t + 60.0) == 120.0
    assert arb.world_order_cooldown_remaining("Dev", now=t + 185.0) == 0.0

    # execute_now hint explicitly names actual executed effect & forbids hallucinating others
    ord_ok = parse_prank_order("ебани по Dev молнией", requester="Arsen", online_players=["Dev", "Arsen"])
    assert ord_ok is not None
    res_ok = resolve_prank_order(
        ord_ok,
        target_state={"proactive_mode": "on", "in_call": False},
        target_online=True,
        requester_can_order=True,
        now=t,
    )
    hint_ok = format_prank_order_prompt_hint(res_ok)
    assert "безопасной молнией" in hint_ok
    assert "НЕ выдумывай" in hint_ok

    # cooldown_wait hint tells model the remaining wait so it doesn't say "ща сделаю"
    ord_cd = parse_prank_order("дай записку Dev", requester="Arsen", online_players=["Dev", "Arsen"])
    assert ord_cd is not None
    res_cd = resolve_prank_order(
        ord_cd,
        target_state={"proactive_mode": "on", "in_call": False},
        target_online=True,
        requester_can_order=True,
        target_world_cd_remaining_sec=120.0,
        now=t,
    )
    hint_cd = format_prank_order_prompt_hint(res_cd, now=t)
    assert "2 мин" in hint_cd
    assert "НЕ" in hint_cd

    # unsupported_effect refusal forbids pretending
    ord_bad = parse_prank_order("взорви Dev", requester="Arsen", online_players=["Dev", "Arsen"])
    assert ord_bad is not None
    res_bad = resolve_prank_order(ord_bad, target_online=True, now=t)
    hint_bad = format_prank_order_prompt_hint(res_bad)
    assert "НЕ можешь" in hint_bad or "НЕ" in hint_bad


def test_custom_god_note_text_immediate_and_queued(tmp_path):
    from app.rag.sqlite_store import SqliteMemoryStore
    from app.storyteller import format_prank_order_prompt_hint, parse_prank_order, resolve_prank_order

    online = ["Dev", "Arsen"]

    o1 = parse_prank_order('дай dev записку с текстом "шлюх"', requester="Arsen", online_players=online)
    assert o1 is not None
    assert o1.target == "Dev"
    assert o1.effect_id == "god_note"
    assert o1.note_text == "шлюх"

    res1 = resolve_prank_order(
        o1,
        target_state={"proactive_mode": "on", "in_call": False},
        target_online=True,
        requester_can_order=True,
        rng_roll=0.9,
        now=1000.0,
    )
    assert res1.outcome == "execute_now"
    assert res1.world_action is not None
    assert res1.world_action.effect_id == "god_note"
    assert res1.world_action.note == "шлюх"
    assert "шлюх" in format_prank_order_prompt_hint(res1)

    o2 = parse_prank_order("напиши Arsen записку: чини провода", requester="Dev", online_players=online)
    assert o2 is not None
    assert o2.note_text == "чини провода"

    o3 = parse_prank_order(
        "подкинь ему записку с надписью хватит спать",
        requester="Arsen",
        online_players=online,
    )
    assert o3 is not None
    assert o3.target == "Dev"
    assert o3.note_text == "хватит спать"

    # Delayed/queued note retains custom note in SQLite pending_interventions
    o_q = parse_prank_order(
        'дай Arsen записку с текстом "не лезь в ад" когда пойдет в ад',
        requester="Dev",
        online_players=online,
    )
    assert o_q is not None
    assert o_q.trigger_type == "on_dimension"
    assert o_q.note_text == "не лезь в ад"
    res_q = resolve_prank_order(o_q, target_online=True, now=1000.0)
    assert res_q.outcome == "queued"
    assert res_q.pending_spec is not None
    assert res_q.pending_spec["note"] == "не лезь в ад"

    store = SqliteMemoryStore(tmp_path / "memory.db")
    try:
        add_res = store.add_pending_intervention(**res_q.pending_spec, now=1000.0)
        assert add_res["ok"] is True
        rows = store.list_pending_interventions(status="pending")
        assert len(rows) == 1
        assert rows[0]["note"] == "не лезь в ад"
    finally:
        store.close()


def test_prank_order_matches_cyrillic_inflected_mc_nicks_and_no_false_positives():
    from app.storyteller import parse_prank_order

    # Without any manual alias_resolver dictionary, Cyrillic inflected MC nicknames match automatically
    o_dev = parse_prank_order('кинь деву записку "привет"', requester="Arsen", online_players=["Dev", "Arsen"])
    assert o_dev is not None
    assert o_dev.target == "Dev"
    assert o_dev.effect_id == "god_note"
    assert o_dev.note_text == "привет"

    o_arsen = parse_prank_order("ебани арсену молнией", requester="Dev", online_players=["Dev", "Arsen"])
    assert o_arsen is not None
    assert o_arsen.target == "Arsen"
    assert o_arsen.effect_id == "safe_lightning"

    o_kostyan = parse_prank_order("подкинь Костяну записку", requester="Dev", online_players=["Dev", "Kostyan"])
    assert o_kostyan is not None
    assert o_kostyan.target == "Kostyan"
    assert o_kostyan.effect_id == "god_note"

    # Typo / alternate spelling ("дейву" ~ "dev")
    o_typo = parse_prank_order("пугни дейву крипером", requester="Arsen", online_players=["Dev", "Arsen"])
    assert o_typo is not None
    assert o_typo.target == "Dev"

    # Ordinary Russian words ("дело", "день", "пока") must NOT false-positive on "Dev" or "Jo"
    assert parse_prank_order("подкинь записку на дело", requester="Arsen", online_players=["Dev", "Arsen"]) is None
    assert parse_prank_order("почему ко мне крипер подошел?", requester="Arsen", online_players=["Dev", "Arsen", "Jo"]) is None
    assert parse_prank_order("зачем мне записка?", requester="Arsen", online_players=["Dev", "Arsen"]) is None


def test_lorebook_reverse_alias_resolves_to_online_mc_nick():
    from app.corpus import LorebookResolver
    from app.storyteller import parse_prank_order

    lore = LorebookResolver(
        entities_data={
            "Разраб": {"type": "person", "aliases": ["разраб", "программист", "санек"]},
            "Арсен": {"type": "person", "aliases": ["арсен", "арс"]},
        },
        nicknames_data={"Dev": "Разраб", "Arsen": "Арсен"},
    )
    online = ["Dev", "Arsen"]
    assert lore.resolve_to_online("Разрабу", online) == "Dev"
    assert lore.resolve_to_online("программиста", online) == "Dev"

    # Calling parse_prank_order with lore.resolve_to_online matches indirect canon/alias names
    o_alias = parse_prank_order(
        'кинь Разрабу записку "хватит кодить"',
        requester="Arsen",
        online_players=online,
        alias_resolver=lambda tok: lore.resolve_to_online(tok, online) or tok,
    )
    assert o_alias is not None
    assert o_alias.target == "Dev"
    assert o_alias.effect_id == "god_note"
    assert o_alias.note_text == "хватит кодить"


def test_prank_order_self_target_executes_with_taunt_and_no_backfire():
    from app.storyteller import format_prank_order_prompt_hint, parse_prank_order, resolve_prank_order

    online = ["Dev", "Arsen"]

    # Explicit own Cyrillic nick ("кинь деву записку" sent by Dev) -> self-target Dev
    o_nick = parse_prank_order('кинь деву записку "гвоно"', requester="Dev", online_players=online)
    assert o_nick is not None
    assert o_nick.target == "Dev"
    assert o_nick.effect_id == "god_note"
    assert o_nick.note_text == "гвоно"

    # Explicit self pronouns ("пугни меня", "ебани по мне молнией") -> works even solo
    o_me = parse_prank_order("ебани по мне молнией", requester="Dev", online_players=["Dev"])
    assert o_me is not None
    assert o_me.target == "Dev"
    assert o_me.effect_id == "safe_lightning"

    # High annoyance does NOT emit fake "wanted to prank teammate" backfire when targeting self
    res_self = resolve_prank_order(
        o_nick,
        requester_relation={"respect": 0.2, "annoyance": 0.85, "trust": 0.1},
        target_relation={"respect": 0.2, "annoyance": 0.85, "trust": 0.1},
        target_state={"proactive_mode": "on", "in_call": False},
        target_online=True,
        requester_can_order=True,
        now=1000.0,
    )
    assert res_self.outcome == "execute_now"
    assert res_self.reason == "self_order"
    assert res_self.world_action is not None
    assert res_self.world_action.target_player == "Dev"
    assert res_self.world_action.note == "гвоно"

    hint = format_prank_order_prompt_hint(res_self)
    assert "НА СЕБЯ" in hint or "сам" in hint.lower()
    assert "гвоно" in hint


def test_nudge_verbs_diminutive_stt_and_dead_target_refusal():
    from app.storyteller import format_prank_order_prompt_hint, parse_prank_order, resolve_prank_order

    online = ["Dev", "Arsen"]

    # 1. "толкни меня" and "толкни дева" -> afk_nudge
    o_self_nudge = parse_prank_order("толкни меня", requester="Arsen", online_players=online)
    assert o_self_nudge is not None
    assert o_self_nudge.target == "Arsen"
    assert o_self_nudge.effect_id == "afk_nudge"

    o_dev_nudge = parse_prank_order("толкни дева", requester="Arsen", online_players=online)
    assert o_dev_nudge is not None
    assert o_dev_nudge.target == "Dev"
    assert o_dev_nudge.effect_id == "afk_nudge"

    # 2. Diminutive + STT vowel slip ("арсынчику" -> "Arsen") + unquoted note text
    o_stt = parse_prank_order(
        "бля ты можешь арсынчику сделать записку с текстом я ибал",
        requester="Dev",
        online_players=online,
    )
    assert o_stt is not None
    assert o_stt.target == "Arsen"
    assert o_stt.effect_id == "god_note"
    assert o_stt.note_text == "я ибал"

    # 3. Implicit self in voice/whisper ("артур пожалуйста напугай")
    o_voice_self = parse_prank_order(
        "артур пожалуйста напугай",
        requester="Dev",
        online_players=online,
        allow_implicit_self=True,
    )
    assert o_voice_self is not None
    assert o_voice_self.target == "Dev"

    # 4. Dead target -> honest refusal (target_dead), never executes or hallucinates
    res_dead = resolve_prank_order(
        o_dev_nudge,
        target_state={"dead": True, "hp": 0.0, "proactive_mode": "on", "in_call": False},
        target_online=True,
        requester_can_order=True,
        now=1000.0,
    )
    assert res_dead.outcome == "refused"
    assert res_dead.reason == "target_dead"
    assert res_dead.world_action is None
    hint_dead = format_prank_order_prompt_hint(res_dead)
    assert "мёртв" in hint_dead or "мертв" in hint_dead or "сдох" in hint_dead


def test_voice_stream_executes_prank_orders_and_live_telemetry_blocks_dead_or_hallucination(tmp_path, monkeypatch):
    import base64
    import json
    import struct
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
    from app.voice_stt import SttResult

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
                content="вижу всё по факту",
                route_key=route.key,
                provider=route.provider,
                model_used=route.model_id,
                latency_ms=5,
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
    pcm = b"\x00\x00" * 1600
    wav_hdr = struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + len(pcm), b"WAVE", b"fmt ", 16, 1, 1, 16000, 32000, 2, 16, b"data", len(pcm))
    wav_b64 = base64.b64encode(wav_hdr + pcm).decode("ascii")

    stt_texts = iter([
        "артур пожалуйста арсену сделай записку просто кинь ему записку",
        "артур пожалуйста напугай",
    ])

    class FakeStt:
        def is_active(self) -> bool:
            return True

        def configured(self) -> bool:
            return True

        def transcribe(self, _wav: bytes) -> SttResult:
            return SttResult(text=next(stt_texts), model="gigaam:ctc", latency_ms=20)

        def snapshot(self) -> dict:
            return {"active": True, "configured": True}

    with TestClient(main_mod.app) as client:
        monkeypatch.setattr(main_mod, "bog_arthur", BogA(router=DummyRouter(), corpus=corpus, n_fewshots=0))
        monkeypatch.setattr(main_mod, "trajectory_logger", TrajectoryLogger(tmp_path))
        monkeypatch.setattr(main_mod, "anti_repeat", AntiRepeatTracker())
        monkeypatch.setattr(main_mod, "mood_engine", MoodEngine(persist_path=tmp_path / "mood.json"))
        monkeypatch.setattr(
            main_mod,
            "proactive_arbiter",
            ProactiveArbiter(world_min_interval_sec=1500.0, order_cooldown_sec=0.0, poisson_window=False),
        )
        monkeypatch.setattr(main_mod, "dossier_store", PlayerDossierStore(persist_path=tmp_path / "dossiers.json"))
        monkeypatch.setattr(main_mod, "voice_stt", FakeStt())

        # 1. Chat check: Dev is dead in minecraft:forest -> live status hint shows forest + МЁРТВ, dead order refused
        r_status = client.post(
            "/events",
            json={
                "online_players": ["Dev", "Arsen"],
                "events": [
                    {
                        "event_id": "ch-dead-1",
                        "timestamp": time.time(),
                        "player": "Arsen",
                        "type": "chat",
                        "payload": {
                            "message": "посмотри экран дева че там",
                            "private": True,
                            "recipient": "Arsen",
                            "online_player_states": {
                                "Dev": {
                                    "online": True,
                                    "dead": True,
                                    "hp": 0.0,
                                    "biome": "minecraft:forest",
                                    "in_cave": False,
                                    "afk": False,
                                    "proactive_mode": "on",
                                    "in_call": False,
                                },
                                "Arsen": {
                                    "online": True,
                                    "dead": False,
                                    "hp": 20.0,
                                    "biome": "minecraft:plains",
                                    "in_cave": False,
                                    "afk": False,
                                    "proactive_mode": "on",
                                    "in_call": False,
                                },
                            },
                        },
                    }
                ],
            },
        )
        assert r_status.status_code == 200
        assert "minecraft:forest" in captured_prompts[-1]
        assert "МЁРТВ" in captured_prompts[-1]
        assert "не выдумывай" in captured_prompts[-1].lower()

        # Ordering a push on dead Dev -> refused, no world_action
        r_dead_ord = client.post(
            "/events",
            json={
                "online_players": ["Dev", "Arsen"],
                "events": [
                    {
                        "event_id": "ch-dead-2",
                        "timestamp": time.time(),
                        "player": "Arsen",
                        "type": "chat",
                        "payload": {
                            "message": "толкни дева",
                            "private": True,
                            "recipient": "Arsen",
                            "online_player_states": {
                                "Dev": {"online": True, "dead": True, "hp": 0.0, "proactive_mode": "on", "in_call": False},
                                "Arsen": {"online": True, "dead": False, "hp": 20.0, "proactive_mode": "on", "in_call": False},
                            },
                        },
                    }
                ],
            },
        )
        assert r_dead_ord.status_code == 200
        assert r_dead_ord.json()["world_action"] is None
        assert "target_dead" in captured_prompts[-1]

        # 2. Voice stream prank order targeting another player (loud mic, whisper=False)
        with client.stream(
            "POST",
            "/voice/input/stream",
            json={
                "player": "Dev",
                "wav_b64": wav_b64,
                "whispering": False,
                "mic_mode": "wake",
                "online_players": ["Dev", "Arsen"],
                "online_player_states": {
                    "Dev": {"online": True, "dead": False, "hp": 20.0, "proactive_mode": "on", "in_call": False},
                    "Arsen": {"online": True, "dead": False, "hp": 20.0, "proactive_mode": "on", "in_call": False},
                },
            },
        ) as vs1:
            assert vs1.status_code == 200
            evs1 = [json.loads(line) for line in vs1.iter_lines() if line.strip()]
        wa1 = [ev for ev in evs1 if ev.get("type") == "world_action"]
        assert len(wa1) == 1
        assert wa1[0]["world_action"]["effect_id"] == "god_note"
        assert wa1[0]["world_action"]["target_player"] == "Arsen"

        # 3. Voice stream whisper implicit self ("артур пожалуйста напугай")
        with client.stream(
            "POST",
            "/voice/input/stream",
            json={
                "player": "Dev",
                "wav_b64": wav_b64,
                "whispering": True,
                "mic_mode": "always",
                "online_players": ["Dev", "Arsen"],
                "online_player_states": {
                    "Dev": {"online": True, "dead": False, "hp": 20.0, "proactive_mode": "on", "in_call": False},
                    "Arsen": {"online": True, "dead": False, "hp": 20.0, "proactive_mode": "on", "in_call": False},
                },
            },
        ) as vs2:
            assert vs2.status_code == 200
            evs2 = [json.loads(line) for line in vs2.iter_lines() if line.strip()]
        wa2 = [ev for ev in evs2 if ev.get("type") == "world_action"]
        assert len(wa2) == 1
        assert wa2[0]["world_action"]["target_player"] == "Dev"

    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()


def test_prank_order_ignores_mentions_negations_and_tracks_note_body():
    from app.storyteller import parse_prank_order, resolve_prank_order

    online = ["Dev", "Arsen"]

    # Questions / past-tense / negations without '?' (typical STT) must NEVER fire new orders
    non_orders = [
        "артур а ты помнишь то что ты записку арсену отправлял",
        "нахуя артур ты ему третью записку закинул я не просил вообще то",
        "ха ха ха я же тебя не просил остановись не надо кидать ему записки",
        "артур арсен получил записку и что в ней было записано",
        "а ты кидал записку арсену",
        "нет артур что именно внутри записки",
        "перестань его пугать хватит",
    ]
    for phrase in non_orders:
        assert (
            parse_prank_order(phrase, requester="Dev", online_players=online, allow_implicit_self=True) is None
        ), f"Should NOT parse as prank order: {phrase}"

    # Explicit imperative requests still parse and resolve cleanly
    o_ok = parse_prank_order("можешь кинуть деву записку", requester="Arsen", online_players=online)
    assert o_ok is not None
    assert o_ok.target == "Dev"
    assert o_ok.effect_id == "god_note"

    # Default god_note text is materialized in Python so memory/EventLedger know the exact contents
    res = resolve_prank_order(
        o_ok,
        target_state={"online": True, "dead": False, "proactive_mode": "on", "in_call": False},
        target_online=True,
        requester_can_order=True,
        rng_roll=0.9,
        now=1000.0,
    )
    assert res.outcome == "execute_now"
    assert res.world_action is not None
    assert res.world_action.note == "Не спи, Dev.\nЯ все равно смотрю за твоей базой."


def test_world_action_recorded_in_memory_and_stream_waits_playback_before_text_and_voice(tmp_path, monkeypatch):
    import base64
    import json
    import struct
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
    from app.voice_stt import SttResult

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
                content="кинул записку",
                route_key=route.key,
                provider=route.provider,
                model_used=route.model_id,
                latency_ms=5,
            )

        def stream_route(self, route: RouteSpec, messages: list[dict], **_kw: object):
            res = self.call_route(route, messages)
            yield res.content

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
    pcm = b"\x00\x00" * 1600
    wav_hdr = struct.pack(
        "<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + len(pcm), b"WAVE", b"fmt ", 16, 1, 1, 16000, 32000, 2, 16, b"data", len(pcm)
    )
    wav_b64 = base64.b64encode(wav_hdr + pcm).decode("ascii")

    class FakeStt:
        def is_active(self) -> bool:
            return True

        def configured(self) -> bool:
            return True

        def transcribe(self, _wav: bytes) -> SttResult:
            return SttResult(text="артур привет", model="gigaam:ctc", latency_ms=10)

        def snapshot(self) -> dict:
            return {"active": True, "configured": True}

    class FakeLiveVoice:
        def is_active(self) -> bool:
            return True

        def configured(self) -> bool:
            return True

        async def preconnect(self, **_kw):
            return None

        async def synthesize_stream(self, _text: str, **_kw):
            yield (b"\x01\x02" * 480, "fake-tts", "Orus", 24000)

        async def synthesize(self, _text: str, **_kw):
            from types import SimpleNamespace
            return SimpleNamespace(
                pcm=b"\x01\x02" * 480, sample_rate=24000, duration_s=0.05, voice="Orus", model="fake-tts", ttfa_ms=5, latency_ms=5, error=None
            )

        def snapshot(self) -> dict:
            return {"active": True, "configured": True}

    with TestClient(main_mod.app) as client:
        monkeypatch.setattr(main_mod, "bog_arthur", BogA(router=DummyRouter(), corpus=corpus, n_fewshots=0))
        monkeypatch.setattr(main_mod, "trajectory_logger", TrajectoryLogger(tmp_path))
        monkeypatch.setattr(main_mod, "anti_repeat", AntiRepeatTracker())
        monkeypatch.setattr(main_mod, "mood_engine", MoodEngine(persist_path=tmp_path / "mood.json"))
        monkeypatch.setattr(
            main_mod,
            "proactive_arbiter",
            ProactiveArbiter(world_min_interval_sec=1500.0, order_cooldown_sec=0.0, poisson_window=False),
        )
        monkeypatch.setattr(main_mod, "dossier_store", PlayerDossierStore(persist_path=tmp_path / "dossiers.json"))
        monkeypatch.setattr(main_mod, "voice_stt", FakeStt())
        monkeypatch.setattr(main_mod, "live_voice", FakeLiveVoice())

        # 1. Order default god_note for Arsen, then ask what's inside -> factcheck contains note body!
        r1 = client.post(
            "/events",
            json={
                "online_players": ["Dev", "Arsen"],
                "events": [
                    {
                        "event_id": "n-1",
                        "timestamp": time.time(),
                        "player": "Dev",
                        "type": "chat",
                        "payload": {"message": "дай Arsen записку", "private": True, "recipient": "Dev"},
                    }
                ],
            },
        )
        assert r1.status_code == 200
        assert r1.json()["world_action"]["effect_id"] == "god_note"
        assert "Не спи, Arsen." in r1.json()["world_action"]["note"]

        r2 = client.post(
            "/events",
            json={
                "online_players": ["Dev", "Arsen"],
                "events": [
                    {
                        "event_id": "n-2",
                        "timestamp": time.time(),
                        "player": "Dev",
                        "type": "chat",
                        "payload": {
                            "message": "что именно внутри записки которую ты кинул арсену?",
                            "private": True,
                            "recipient": "Dev",
                        },
                    }
                ],
            },
        )
        assert r2.status_code == 200
        assert r2.json()["world_action"] is None
        assert "Не спи, Arsen." in captured_prompts[-1]

        # 2. Voice stream waits for active playback BEFORE emitting text and audio together
        main_mod.get_playback_tracker().reset()
        main_mod.get_playback_tracker().record_playback(0.35, text="старая фраза")
        t0 = time.perf_counter()
        text_at: float | None = None
        audio_at: float | None = None
        with client.stream(
            "POST",
            "/voice/input/stream",
            json={"player": "Dev", "wav_b64": wav_b64, "whispering": True, "mic_mode": "always"},
        ) as resp:
            assert resp.status_code == 200
            for raw in resp.iter_lines():
                if not raw.strip():
                    continue
                ev = json.loads(raw)
                if ev.get("type") == "text" and text_at is None:
                    text_at = time.perf_counter() - t0
                elif ev.get("type") == "audio" and audio_at is None:
                    audio_at = time.perf_counter() - t0

        assert text_at is not None and text_at >= 0.28, f"Text leaked too early before playback ended: {text_at:.3f}s"
        assert audio_at is not None and audio_at >= 0.28
        assert abs(audio_at - text_at) < 0.25

    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()


def test_llm_prank_extractor_handles_natural_russian_followups_and_skips_banter():
    import json

    from app.router import LLMRouter, RouteResult, RouteSpec
    from app.storyteller import extract_prank_order_with_llm

    router_calls: list[str] = []

    class FakeExtractorRouter(LLMRouter):
        def __init__(self) -> None:
            super().__init__(routes=[RouteSpec("gemini", "gemini-3.1-flash-lite")])

        def call_route(self, route: RouteSpec, messages: list[dict], **_kw: object) -> RouteResult:
            user_txt = str(messages[-1]["content"])
            router_calls.append(user_txt)
            if "чтобы ты передал записку арсену" in user_txt or "оставь артуру" in user_txt:
                payload = {"is_order": True, "target": "Арсен", "effect_id": "god_note", "note_text": ""}
            elif "привет из афк" in user_txt:
                payload = {
                    "is_order": True,
                    "target": "арсену",
                    "effect_id": "god_note",
                    "note_text": "привет из афк",
                }
            elif "Сообщение игрока: кинь" in user_txt and "передай записку арсену" in user_txt:
                payload = {"is_order": True, "target": "Arsen", "effect_id": "god_note", "note_text": ""}
            else:
                payload = {"is_order": False}
            return RouteResult(
                content=json.dumps(payload, ensure_ascii=False),
                route_key=route.key,
                provider=route.provider,
                model_used=route.model_id,
                latency_ms=4,
            )

    router = FakeExtractorRouter()

    # 1. Ordinary banter MUST bypass LLM call completely (0 extra calls)
    banter = extract_prank_order_with_llm(
        "ну че погнали копать медь",
        router=router,
        requester="Dev",
        online_players=["Dev", "Arsen"],
    )
    assert banter is None
    assert len(router_calls) == 0

    # 2. Subjunctive past ("чтобы ты передал"), correction ("не не не ... оставь"), spoken quotes
    o1 = extract_prank_order_with_llm(
        "артур все таки я хочу чтобы ты передал записку арсену",
        router=router,
        requester="Dev",
        online_players=["Dev", "Arsen"],
    )
    assert o1 is not None and o1.effect_id == "god_note" and o1.target == "Arsen"

    o2 = extract_prank_order_with_llm(
        "не не не ты братцу арсену записку оставь артуру",
        router=router,
        requester="Dev",
        online_players=["Dev", "Arsen"],
    )
    assert o2 is not None and o2.effect_id == "god_note" and o2.target == "Arsen"

    o3 = extract_prank_order_with_llm(
        "ой артур братец мой записку арсену передай в кавычках пишу содержимое привет из афк",
        router=router,
        requester="Dev",
        online_players=["Dev", "Arsen"],
    )
    assert o3 is not None and o3.effect_id == "god_note" and o3.target == "Arsen"
    assert o3.note_text == "привет из афк"

    # 3. Short follow-up "кинь" resolves via recent_turns context
    o4 = extract_prank_order_with_llm(
        "кинь",
        router=router,
        requester="Dev",
        online_players=["Dev", "Arsen"],
        recent_turns=[
            {"role": "user", "player": "Dev", "text": "передай записку арсену"},
            {"role": "assistant", "player": "Бог А", "text": "не буду"},
        ],
        allow_implicit_self=True,
    )
    assert o4 is not None and o4.effect_id == "god_note" and o4.target == "Arsen"

    # 4. Question with prank noun triggers hint safely, LLM returns is_order=false -> None
    q = extract_prank_order_with_llm(
        "помнишь ты кидал записку арсену?",
        router=router,
        requester="Dev",
        online_players=["Dev", "Arsen"],
    )
    assert q is None


def test_voice_stream_uses_llm_extractor_history_and_prevents_split_brain_refusal(tmp_path, monkeypatch):
    import base64
    import json
    import struct
    from fastapi.testclient import TestClient
    import app.main as main_mod
    from app.bog_a import BogA
    from app.corpus import CorpusBundle, LorebookResolver
    from app.dossier import PlayerDossierStore
    from app.persona_state import AntiRepeatTracker, MoodEngine, ProactiveArbiter
    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings
    from app.router import LLMRouter, RouteResult, RouteSpec
    from app.trajectories import TrajectoryLogger
    from app.voice_stt import SttResult

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_ROUTES", "gemini:gemini-3.1-flash-lite")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.setenv("AUTO_FACT_EXTRACTION", "false")
    monkeypatch.setenv("VOICE_ENABLED", "false")
    monkeypatch.setenv("VISION_MEMORY_CAPTION", "false")
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)
    get_rag_settings.cache_clear()
    get_pipeline.cache_clear()

    spoken_clauses: list[str] = []
    next_transcript = ["артур все таки я хочу чтобы ты передал записку арсену"]

    class ReconcileTestRouter(LLMRouter):
        def __init__(self) -> None:
            super().__init__(routes=[RouteSpec("gemini", "gemini-3.1-flash-lite")])

        def call_route(self, route: RouteSpec, messages: list[dict], **kw: object) -> RouteResult:
            user_txt = str(messages[-1]["content"])
            if kw.get("response_format") == {"type": "json_object"}:
                if "чтобы ты передал записку арсену" in user_txt:
                    body = {"is_order": True, "target": "Arsen", "effect_id": "god_note", "note_text": "хватит спать"}
                elif "Сообщение игрока: кинь" in user_txt and "передал записку арсену" in user_txt:
                    body = {"is_order": True, "target": "Arsen", "effect_id": "god_note", "note_text": ""}
                else:
                    body = {"is_order": False}
                return RouteResult(
                    content=json.dumps(body, ensure_ascii=False),
                    route_key=route.key,
                    provider=route.provider,
                    model_used=route.model_id,
                    latency_ms=3,
                )
            # Simulate a split-brain fallback model that refuses despite execute_now!
            return RouteResult(
                content="сам передай дев\nне буду я такое писать",
                route_key=route.key,
                provider=route.provider,
                model_used=route.model_id,
                latency_ms=4,
            )

        def stream_route(self, route: RouteSpec, messages: list[dict], **kw: object):
            yield self.call_route(route, messages, **kw).content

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
    pcm = b"\x00\x00" * 1600
    wav_hdr = struct.pack(
        "<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + len(pcm), b"WAVE", b"fmt ", 16, 1, 1, 16000, 32000, 2, 16, b"data", len(pcm)
    )
    wav_b64 = base64.b64encode(wav_hdr + pcm).decode("ascii")

    class FakeStt:
        def is_active(self) -> bool:
            return True

        def configured(self) -> bool:
            return True

        def transcribe(self, _wav: bytes) -> SttResult:
            return SttResult(text=next_transcript[0], model="gigaam:ctc", latency_ms=5)

        def snapshot(self) -> dict:
            return {"active": True, "configured": True}

    class FakeLiveVoice:
        def is_active(self) -> bool:
            return True

        def configured(self) -> bool:
            return True

        async def preconnect(self, **_kw):
            return None

        async def synthesize_stream(self, text: str, **_kw):
            spoken_clauses.append(text)
            yield (b"\x01\x02" * 240, "fake-tts", "Orus", 24000)

        async def synthesize(self, text: str, **_kw):
            from types import SimpleNamespace
            spoken_clauses.append(text)
            return SimpleNamespace(
                pcm=b"\x01\x02" * 240, sample_rate=24000, duration_s=0.05, voice="Orus", model="fake-tts", ttfa_ms=5, latency_ms=5, error=None
            )

        def snapshot(self) -> dict:
            return {"active": True, "configured": True}

    with TestClient(main_mod.app) as client:
        monkeypatch.setattr(main_mod, "bog_arthur", BogA(router=ReconcileTestRouter(), corpus=corpus, n_fewshots=0))
        monkeypatch.setattr(main_mod, "trajectory_logger", TrajectoryLogger(tmp_path))
        monkeypatch.setattr(main_mod, "anti_repeat", AntiRepeatTracker())
        monkeypatch.setattr(main_mod, "mood_engine", MoodEngine(persist_path=tmp_path / "mood.json"))
        monkeypatch.setattr(
            main_mod,
            "proactive_arbiter",
            ProactiveArbiter(world_min_interval_sec=1500.0, order_cooldown_sec=0.0, world_order_interval_sec=0.0, poisson_window=False),
        )
        monkeypatch.setattr(main_mod, "dossier_store", PlayerDossierStore(persist_path=tmp_path / "dossiers.json"))
        monkeypatch.setattr(main_mod, "voice_stt", FakeStt())
        monkeypatch.setattr(main_mod, "live_voice", FakeLiveVoice())
        main_mod.get_playback_tracker().reset()

        events1: list[dict] = []
        with client.stream(
            "POST",
            "/voice/input/stream",
            json={
                "player": "Dev",
                "online_players": ["Dev", "Arsen"],
                "wav_b64": wav_b64,
                "whispering": True,
                "mic_mode": "always",
            },
        ) as resp:
            assert resp.status_code == 200
            for raw in resp.iter_lines():
                if raw.strip():
                    events1.append(json.loads(raw))

        wa1 = [e["world_action"] for e in events1 if e.get("type") == "world_action"]
        txt1 = " ".join(e.get("comment", "") for e in events1 if e.get("type") == "text")
        assert len(wa1) == 1
        assert wa1[0]["effect_id"] == "god_note"
        assert wa1[0]["target_player"] == "Arsen"
        assert wa1[0]["note"] == "хватит спать"
        assert "не буду" not in txt1.lower()
        assert "сам передай" not in txt1.lower()
        assert "записк" in txt1.lower()
        assert all("не буду" not in c.lower() for c in spoken_clauses)

        # Turn 2: bare follow-up "кинь" resolves target+effect from session history
        next_transcript[0] = "кинь"
        events2: list[dict] = []
        with client.stream(
            "POST",
            "/voice/input/stream",
            json={
                "player": "Dev",
                "online_players": ["Dev", "Arsen"],
                "wav_b64": wav_b64,
                "whispering": True,
                "mic_mode": "always",
            },
        ) as resp2:
            assert resp2.status_code == 200
            for raw in resp2.iter_lines():
                if raw.strip():
                    events2.append(json.loads(raw))

        wa2 = [e["world_action"] for e in events2 if e.get("type") == "world_action"]
        assert len(wa2) == 1 and wa2[0]["effect_id"] == "god_note" and wa2[0]["target_player"] == "Arsen"

    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()


def test_compound_prank_order_extracts_and_resolves_multiple_actions():
    import json

    from app.router import LLMRouter, RouteResult, RouteSpec
    from app.storyteller import (
        extract_prank_orders_with_llm,
        format_prank_orders_prompt_hint,
        resolve_prank_orders,
    )

    class CompoundRouter(LLMRouter):
        def __init__(self) -> None:
            super().__init__(routes=[RouteSpec("gemini", "gemini-3.1-flash-lite")])

        def call_route(self, route: RouteSpec, messages: list[dict], **_kw: object) -> RouteResult:
            payload = {
                "is_order": True,
                "actions": [
                    {"target": "Dev", "effect_id": "afk_nudge", "note_text": ""},
                    {"target": "Dev", "effect_id": "god_note", "note_text": "привет"},
                ],
            }
            return RouteResult(
                content=json.dumps(payload, ensure_ascii=False),
                route_key=route.key,
                provider=route.provider,
                model_used=route.model_id,
                latency_ms=4,
            )

    orders = extract_prank_orders_with_llm(
        "артур братец мой ты можешь толкнуть дева и еще записку ему дать с надписью привет",
        router=CompoundRouter(),
        requester="Arsen",
        online_players=["Dev", "Arsen"],
    )
    assert len(orders) == 2
    assert orders[0].effect_id == "afk_nudge" and orders[0].target == "Dev"
    assert orders[1].effect_id == "god_note" and orders[1].target == "Dev" and orders[1].note_text == "привет"

    resolutions = resolve_prank_orders(
        orders,
        requester_relation={"trust": 0.6, "annoyance": 0.2},
        target_relations={"dev": {"trust": 0.5, "annoyance": 0.2}},
        target_states={"dev": {"online": True, "proactive_mode": "on", "hp": 20.0}},
        online_players=["Dev", "Arsen"],
        requester_can_order=True,
        now=1000.0,
    )
    assert len(resolutions) == 2
    assert all(r.outcome == "execute_now" and r.world_action is not None for r in resolutions)
    assert resolutions[0].world_action.effect_id == "afk_nudge"
    assert resolutions[1].world_action.effect_id == "god_note"
    assert resolutions[1].world_action.note == "привет"

    hint = format_prank_orders_prompt_hint(resolutions, now=1000.0)
    assert "afk_nudge" in hint and "god_note" in hint and "привет" in hint


def test_voice_stream_and_events_emit_multiple_world_actions(tmp_path, monkeypatch):
    import base64
    import json
    import struct
    from fastapi.testclient import TestClient

    import app.main as main_mod
    from app.bog_a import BogA
    from app.corpus import CorpusBundle, LorebookResolver
    from app.dossier import PlayerDossierStore
    from app.persona_state import AntiRepeatTracker, MoodEngine, ProactiveArbiter
    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings
    from app.router import LLMRouter, RouteResult, RouteSpec
    from app.trajectories import TrajectoryLogger
    from app.voice_stt import SttResult

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_ROUTES", "gemini:gemini-3.1-flash-lite")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.setenv("AUTO_FACT_EXTRACTION", "false")
    monkeypatch.setenv("VOICE_ENABLED", "false")
    monkeypatch.setenv("VISION_MEMORY_CAPTION", "false")
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)
    get_rag_settings.cache_clear()
    get_pipeline.cache_clear()

    class MultiActionRouter(LLMRouter):
        def __init__(self) -> None:
            super().__init__(routes=[RouteSpec("gemini", "gemini-3.1-flash-lite")])

        def call_route(self, route: RouteSpec, messages: list[dict], **kw: object) -> RouteResult:
            if kw.get("response_format") == {"type": "json_object"}:
                body = {
                    "is_order": True,
                    "actions": [
                        {"target": "Dev", "effect_id": "afk_nudge", "note_text": ""},
                        {"target": "Dev", "effect_id": "god_note", "note_text": "не тупи"},
                    ],
                }
                return RouteResult(
                    content=json.dumps(body, ensure_ascii=False),
                    route_key=route.key,
                    provider=route.provider,
                    model_used=route.model_id,
                    latency_ms=3,
                )
            return RouteResult(
                content="толкнул дева и записку ему выдал",
                route_key=route.key,
                provider=route.provider,
                model_used=route.model_id,
                latency_ms=4,
            )

        def stream_route(self, route: RouteSpec, messages: list[dict], **kw: object):
            yield self.call_route(route, messages, **kw).content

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
    pcm = b"\x00\x00" * 1600
    wav_hdr = struct.pack(
        "<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + len(pcm), b"WAVE", b"fmt ", 16, 1, 1, 16000, 32000, 2, 16, b"data", len(pcm)
    )
    wav_b64 = base64.b64encode(wav_hdr + pcm).decode("ascii")

    class FakeStt:
        def is_active(self) -> bool:
            return True

        def configured(self) -> bool:
            return True

        def transcribe(self, _wav: bytes) -> SttResult:
            return SttResult(text="артур толкни дева и дай ему записку с текстом не тупи", model="gigaam:ctc", latency_ms=5)

        def snapshot(self) -> dict:
            return {"active": True, "configured": True}

    with TestClient(main_mod.app) as client:
        monkeypatch.setattr(main_mod, "bog_arthur", BogA(router=MultiActionRouter(), corpus=corpus, n_fewshots=0))
        monkeypatch.setattr(main_mod, "trajectory_logger", TrajectoryLogger(tmp_path))
        monkeypatch.setattr(main_mod, "anti_repeat", AntiRepeatTracker())
        monkeypatch.setattr(main_mod, "mood_engine", MoodEngine(persist_path=tmp_path / "mood.json"))
        monkeypatch.setattr(
            main_mod,
            "proactive_arbiter",
            ProactiveArbiter(world_min_interval_sec=1500.0, order_cooldown_sec=0.0, world_order_interval_sec=0.0, poisson_window=False),
        )
        monkeypatch.setattr(main_mod, "dossier_store", PlayerDossierStore(persist_path=tmp_path / "dossiers.json"))
        monkeypatch.setattr(main_mod, "voice_stt", FakeStt())
        main_mod.get_playback_tracker().reset()

        stream_evs: list[dict] = []
        with client.stream(
            "POST",
            "/voice/input/stream",
            json={
                "player": "Arsen",
                "online_players": ["Dev", "Arsen"],
                "wav_b64": wav_b64,
                "whispering": False,
                "mic_mode": "always",
            },
        ) as resp:
            assert resp.status_code == 200
            for raw in resp.iter_lines():
                if raw.strip():
                    stream_evs.append(json.loads(raw))

        wa_frames = [e for e in stream_evs if e.get("type") in {"world_action", "world_actions"}]
        collected = []
        for frame in wa_frames:
            if isinstance(frame.get("world_actions"), list):
                collected.extend(frame["world_actions"])
            elif isinstance(frame.get("world_action"), dict):
                collected.append(frame["world_action"])
        assert [a["effect_id"] for a in collected] == ["afk_nudge", "god_note"]
        assert collected[1]["note"] == "не тупи"

        # Also verify /events unary DM emits world_actions list with both actions
        ev_resp = client.post(
            "/events",
            json={
                "online_players": ["Dev", "Arsen"],
                "events": [
                    {
                        "event_id": "m-1",
                        "timestamp": 1000.0,
                        "player": "Arsen",
                        "type": "chat",
                        "payload": {
                            "message": "толкни дева и дай ему записку с текстом не тупи",
                            "private": True,
                            "recipient": "Arsen",
                        },
                    }
                ],
            },
        )
        assert ev_resp.status_code == 200
        j = ev_resp.json()
        assert [a["effect_id"] for a in j["world_actions"]] == ["afk_nudge", "god_note"]

    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()















