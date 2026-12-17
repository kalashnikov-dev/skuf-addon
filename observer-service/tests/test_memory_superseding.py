from __future__ import annotations

import time
from pathlib import Path


def test_as_prompt_block_matches_russian_stem_and_surfaces_private_t1_with_age(tmp_path: Path) -> None:
    from app.rag.facts import FactStore

    store = FactStore(tmp_path / "facts.json")
    now = time.time()

    assert store.remember("Координаты базы -1000 500", player="Dev", scope="global", tier="T1")
    assert store.remember(
        "Секретный сундук игрока Dev находится на координатах 1000, 500",
        player="Dev",
        scope="private:dev",
        tier="T1",
    )

    # Backdate facts so relative ordering and age formatting are exercised deterministically
    for f in store.all():
        if "-1000 500" in f.text:
            f.ts = now - 7200.0
        elif "1000, 500" in f.text:
            f.ts = now - 120.0

    dm_block = store.as_prompt_block(
        query="скажи координаты моей нычки",
        allowed_scopes={"global", "private:dev"},
    )
    assert "1000, 500" in dm_block
    assert "[личное]" in dm_block
    assert "мин назад" in dm_block
    assert dm_block.index("1000, 500") < dm_block.index("-1000 500")

    # Synonym query with zero lexical overlap still keeps recent private T1 facts in DM
    syn_block = store.as_prompt_block(
        query="где моя нычка?",
        allowed_scopes={"global", "private:dev"},
    )
    assert "1000, 500" in syn_block

    # Global scope must never leak private T1 facts
    global_block = store.as_prompt_block(
        query="где моя нычка?",
        allowed_scopes={"global"},
    )
    assert "1000, 500" not in global_block


def test_pipeline_excludes_only_actually_rendered_facts_from_semantic_results(
    monkeypatch, tmp_path: Path
) -> None:
    from app.rag.pipeline import RagPipeline
    from app.rag.retriever import RetrievalResult
    from app.rag.settings import get_rag_settings

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("RAG_ENABLED", "false")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    get_rag_settings.cache_clear()
    pipe = RagPipeline()
    pipe.startup()
    try:
        assert pipe.remember_fact("Координаты базы -1000 500", player="Dev", scope="global", tier="T1")
        assert pipe.remember_fact("Секретный сундук на 1000, 500", player="Dev", scope="global", tier="T1")

        class _FakeRetriever:
            def retrieve(self, query: str, **kwargs):
                return RetrievalResult(
                    lore=[],
                    memory=[],
                    query=query,
                    facts=[{"tier": "T1", "tag": "Факт", "text": "Секретный сундук на 1000, 500"}],
                )

        pipe.retriever = _FakeRetriever()
        ctx = pipe.build_context("скажи координаты базы", scope="global")
        assert "Координаты базы -1000 500" in ctx.block
        assert "Секретный сундук на 1000, 500" in ctx.block
    finally:
        pipe.shutdown()


def test_validate_explicit_memory_returns_superseded_texts_only_when_conflicting() -> None:
    from types import SimpleNamespace

    from app.rag.extract import validate_explicit_memory

    seen_prompts: list[str] = []

    class _StubRouter:
        ready = True

        def __init__(self, payload: str) -> None:
            self.payload = payload

        def complete(self, messages: list[dict], **kwargs: object) -> SimpleNamespace:
            seen_prompts.append(messages[-1]["content"])
            return SimpleNamespace(content=self.payload)

    existing = ["Координаты базы -1000 500", "Секретный сундук на 1000, 500"]

    d_update = validate_explicit_memory(
        _StubRouter(
            '{"verdict": "commit", "fact": "Координаты базы 500 200", "tag": "Факт", '
            '"subject": "База", "supersede": [1], "reason": "новые координаты базы"}'
        ),
        "новая база на 500 200",
        player="Dev",
        existing_facts=existing,
    )
    assert "1. Координаты базы -1000 500" in seen_prompts[0]
    assert "2. Секретный сундук на 1000, 500" in seen_prompts[0]
    assert d_update.verdict == "commit"
    assert d_update.supersede_texts == ["Координаты базы -1000 500"]

    d_keep = validate_explicit_memory(
        _StubRouter(
            '{"verdict": "commit", "fact": "Печка в цеху", "tag": "Факт", '
            '"subject": null, "supersede": [], "reason": "другой объект"}'
        ),
        "печка в цеху",
        player="Dev",
        existing_facts=existing,
    )
    assert d_keep.supersede_texts == []


def test_events_explicit_remember_supersedes_old_fact_in_same_scope_and_keeps_other_scopes(
    monkeypatch, tmp_path: Path
) -> None:
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from app import main as main_mod
    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings
    from app.router import RouteSpec

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_ROUTES", "kilo:nvidia/nemotron-3.5-super-vl:free")
    monkeypatch.setenv("EXTRACT_ROUTES", "kilo:nvidia/nemotron-3.5-super-vl:free")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.setenv("AUTO_FACT_EXTRACTION", "false")
    monkeypatch.setenv("VOICE_ENABLED", "false")
    monkeypatch.setenv("RAG_ENABLED", "false")
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)

    get_rag_settings.cache_clear()
    get_pipeline.cache_clear()

    with TestClient(main_mod.app) as client:
        pipe = get_pipeline()
        assert pipe.remember_fact("Координаты базы -1000 500", player="Dev", scope="global", tier="T1")
        assert pipe.remember_fact("База у болота 120", player="Dev", scope="private:dev", tier="T1")

        def fake_boga_call(route: RouteSpec, messages: list[dict], **kwargs: object) -> SimpleNamespace:
            return SimpleNamespace(
                content="записал новую базу",
                route_key=route.key,
                provider=route.provider,
                model_used=route.key,
                latency_ms=10,
            )

        def fake_extract_call(route: RouteSpec, messages: list[dict], **kwargs: object) -> SimpleNamespace:
            return SimpleNamespace(
                content='{"verdict": "commit", "fact": "Координаты базы 500 200", "tag": "Факт", '
                '"subject": "База", "supersede": [1], "reason": "новые координаты базы"}',
                route_key=route.key,
                provider=route.provider,
                model_used=route.key,
                latency_ms=10,
            )

        monkeypatch.setattr(main_mod.bog_arthur.router, "call_route", fake_boga_call)
        monkeypatch.setattr(main_mod.extract_router, "call_route", fake_extract_call)

        resp = client.post(
            "/events",
            json={
                "online_players": ["Dev"],
                "events": [
                    {
                        "event_id": "e1",
                        "timestamp": 1.0,
                        "player": "Dev",
                        "type": "chat",
                        "payload": {"message": "Артур запомни: база теперь на 500 200"},
                    }
                ],
            },
        )
        assert resp.status_code == 200

        active_global = [f["text"] for f in client.get("/memory?scope=global").json()["facts"]]
        assert "Координаты базы 500 200" in active_global
        assert "Координаты базы -1000 500" not in active_global

        # Verify soft-invalidation metadata on superseded global fact, and private scope untouched
        all_facts = pipe.facts.all(include_invalidated=True)
        old_global = next(f for f in all_facts if f.text == "Координаты базы -1000 500")
        assert old_global.invalid_at is not None
        assert old_global.invalidation_reason == "superseded"

        active_private = [f["text"] for f in client.get("/memory?scope=private:dev").json()["facts"]]
        assert "База у болота 120" in active_private

    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()
