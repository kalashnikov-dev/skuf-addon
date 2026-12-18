"""TDD Increment 2: Peak-gated episodic memory (`episodes` + FTS5 + provenance + FadeMem)."""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace


def test_episodes_schema_peak_gate_and_provenance(monkeypatch, tmp_path: Path) -> None:
    from app.rag.pipeline import RagPipeline
    from app.rag.settings import get_rag_settings

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("RAG_ENABLED", "false")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    get_rag_settings.cache_clear()

    pipe = RagPipeline()
    pipe.startup()
    try:
        assert pipe.store is not None
        cols = {r[1] for r in pipe.store._conn.execute("PRAGMA table_info(episodes)").fetchall()}
        assert {
            "id",
            "summary",
            "participants",
            "emotion_tag",
            "importance",
            "scope",
            "source_turn_ids",
            "ts",
            "last_accessed_ts",
            "access_count",
            "strength",
            "invalid_at",
        } <= cols

        # 1) Routine events -> 0 episodes recorded (0 LLM calls)
        pipe.remember_events(
            [
                SimpleNamespace(type="join", player="Dev", payload={}),
                SimpleNamespace(type="chat", player="Dev", payload={"message": "здарова мужики"}),
            ],
            scope="global",
        )
        assert len(pipe.store.load_episodes()) == 0

        # 2) Peak tilt_discharge event -> records 1-2 sentence episode with real history.id provenance
        pipe.remember_events(
            [
                SimpleNamespace(
                    type="tilt_discharge",
                    player="Arsen",
                    payload={"nearest_player": "Arsen", "machine": "ЧПУ-станок", "cables_melted": 4, "gear_exploded": 1},
                )
            ],
            scope="global",
        )
        eps = pipe.store.load_episodes()
        assert len(eps) == 1
        ep = eps[0]
        assert ep["emotion_tag"] == "tilt"
        assert "Arsen" in json.loads(ep["participants"])
        assert "чпу" in ep["summary"].lower()
        turn_ids = json.loads(ep["source_turn_ids"])
        assert len(turn_ids) >= 1
        raw_rows = pipe.store.history_rows_by_ids(turn_ids)
        assert len(raw_rows) == len(turn_ids)
        assert any("тильт" in r["text"].lower() or "кабел" in r["text"].lower() for r in raw_rows)

        # 3) Promise trigger in private DM -> stays isolated to private:dev scope
        pipe.remember_events(
            [
                SimpleNamespace(
                    type="chat",
                    player="Dev",
                    payload={"message": "обещаю до завтра достроить доменку на базе", "private": True},
                )
            ],
            scope="private:dev",
        )
        priv_eps = pipe.store.load_episodes(scope="private:dev")
        assert len(priv_eps) == 1
        assert priv_eps[0]["emotion_tag"] == "promise"

        # 4) Completed call with turns > 0 -> records call episode
        call_ep_id = pipe.record_call_episode(
            player="Dev",
            turns=4,
            reason="hangup",
            scope="global",
            source_turn_ids=turn_ids,
        )
        assert call_ep_id > 0

        # Scope isolation + retrieval + incident protection in forget_fact
        global_ctx = pipe.build_context("че там с доменкой на базе и ЧПУ", scope="global")
        assert "ЧПУ" in global_ctx.block
        assert "доменку" not in global_ctx.block

        dm_ctx = pipe.build_context("че я обещал про доменку", scope="private:dev")
        assert "доменку" in dm_ctx.block

        forget_mishap = pipe.forget_fact("ЧПУ-станок спалил кабели", player="Arsen", scope="global")
        assert forget_mishap.forgotten is False
        assert forget_mishap.blocked == "incident_protected"
    finally:
        pipe.shutdown()


def test_episode_fademem_dormant_recall_and_silent_hide(monkeypatch, tmp_path: Path) -> None:
    from app.rag.pipeline import RagPipeline
    from app.rag.settings import get_rag_settings

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("RAG_ENABLED", "false")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    get_rag_settings.cache_clear()

    pipe = RagPipeline()
    pipe.startup()
    try:
        assert pipe.store is not None
        now = time.time()
        dorm_id = pipe.store.add_episode(
            summary="Иван утопил экскаватор в озере лавы на болоте.",
            participants=["Ivan"],
            emotion_tag="death",
            importance=0.5,
            scope="global",
            source_turn_ids=[],
            ts=now - 40 * 86400.0,
        )
        sil_id = pipe.store.add_episode(
            summary="Костян потерял факел в шахте.",
            participants=["Kostyan"],
            emotion_tag="drama",
            importance=0.5,
            scope="global",
            source_turn_ids=[],
            ts=now - 150 * 86400.0,
        )
        assert dorm_id > 0 and sil_id > 0

        non_recall = pipe.build_context("экскаватор в лаве на болоте", scope="global")
        assert "экскаватор" not in non_recall.block

        direct_recall = pipe.build_context("помнишь экскаватор в лаве и факел в шахте?", scope="global")
        assert "смутно помнишь" in direct_recall.block.lower()
        assert "экскаватор" in direct_recall.block
        assert "факел" not in direct_recall.block
    finally:
        pipe.shutdown()
