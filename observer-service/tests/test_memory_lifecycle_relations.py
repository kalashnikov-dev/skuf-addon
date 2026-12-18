"""TDD Increment 3: Immutable T0, slow player_relations, StoryArc (<=5 lines) and prompt wiring."""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace


def test_player_relations_slow_axes_baseline_decay_and_labels_cap(monkeypatch, tmp_path: Path) -> None:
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
        cols_rel = {r[1] for r in pipe.store._conn.execute("PRAGMA table_info(player_relations)").fetchall()}
        assert {"player_key", "display_name", "respect", "annoyance", "trust", "labels", "updated_at"} <= cols_rel
        cols_arc = {r[1] for r in pipe.store._conn.execute("PRAGMA table_info(story_arc)").fetchall()}
        assert {"arc_key", "summary", "updated_at"} <= cols_arc

        # Events nudge axes slowly without touching system prompt T0
        pipe.update_relations_from_events(
            [
                SimpleNamespace(
                    type="tilt_discharge",
                    player="Arsen",
                    payload={"nearest_player": "Arsen", "machine": "Дробилка", "cables_melted": 2, "gear_exploded": 1},
                ),
                SimpleNamespace(
                    type="player_report",
                    player="Arsen",
                    payload={"target": "Бог А", "self_report": True, "custom_reason": "зажрался"},
                ),
                SimpleNamespace(
                    type="quest_milestone",
                    player="Ivan",
                    payload={"quest_title": "Первая доменка"},
                ),
                # Synthetic target "Бог А" must never get a player relation row
                SimpleNamespace(
                    type="player_report",
                    player="Бог А",
                    payload={"target": "Бог А", "self_report": True},
                ),
            ]
        )

        arsen = pipe.store.get_player_relation("arsen")
        ivan = pipe.store.get_player_relation("ivan")
        assert arsen is not None and ivan is not None
        assert pipe.store.get_player_relation("бог а") is None

        assert arsen["annoyance"] > 0.25
        assert arsen["respect"] < 0.5
        assert arsen["trust"] < 0.5
        assert ivan["respect"] > 0.5

        # Max 3 active labels enforced on write
        pipe.store.set_player_labels("Arsen", ["рукожоп", "пироман", "стукач", "лишний_ярлык"])
        arsen_labeled = pipe.store.get_player_relation("arsen")
        assert len(arsen_labeled["labels"]) == 3
        assert "лишний_ярлык" not in arsen_labeled["labels"]

        # Baseline decay pulls axes smoothly back toward baseline (respect=0.5, annoyance=0.2, trust=0.5)
        now = time.time()
        pipe.store._conn.execute("UPDATE player_relations SET updated_at = ? WHERE player_key = 'arsen'", (now - 14 * 86400.0,))
        pipe.store.apply_relation_baseline_decay(now=now)
        decayed = pipe.store.get_player_relation("arsen")
        assert decayed["annoyance"] < arsen["annoyance"]
        assert decayed["annoyance"] > 0.2
    finally:
        pipe.shutdown()


def test_story_arc_five_line_cap_and_prompt_block_without_touching_t0(monkeypatch, tmp_path: Path) -> None:
    from app.bog_a import load_corpus
    from app.rag.pipeline import RagPipeline
    from app.rag.settings import get_rag_settings

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("RAG_ENABLED", "false")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    get_rag_settings.cache_clear()

    corpus_before = load_corpus().soul_text

    pipe = RagPipeline()
    pipe.startup()
    try:
        assert pipe.store is not None
        saved = pipe.store.set_story_arc(
            "Строка 1: Копают паровой век.\n"
            "Строка 2: Иван тянет на себе доменку.\n"
            "Строка 3: Арсен спалил два буфера подряд.\n"
            "Строка 4: Спор за скуфит не утихает.\n"
            "Строка 5: Готовятся к переходу в LV.\n"
            "Строка 6: Лишняя шестая строка должна отрезаться."
        )
        lines = [ln for ln in saved.splitlines() if ln.strip()]
        assert len(lines) == 5
        assert "Лишняя шестая" not in saved

        pipe.store.upsert_player_relation(
            player_key="arsen",
            display_name="Arsen",
            respect=0.35,
            annoyance=0.72,
            trust=0.40,
            labels=["подрывник кабелей", "нытик F8"],
        )

        rel_hint = pipe.format_relations_and_arc_hint(["Arsen"])
        assert "Arsen" in rel_hint
        assert "подрывник кабелей" in rel_hint
        assert "Готовятся к переходу в LV" in rel_hint

        # T0 soul must remain byte-for-byte untouched
        assert load_corpus().soul_text == corpus_before
    finally:
        pipe.shutdown()
