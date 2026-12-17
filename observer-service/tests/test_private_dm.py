from __future__ import annotations

import json
from pathlib import Path


def test_fact_store_isolates_global_and_private_scopes(tmp_path: Path) -> None:
    from app.rag.facts import GLOBAL_SCOPE, FactStore, private_scope
    from app.rag.sqlite_store import SqliteMemoryStore

    vec_writes: list[tuple[int, str, str]] = []
    # Legacy entries without 'scope' must load as global
    facts_file = tmp_path / "facts.json"
    facts_file.write_text(
        json.dumps([{"text": "база у болота", "origin": "explicit", "tier": "T1"}], ensure_ascii=False),
        encoding="utf-8",
    )

    db = SqliteMemoryStore(
        tmp_path / "memory.db",
        embedding_fingerprint="test:4",
        embedding_dims=4,
        vec_enabled=True,
    )
    fs = FactStore(
        facts_file,
        store=db,
        on_vector_write=lambda fid, txt, sc: (
            vec_writes.append((fid, txt, sc)),
            db.set_fact_vector(fid, sc, [0.5, 0.1, 0.0, 0.0]),
        ),
    )
    assert len(fs.all()) == 1
    assert fs.all()[0].scope == GLOBAL_SCOPE

    # Private facts across two players + identical text in two different scopes must persist separately
    assert fs.remember("спрятал алмазы под дубом", scope=private_scope("Dev"), player="Dev", tier="T1")
    assert fs.remember("тайник в пещере", scope=private_scope("Арсен"), player="Арсен", tier="T1")
    assert fs.remember("мой секрет", scope=private_scope("Dev"), player="Dev", tier="T1")
    assert fs.remember("мой секрет", scope=private_scope("Арсен"), player="Арсен", tier="T1")

    assert len(vec_writes) == 4
    # Default global prompt block must NOT leak private facts
    global_block = fs.as_prompt_block(query="алмазы тайник база секрет")
    assert "база у болота" in global_block
    assert "алмазы" not in global_block
    assert "тайник" not in global_block
    assert "мой секрет" not in global_block

    # Dev DM prompt block sees global + private:dev, NEVER private:arsen
    dev_block = fs.as_prompt_block(
        query="алмазы тайник база",
        allowed_scopes={GLOBAL_SCOPE, private_scope("Dev")},
    )
    assert "база у болота" in dev_block
    assert "спрятал алмазы под дубом" in dev_block
    assert "[личное]" in dev_block
    assert "тайник в пещере" not in dev_block

    # Partitioned vec0/FTS5 search NEVER leaks private:* into global or other player scopes
    g_hits = db.search_facts(
        "алмазы тайник секрет",
        query_vector=[0.5, 0.1, 0.0, 0.0],
        allowed_scopes={GLOBAL_SCOPE},
        limit=10,
    )
    assert all("алмазы" not in h["text"] and "тайник" not in h["text"] and "секрет" not in h["text"] for h in g_hits)
    dev_hits = db.search_facts(
        "алмазы тайник",
        query_vector=[0.5, 0.1, 0.0, 0.0],
        allowed_scopes={GLOBAL_SCOPE, private_scope("Dev")},
        limit=10,
    )
    assert any("алмазы" in h["text"] for h in dev_hits)
    assert all("тайник в пещере" not in h["text"] for h in dev_hits)
    db.close()


def test_session_memory_isolates_private_threads_and_preserves_global_history(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from app.rag.facts import GLOBAL_SCOPE, private_scope
    from app.rag.session import SessionMemory
    from app.rag.sqlite_store import SqliteMemoryStore

    vec_writes: list[tuple[int, str, str]] = []
    history_file = tmp_path / "history.json"
    # Legacy entry without 'scope' -> must load as global
    history_file.write_text(
        json.dumps([{"role": "event", "text": "старый глобал ход", "player": "Dev", "ts": 1.0}], ensure_ascii=False),
        encoding="utf-8",
    )

    db = SqliteMemoryStore(
        tmp_path / "memory.db",
        embedding_fingerprint="test:4",
        embedding_dims=4,
        vec_enabled=True,
    )
    settings = SimpleNamespace(session_recent=6)
    sm = SessionMemory(
        store=db,
        settings=settings,
        persist_path=history_file,
        on_vector_write=lambda tid, txt, sc: (
            vec_writes.append((tid, txt, sc)),
            db.set_history_vector(tid, sc, [0.4, 0.2, 0.0, 0.0]),
        ),
    )

    sm.add("event", "Костян спалил провод", player="Костян", event_type="tilt_discharge")
    sm.add("observer", "костян опять электрик от бога")

    # Add 14 Dev DM turns (> maxlen=12) — must NOT evict global history!
    dev_sc = private_scope("Dev")
    for i in range(14):
        sm.add("event", f"девовый секрет {i}", player="Dev", event_type="chat", scope=dev_sc)
    sm.add("observer", "тихо дев не ори про сундук", scope=dev_sc)

    arsen_sc = private_scope("Арсен")
    sm.add("event", "арсений в тайнике", player="Арсен", event_type="chat", scope=arsen_sc)
    sm.add("observer", "арсен тише палишься", scope=arsen_sc)

    assert len(vec_writes) >= 2
    g_search = db.search_history(
        "секрет сундук",
        query_vector=[0.4, 0.2, 0.0, 0.0],
        allowed_scopes={GLOBAL_SCOPE},
        limit=10,
    )
    assert all("девовый секрет" not in h["text"] and "арсений в тайнике" not in h["text"] for h in g_search)

    global_recent = sm.recent(scope=GLOBAL_SCOPE)
    assert any("Костян спалил провод" in t.text for t in global_recent)
    assert any("старый глобал ход" in t.text for t in global_recent)

    global_block = sm.as_prompt_block(scope=GLOBAL_SCOPE)
    assert "Костян спалил провод" in global_block
    assert "девовый секрет" not in global_block
    assert "арсений в тайнике" not in global_block

    assert sm.recent_observer_lines(5, scope=GLOBAL_SCOPE) == ["костян опять электрик от бога"]

    dev_block = sm.as_prompt_block(scope=dev_sc)
    assert "Костян спалил провод" in dev_block  # brief world context kept
    assert "[ЛС]" in dev_block
    assert "тихо дев не ори про сундук" in dev_block
    assert "арсений в тайнике" not in dev_block
    assert "арсен тише палишься" not in dev_block

    # Reload from SQLite preserves isolated scopes
    sm2 = SessionMemory(store=db, settings=settings, persist_path=history_file)
    assert "тихо дев не ори про сундук" not in sm2.as_prompt_block(scope=GLOBAL_SCOPE)
    assert "тихо дев не ори про сундук" in sm2.as_prompt_block(scope=dev_sc)
    db.close()


def test_dream_engine_partitions_t2_and_t1_strictly_by_scope(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from app.rag.dream import DreamEngine
    from app.rag.facts import GLOBAL_SCOPE, FactStore, private_scope

    fs = FactStore(tmp_path / "facts.json")
    dev_sc = private_scope("Dev")
    arsen_sc = private_scope("Арсен")

    # Exact text in two scopes: private:dev gets 2 confirmations, private:arsen stays at 1
    fs.remember("секрет базы", origin="auto", player="Dev", tier="T2", scope=dev_sc)
    fs.remember("секрет базы", origin="auto", player="Dev", tier="T2", scope=dev_sc)
    fs.remember("секрет базы", origin="auto", player="Арсен", tier="T2", scope=arsen_sc)
    fs.remember("общий план", origin="auto", player="Костян", tier="T2", scope=GLOBAL_SCOPE)

    # Also add 2 T2 facts per scope so LLM merge runs on separate payloads per scope
    fs.remember("схрон у дуба", origin="auto", player="Dev", tier="T2", scope=dev_sc)
    fs.remember("глобальная ферма железа", origin="auto", player="Костян", tier="T2", scope=GLOBAL_SCOPE)

    seen_payloads: list[str] = []

    class FakeRouter:
        ready = True

        def complete(self, messages, **kwargs):
            user_txt = messages[-1]["content"]
            seen_payloads.append(user_txt)
            # No payload may mix private:dev and global or private:arsen facts!
            if "схрон у дуба" in user_txt:
                assert "глобальная ферма железа" not in user_txt
                assert "общий план" not in user_txt
            return SimpleNamespace(content='{"clusters": [], "invalidate": []}')

    engine = DreamEngine(fs, tmp_path / "dream_history", router=FakeRouter())
    report = engine.run(use_llm=True)

    assert "секрет базы" in report.promoted
    assert len(fs.by_tier("T1", scope=dev_sc)) == 1
    assert len(fs.by_tier("T1", scope=arsen_sc)) == 0
    assert len(fs.by_tier("T2", scope=arsen_sc)) == 1
    assert len(fs.by_tier("T1", scope=GLOBAL_SCOPE)) == 0
    assert len(seen_payloads) == 2  # global (2 T2) and private:dev (2 T2); private:arsen (1 T2) skipped


def test_events_private_dm_isolates_memory_ledger_antirepeat_and_returns_recipient(monkeypatch, tmp_path: Path) -> None:
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from app import main as main_mod
    from app.rag.extract import MemoryGateDecision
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

    seen_prompts: list[str] = []

    with TestClient(main_mod.app) as client:
        assert main_mod.bog_arthur is not None

        def fake_call(route: RouteSpec, messages: list[dict], **kwargs: object) -> SimpleNamespace:
            last = messages[-1]["content"]
            txt = last[0]["text"] if isinstance(last, list) else str(last)
            seen_prompts.append(txt)
            reply_txt = (
                "секретный пароль дуба 777 запомнил"
                if "[ЛС от Dev]" in txt
                else "хз че ты там ищешь"
            )
            return SimpleNamespace(
                content=reply_txt,
                route_key=route.key,
                provider=route.provider,
                model_used=route.key,
                latency_ms=10,
            )

        monkeypatch.setattr(main_mod.bog_arthur.router, "call_route", fake_call)
        monkeypatch.setattr(
            main_mod,
            "validate_explicit_memory",
            lambda *a, **kw: MemoryGateDecision(
                verdict="commit",
                fact="мой схрон под дубом",
                tag="Факт",
                subject="Dev",
            ),
        )

        # 1. Dev sends Private DM with explicit remember command
        r_dm1 = client.post(
            "/events",
            json={
                "online_players": ["Dev", "Арсен"],
                "events": [
                    {
                        "event_id": "dm-1",
                        "timestamp": 1.0,
                        "player": "Dev",
                        "type": "chat",
                        "payload": {
                            "message": "Артур запомни: мой схрон под дубом",
                            "private": True,
                            "recipient": "Dev",
                        },
                    }
                ],
            },
        )
        assert r_dm1.status_code == 200
        d1 = r_dm1.json()
        assert d1["private"] is True
        assert d1["recipient"] == "Dev"
        assert "секретный пароль дуба 777" in (d1["comment"] or "")
        assert "[ЛС от Dev]" in seen_prompts[-1]
        assert "[ЛИЧКА с Dev]" in seen_prompts[-1]

        # 2. Public chat from Arsen asking about the secret -> ZERO leakage!
        r_pub = client.post(
            "/events",
            json={
                "online_players": ["Dev", "Арсен"],
                "events": [
                    {
                        "event_id": "pub-1",
                        "timestamp": 2.0,
                        "player": "Арсен",
                        "type": "chat",
                        "payload": {"message": "где схрон под дубом и пароль?"},
                    }
                ],
            },
        )
        assert r_pub.status_code == 200
        d2 = r_pub.json()
        assert d2["private"] is False
        assert d2["recipient"] is None
        pub_prompt = seen_prompts[-1]
        assert "мой схрон под дубом" not in pub_prompt
        assert "секретный пароль дуба 777" not in pub_prompt

        # 3. Dev asks in Private DM -> sees own private fact & DM reply history
        r_dm2 = client.post(
            "/events",
            json={
                "online_players": ["Dev", "Арсен"],
                "events": [
                    {
                        "event_id": "dm-2",
                        "timestamp": 3.0,
                        "player": "Dev",
                        "type": "chat",
                        "payload": {
                            "message": "где мой схрон?",
                            "private": True,
                            "recipient": "Dev",
                        },
                    }
                ],
            },
        )
        assert r_dm2.status_code == 200
        assert r_dm2.json()["private"] is True
        dm2_prompt = seen_prompts[-1]
        assert "мой схрон под дубом" in dm2_prompt
        assert "секретный пароль дуба 777" in dm2_prompt

        # 4. /memory?scope=global hides private:dev, /memory?scope=all shows it with scope tag
        mem_global = client.get("/memory?scope=global").json()
        assert all("схрон под дубом" not in f["text"] for f in mem_global["facts"])
        mem_all = client.get("/memory?scope=all").json()
        priv_facts = [f for f in mem_all["facts"] if "схрон под дубом" in f["text"]]
        assert len(priv_facts) == 1
        assert priv_facts[0]["scope"] == "private:dev"

    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()


def test_turn_lock_serializes_concurrent_turns_and_skips_proactive_when_busy(monkeypatch, tmp_path: Path) -> None:
    import asyncio
    import threading
    import time
    from types import SimpleNamespace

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

    active_calls = 0
    max_concurrent = 0
    call_guard = threading.Lock()
    entered_first = asyncio.Event()

    async def run_scenario() -> tuple[list[dict], dict]:
        async with main_mod.app.router.lifespan_context(main_mod.app):
            assert main_mod.bog_arthur is not None
            loop = asyncio.get_running_loop()

            def slow_call(route: RouteSpec, messages: list[dict], **kwargs: object) -> SimpleNamespace:
                nonlocal active_calls, max_concurrent
                with call_guard:
                    active_calls += 1
                    max_concurrent = max(max_concurrent, active_calls)
                loop.call_soon_threadsafe(entered_first.set)
                time.sleep(0.15)
                with call_guard:
                    active_calls -= 1
                return SimpleNamespace(
                    content="ок",
                    route_key=route.key,
                    provider=route.provider,
                    model_used=route.key,
                    latency_ms=150,
                )

            monkeypatch.setattr(main_mod.bog_arthur.router, "call_route", slow_call)

            req1 = main_mod.EventsRequest(
                online_players=["Dev"],
                events=[
                    main_mod.GameEvent(
                        event_id="c1",
                        timestamp=1.0,
                        player="Dev",
                        type="chat",
                        payload={"message": "первый", "private": True, "recipient": "Dev"},
                    )
                ],
            )
            req2 = main_mod.EventsRequest(
                online_players=["Dev", "Арсен"],
                events=[
                    main_mod.GameEvent(
                        event_id="c2",
                        timestamp=1.1,
                        player="Арсен",
                        type="chat",
                        payload={"message": "второй"},
                    )
                ],
            )
            req_pulse = main_mod.EventsRequest(
                online_players=["Dev", "Арсен"],
                events=[
                    main_mod.GameEvent(
                        event_id="p1",
                        timestamp=1.2,
                        player="Dev",
                        type="server_pulse",
                        payload={"anchors": [{"kind": "chat_silence", "minutes": 20}]},
                    )
                ],
            )

            t1 = asyncio.create_task(main_mod.receive_events(req1))
            await entered_first.wait()
            t2 = asyncio.create_task(main_mod.receive_events(req2))
            res_pulse = await main_mod.receive_events(req_pulse)
            r1, r2 = await asyncio.gather(t1, t2)
            return [r1.model_dump(), r2.model_dump()], res_pulse.model_dump()

    replies, pulse_res = asyncio.run(run_scenario())
    assert max_concurrent == 1
    assert replies[0]["private"] is True and replies[0]["recipient"] == "Dev"
    assert replies[1]["private"] is False and replies[1]["recipient"] is None
    assert pulse_res["comment"] is None

    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()

