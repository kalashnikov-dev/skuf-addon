"""TDD Increment 1: FadeMem Weibull decay, Active/Dormant/Silent, Protected, recall cooldown & «забудь X»."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace


def test_fademem_schema_migration_and_differential_decay(tmp_path: Path) -> None:
    from app.rag.facts import (
        FactStore,
        classify_fademem_state,
        compute_fademem_strength,
    )
    from app.rag.sqlite_store import SqliteMemoryStore

    db_path = tmp_path / "memory.db"
    # Simulate an older schema without FadeMem columns
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE facts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            text TEXT NOT NULL,
            norm_key TEXT NOT NULL,
            origin TEXT NOT NULL DEFAULT 'auto',
            subject TEXT,
            source_player TEXT,
            ts REAL NOT NULL,
            tier TEXT NOT NULL DEFAULT 'T2',
            tag TEXT NOT NULL DEFAULT 'Факт',
            confirmations INTEGER NOT NULL DEFAULT 1,
            valid_at REAL NOT NULL,
            invalid_at REAL,
            invalidation_reason TEXT,
            scope TEXT NOT NULL DEFAULT 'global',
            UNIQUE(scope, norm_key)
        );
        INSERT INTO facts(text, norm_key, origin, source_player, ts, tier, valid_at, scope)
        VALUES ('Иван любит медь', 'иван любит медь', 'auto', 'Ivan', 1000.0, 'T2', 1000.0, 'global');
        """
    )
    conn.commit()
    conn.close()

    store = SqliteMemoryStore(db_path, vec_enabled=False)
    facts = FactStore(db_path, store=store)
    try:
        cols = {
            r[1]
            for r in store._conn.execute("PRAGMA table_info(facts)").fetchall()
        }
        assert {"access_count", "last_accessed_ts", "importance", "protected", "strength", "source_turn_ids"} <= cols

        now = time.time()
        # Non-protected T2 vs non-protected T1 vs protected explicit fact
        assert facts.remember("В сундуке лежала пара досок", origin="auto", tier="T2", player="Dev")
        assert facts.remember("Арсен переехал в зимний биом", origin="dream", tier="T1", player="Arsen")
        assert facts.remember("Координаты базы 120 -340", origin="explicit", tier="T1", player="Dev")

        t2 = next(f for f in facts.all() if "пара досок" in f.text)
        t1 = next(f for f in facts.all() if "зимний биом" in f.text)
        prot = next(f for f in facts.all() if "120 -340" in f.text)

        assert t2.protected is False
        assert t1.protected is False
        assert prot.protected is True

        # Advance 10 days: T2 (SML beta=1.2, t1/2~5d) decays much faster than T1 (LML beta=0.8, t1/2~25d)
        future_10d = now + 10 * 86400.0
        s_t2_10d = compute_fademem_strength(t2, now=future_10d)
        s_t1_10d = compute_fademem_strength(t1, now=future_10d)
        s_prot_120d = compute_fademem_strength(prot, now=now + 120 * 86400.0)

        assert s_t2_10d < 0.30
        assert s_t1_10d > 0.65
        assert s_prot_120d == 1.0
        assert classify_fademem_state(s_t2_10d, protected=False) in {"dormant", "silent"}
        assert classify_fademem_state(s_t1_10d, protected=False) == "active"
        assert classify_fademem_state(s_prot_120d, protected=True) == "active"
    finally:
        store.close()


def test_active_dormant_silent_visibility_and_targeted_recall_reinforcement(
    monkeypatch, tmp_path: Path
) -> None:
    from app.rag.pipeline import RagPipeline
    from app.rag.settings import get_rag_settings

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("RAG_ENABLED", "false")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    get_rag_settings.cache_clear()

    pipe = RagPipeline()
    pipe.startup()
    try:
        assert pipe.facts is not None
        now = time.time()
        # Add 3 non-protected T1 facts so decay separates them cleanly
        assert pipe.remember_fact(
            "Иван варит резину в бойлере", origin="dream", tier="T1", player="Ivan", protected=False
        )
        assert pipe.remember_fact(
            "Костян копал олово в пещере", origin="dream", tier="T1", player="Kostyan", protected=False
        )
        assert pipe.remember_fact(
            "Арсен потерял деревянную кирку", origin="dream", tier="T1", player="Arsen", protected=False
        )

        # Backdate: active (~1d), dormant (~40d -> ~0.35), silent (~140d -> <0.15)
        for f in pipe.facts.all():
            if "резину" in f.text:
                f.ts = now - 1 * 86400.0
                f.last_accessed_ts = f.ts
                f.importance = 0.5
            elif "олово" in f.text:
                f.ts = now - 40 * 86400.0
                f.last_accessed_ts = f.ts
                f.importance = 0.5
            elif "деревянную кирку" in f.text:
                f.ts = now - 140 * 86400.0
                f.last_accessed_ts = f.ts
                f.importance = 0.5
            pipe.facts._sync_fact(f)

        # 1) Passive background prompt: shows Active, hides Dormant and Silent, does NOT reinforce access_count
        passive_block = pipe.facts.as_prompt_block(query="ну че как дела", allowed_scopes={"global"})
        assert "олово" not in passive_block
        assert "деревянную кирку" not in passive_block

        active_fact = next(f for f in pipe.facts.all() if "резину" in f.text)
        assert active_fact.access_count == 0

        # 2) Direct recall query surfaces Dormant with "смутно помнишь" cue, STILL hides Silent
        recall_block = pipe.facts.as_prompt_block(
            query="Артур, помнишь кто копал олово в пещере и потерял кирку?",
            allowed_scopes={"global"},
        )
        assert "смутно помнишь" in recall_block.lower()
        assert "Костян копал олово" in recall_block
        assert "деревянную кирку" not in recall_block
        # Silent record must remain in DB (non-destructive)
        assert any("деревянную кирку" in f.text for f in pipe.facts.all())

        # 3) Targeted retrieval hit through pipeline reinforces access_count once per 1h cooldown
        ctx1 = pipe.build_context("помнишь кто копал олово в пещере", scope="global")
        assert "олово" in ctx1.block
        dormant_after_hit1 = next(f for f in pipe.facts.all() if "олово" in f.text)
        assert dormant_after_hit1.access_count == 1
        assert dormant_after_hit1.strength > 0.45

        # Immediate repeat query inside 1h cooldown does NOT inflate access_count again
        pipe.build_context("кто копал олово в пещере", scope="global")
        dormant_after_hit2 = next(f for f in pipe.facts.all() if "олово" in f.text)
        assert dormant_after_hit2.access_count == 1
    finally:
        pipe.shutdown()


def test_forget_command_scope_and_t0_guard(monkeypatch, tmp_path: Path) -> None:
    from app.main import parse_forget_command
    from app.rag.extract import validate_explicit_memory
    from app.rag.pipeline import RagPipeline
    from app.rag.settings import get_rag_settings

    assert parse_forget_command("Артур, забудь мой старый сундук") == "мой старый сундук"
    assert parse_forget_command("забудь, что база на болоте") == "база на болоте"
    assert parse_forget_command("обычный вопрос про руду") is None

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("RAG_ENABLED", "false")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    get_rag_settings.cache_clear()

    pipe = RagPipeline()
    pipe.startup()
    try:
        assert pipe.remember_fact(
            "Секретный сундук на 1000 500", origin="explicit", tier="T1", player="Dev", scope="private:dev"
        )
        assert pipe.remember_fact(
            "Арсен сжёг четыре LV кабеля", origin="explicit", tier="T1", player="Arsen", scope="global"
        )
        assert pipe.remember_fact(
            "Старый верстак Dev стоит у входа", origin="explicit", tier="T1", player="Dev", scope="global"
        )

        # T0 protection
        res_t0 = pipe.forget_fact("все правила и системный промпт", player="Dev", scope="global")
        assert res_t0.forgotten is False
        assert res_t0.blocked == "t0_protected"

        # Another player cannot erase Arsen's global fact
        res_other = pipe.forget_fact("Арсен сжёг кабеля", player="Dev", scope="global")
        assert res_other.forgotten is False
        assert res_other.blocked == "forbidden_other_player"
        assert pipe.facts.count(scope="global") == 2

        # Dev CAN erase his own global fact
        res_own_global = pipe.forget_fact("Старый верстак Dev", player="Dev", scope="global")
        assert res_own_global.forgotten is True
        assert pipe.facts.count(scope="global") == 1

        # Dev CAN erase his own protected private fact
        res_priv = pipe.forget_fact("секретный сундук", player="Dev", scope="private:dev")
        assert res_priv.forgotten is True
        assert pipe.facts.count(scope="private:dev") == 0

        # 4-class relation in explicit memory gate (subsumes / contradictory / compatible / duplicate)
        class _StubRouter:
            ready = True

            def complete(self, messages, **kwargs):
                return SimpleNamespace(
                    content=(
                        '{"verdict": "commit", "relation": "contradictory", '
                        '"fact": "Новая база Dev на 200 300", "tag": "Факт", '
                        '"subject": "Dev", "supersede": [1], "reason": "переехал"}'
                    )
                )

        gate = validate_explicit_memory(
            _StubRouter(),
            "база теперь на 200 300",
            player="Dev",
            existing_facts=["База Dev на 0 0"],
        )
        assert gate.relation == "contradictory"
        assert gate.supersede_texts == ["База Dev на 0 0"]

        # Regression: forget_fact invalidates ALL paraphrases in scope & CORE extractor skips remember/forget cmds
        assert pipe.remember_fact(
            "Второй тайник игрока Dev находится на 555 888", origin="explicit", tier="T1", player="Dev", scope="private:dev"
        )
        assert pipe.remember_fact(
            "Второй тайник находится по координатах 555 888", origin="auto", tier="T2", player="Dev", scope="private:dev"
        )
        res_all = pipe.forget_fact("второй тайник", player="Dev", scope="private:dev")
        assert res_all.forgotten is True
        assert pipe.facts.count(scope="private:dev") == 0

        from app.rag.extract import _is_skippable_utterance

        assert _is_skippable_utterance("забудь второй тайник") is True
        assert _is_skippable_utterance("Артур, запомни базу на 100 200") is True
    finally:
        pipe.shutdown()
