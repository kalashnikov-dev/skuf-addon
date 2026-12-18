"""TDD Increment 4: DreamEngine v2 (NREM + frontier-only REM with deny-pattern guard + rollback)."""

from __future__ import annotations

import json
import time
from pathlib import Path


def test_rem_deny_pattern_allows_free_frontier_and_blocks_weak_models() -> None:
    from app.rag.dream import is_frontier_rem_route

    # Frontier models (including :free routes from non-Gemini providers) must be allowed
    assert is_frontier_rem_route("gemini:gemini-4-hydrogen") is True
    assert is_frontier_rem_route("kilo:nvidia/nemotron-3.5-super-vl:free") is True
    assert is_frontier_rem_route("openrouter:deepseek/deepseek-r1:free") is True
    assert is_frontier_rem_route("anthropic:claude-sonnet-4-6") is True

    # Weak/lightweight models must be blocked for REM
    assert is_frontier_rem_route("gemini:gemini-3.1-flash-lite") is False
    assert is_frontier_rem_route("openai:gpt-5-nano") is False
    assert is_frontier_rem_route("openai:gpt-4o-mini") is False
    assert is_frontier_rem_route("anthropic:claude-haiku-4.5") is False
    assert is_frontier_rem_route("ollama:qwen3-8b") is False


def test_nrem_provenance_decay_stale_plan_roast_and_weak_rem_skip(tmp_path: Path) -> None:
    from app.rag.dream import DreamEngine
    from app.rag.facts import FactStore
    from app.rag.sqlite_store import SqliteMemoryStore
    from app.router import LLMRouter, RouteSpec

    db_path = tmp_path / "memory.db"
    store = SqliteMemoryStore(db_path, vec_enabled=False)
    facts = FactStore(db_path, store=store)
    try:
        now = time.time()
        valid_tid = store.add_history(
            role="event", text="Dev: переехал в снежный биом", player="Dev", event_type="chat", ts=now, scope="global"
        )
        # Fact with valid provenance
        facts.remember("Dev живет в снежном биоме", origin="auto", tier="T1", player="Dev", source_turn_ids=[valid_tid])
        # Fact with forged/missing provenance -> NREM flags/invalidates
        facts.remember("Придуманный факт из ниоткуда", origin="auto", tier="T1", player="Dev", source_turn_ids=[999999])
        # Stale unfulfilled plan older than 3 days -> NREM converts to missed-plan roast
        facts.remember(
            "Arsen обещал построить доменную печь до утра",
            origin="explicit",
            tier="T1",
            player="Arsen",
            subject="Arsen",
        )
        for f in facts.all():
            if "обещал построить" in f.text:
                f.ts = now - 4 * 86400.0
                f.valid_at = f.ts
                f.last_accessed_ts = f.ts
                facts._sync_fact(f)

        # Weak-only router: NREM must still run, REM must skip without calling LLM
        called_routes: list[str] = []

        class _WeakOnlyRouter(LLMRouter):
            def call_route(self, route, messages, **kwargs):
                called_routes.append(route.key)
                raise AssertionError("Weak route must NEVER be called during REM!")

        weak_router = _WeakOnlyRouter([RouteSpec("gemini", "gemini-3.1-flash-lite")])
        engine = DreamEngine(facts, tmp_path / "dream_history", router=weak_router)

        rep = engine.run(dry_run=False)
        assert called_routes == []
        assert rep.rem_ran is False
        assert rep.rem_skipped_reason == "no_frontier_route"
        assert "Придуманный факт из ниоткуда" in rep.provenance_flagged
        assert len(rep.stale_plans_roasted) == 1
        assert any("провал" in f.tag.lower() and "доменн" in f.text.lower() for f in facts.all())

        # Poisoned provenance fact is softly invalidated
        poisoned = next(f for f in facts.all(include_invalidated=True) if "Придуманный факт" in f.text)
        assert poisoned.invalid_at is not None
        assert poisoned.invalidation_reason == "missing_provenance"
    finally:
        store.close()


def test_frontier_rem_updates_labels_and_story_arc_with_full_rollback(tmp_path: Path) -> None:
    from app.rag.dream import DreamEngine
    from app.rag.facts import FactStore
    from app.rag.sqlite_store import SqliteMemoryStore
    from app.router import LLMRouter, RouteResult, RouteSpec

    db_path = tmp_path / "memory.db"
    store = SqliteMemoryStore(db_path, vec_enabled=False)
    facts = FactStore(db_path, store=store)
    try:
        facts.remember("Иван запустил первый паровой бойлер", origin="explicit", tier="T1", player="Ivan")
        store.upsert_player_relation(
            player_key="ivan",
            display_name="Ivan",
            respect=0.65,
            annoyance=0.15,
            trust=0.60,
            labels=["новичок"],
        )
        store.set_story_arc("Глава 1: Копают камень и уголь.")

        seen_calls: list[tuple[str, str | None]] = []

        class _MixedRouter(LLMRouter):
            def call_route(self, route, messages, *, reasoning_effort=None, **kwargs):
                seen_calls.append((route.key, reasoning_effort))
                sys_txt = messages[0]["content"]
                if "StoryArc" in sys_txt or "ярлыки" in sys_txt:
                    payload = {
                        "relation_labels": {"ivan": ["паровой инженер", "аккуратный"]},
                        "story_arc": (
                            "Глава 1: Паровой век в разгаре.\n"
                            "Иван поднял первый бойлер.\n"
                            "Линия 3\nЛиния 4\nЛиния 5\nЛиния 6 лишняя"
                        ),
                    }
                    return RouteResult(
                        content=json.dumps(payload, ensure_ascii=False),
                        route_key=route.key,
                        provider=route.provider,
                        model_used=route.model_id,
                        latency_ms=10,
                    )
                return RouteResult(content='{"invalidate": []}', route_key=route.key, provider=route.provider, model_used=route.model_id, latency_ms=5)

        mixed = _MixedRouter(
            [
                RouteSpec("gemini", "gemini-3.1-flash-lite"),
                RouteSpec("kilo", "nvidia/nemotron-3.5-super-vl:free"),
            ]
        )
        engine = DreamEngine(facts, tmp_path / "dream_history", router=mixed)
        rep = engine.run(dry_run=False)

        assert rep.rem_ran is True
        assert rep.rem_skipped_reason is None
        # Only non-denied frontier route called, with high effort
        assert len(seen_calls) >= 1
        assert all(rk == "kilo:nvidia/nemotron-3.5-super-vl:free" for rk, _ in seen_calls)
        assert any(eff == "high" for _, eff in seen_calls)

        ivan_after = store.get_player_relation("ivan")
        assert ivan_after["labels"] == ["паровой инженер", "аккуратный"]
        arc_after = store.get_story_arc("main")
        assert "Паровой век" in arc_after
        assert len(arc_after.splitlines()) == 5
        assert "Линия 6" not in arc_after

        # Rollback restores pre-dream labels & StoryArc too
        rb = engine.rollback(rep.dream_id)
        assert rb["ok"] is True
        assert store.get_player_relation("ivan")["labels"] == ["новичок"]
        assert store.get_story_arc("main") == "Глава 1: Копают камень и уголь."
    finally:
        store.close()


def test_dream_guards_protect_explicit_facts_filter_phantom_players_and_nvidia_nim(
    monkeypatch, tmp_path: Path
) -> None:
    from app.rag.dream import DreamEngine, is_frontier_rem_route
    from app.rag.facts import FactStore
    from app.rag.sqlite_store import SqliteMemoryStore
    from app.router import DEFAULT_PROVIDERS, LLMRouter, RouteResult, RouteSpec

    assert "nvidia" in DEFAULT_PROVIDERS
    assert DEFAULT_PROVIDERS["nvidia"].base_url == "https://integrate.api.nvidia.com/v1"
    assert DEFAULT_PROVIDERS["nvidia"].api_key_env == "NVIDIA_API_KEY"
    assert is_frontier_rem_route("nvidia:z-ai/glm-5.3-flash") is True
    assert is_frontier_rem_route("nvidia:minimaxai/minimax-m3.1-flash") is True

    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-test-key")
    monkeypatch.setenv(
        "DREAM_ROUTES",
        "nvidia:z-ai/glm-5.3-flash,nvidia:minimaxai/minimax-m3.1-flash",
    )
    nim_router = LLMRouter.from_env(routes_env="DREAM_ROUTES", fallback_default=False, failure_threshold=1)
    assert [r.key for r in nim_router.routes] == [
        "nvidia:z-ai/glm-5.3-flash",
        "nvidia:minimaxai/minimax-m3.1-flash",
    ]
    assert nim_router.breaker.failure_threshold == 1

    db_path = tmp_path / "memory.db"
    store = SqliteMemoryStore(db_path, vec_enabled=False)
    facts = FactStore(db_path, store=store)
    try:
        facts.remember("Координаты базы Dev 100 -200", origin="explicit", tier="T1", player="Dev")
        facts.remember("Костян любит копать медь", origin="dream", tier="T1", player="Kostyan", protected=False)
        facts.remember("Костян перешел на железо", origin="dream", tier="T1", player="Kostyan", protected=False)
        store.upsert_player_relation(
            player_key="dev",
            display_name="Dev",
            respect=0.5,
            annoyance=0.2,
            trust=0.5,
            labels=[],
        )

        class _HallucinatingRouter(LLMRouter):
            def call_route(self, route, messages, **kwargs):
                sys_txt = messages[0]["content"]
                if "StoryArc" in sys_txt or "ярлыки" in sys_txt:
                    return RouteResult(
                        content=json.dumps(
                            {
                                "relation_labels": {
                                    "dev": ["инженер"],
                                    "фантом_игрок": ["выдуманный"],
                                },
                                "story_arc": "Глава 1: Тест гардов.",
                            },
                            ensure_ascii=False,
                        ),
                        route_key=route.key,
                        provider=route.provider,
                        model_used=route.model_id,
                        latency_ms=5,
                    )
                return RouteResult(
                    content=json.dumps(
                        {
                            "invalidate": [
                                {"text": "Координаты базы Dev 100 -200", "reason": "выдумка"},
                                {"text": "Костян любит копать медь", "reason": "перешел на железо"},
                            ]
                        },
                        ensure_ascii=False,
                    ),
                    route_key=route.key,
                    provider=route.provider,
                    model_used=route.model_id,
                    latency_ms=5,
                )

        router = _HallucinatingRouter(
            [
                RouteSpec("nvidia", "z-ai/glm-5.3-flash"),
                RouteSpec("nvidia", "minimaxai/minimax-m3.1-flash"),
            ],
            failure_threshold=1,
        )
        engine = DreamEngine(facts, tmp_path / "dream_history", router=router)
        rep = engine.run(dry_run=False)

        # Protected explicit fact MUST NOT be invalidated by REM contradiction hallucination
        prot = next(f for f in facts.all() if "100 -200" in f.text)
        assert prot.invalid_at is None
        assert not any("100 -200" in item["text"] for item in rep.invalidated)
        # Non-protected T1 fact CAN be invalidated
        assert any("копать медь" in item["text"] for item in rep.invalidated)

        # Known player updated, hallucinated phantom player skipped
        assert store.get_player_relation("dev")["labels"] == ["инженер"]
        assert store.get_player_relation("фантом_игрок") is None
        assert "фантом_игрок" not in rep.relation_labels_updated
    finally:
        store.close()
