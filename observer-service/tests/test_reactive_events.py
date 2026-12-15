"""TDD tests for SKU-66 reactive game events (player_report, tilt_discharge, quest_milestone)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from app.bog_a import BogA
from app.corpus import CorpusBundle, LorebookResolver
from app.rag.pipeline import RagPipeline
from app.router import LLMRouter, RouteResult, RouteSpec


class SpyRouter(LLMRouter):
    def __init__(self, reply: str = "ахах\nопять кабель сгорел") -> None:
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
            latency_ms=10,
        )


def _make_bog(reply: str = "ахах\nопять кабель сгорел") -> tuple[BogA, SpyRouter]:
    lorebook = LorebookResolver(
        entities_data={
            "Арсен": {
                "aliases": ["ArsenMC", "арсен"],
                "facts": [{"text": "потит в валорант"}],
            },
            "Костян": {
                "aliases": ["Dev", "костян"],
                "facts": [{"text": "строит завод"}],
            },
        },
        nicknames_data={"Dev": "Костян", "ArsenMC": "Арсен"},
    )
    corpus = CorpusBundle(
        corpus_dir=None,
        soul_text="ты артур.",
        soul_source="test",
        author_note="отвечай кратко",
        fewshots=[],
        lorebook=lorebook,
        reticl=None,
        reticl_k=0,
    )
    router = SpyRouter(reply=reply)
    bog = BogA(router=router, corpus=corpus, n_fewshots=0)
    return bog, router


def test_player_report_formats_natural_russian_and_triggers_target_lorebook() -> None:
    bog, router = _make_bog()
    res = bog.observe_detailed(
        events=[
            {
                "type": "player_report",
                "player": "Dev",
                "payload": {
                    "reporter": "Dev",
                    "target": "ArsenMC",
                    "reasons": ["Потел за ММР", "Испортил вайб в сауне"],
                    "reporter_sent_total": 3,
                    "target_received_total": 5,
                },
            }
        ],
        online_players=["Dev", "ArsenMC"],
    )

    assert "рапорт F8" in res.events_text
    assert "Костян" in res.events_text
    assert "Арсен" in res.events_text
    assert "Потел за ММР, Испортил вайб в сауне" in res.events_text
    assert "5" in res.events_text
    assert "player_report" not in res.events_text
    assert "Арсен" in res.lorebook_entities
    assert len(router.calls) == 1


def test_tilt_discharge_formats_natural_russian_with_counts_and_nearest_player() -> None:
    bog, _ = _make_bog()
    res = bog.observe_detailed(
        events=[
            {
                "type": "tilt_discharge",
                "player": "кто-то",
                "payload": {
                    "machine": "Скуф-генератор",
                    "tier": "LV",
                    "cables_melted": 2,
                    "gear_exploded": 1,
                    "nearest_player": "ArsenMC",
                },
            }
        ],
        online_players=["ArsenMC"],
    )

    assert "скрытый тильт" in res.events_text.lower()
    assert "Скуф-генератор (LV)" in res.events_text
    assert "2" in res.events_text
    assert "1" in res.events_text
    assert "Арсен" in res.events_text
    assert "tilt_discharge" not in res.events_text
    assert "Арсен" in res.lorebook_entities


def test_quest_milestone_formats_chapter_and_key_quest() -> None:
    bog, _ = _make_bog()
    res_ch = bog.observe_detailed(
        events=[
            {
                "type": "quest_milestone",
                "player": "Dev",
                "payload": {
                    "kind": "chapter",
                    "chapter_title": "Глава 1: Пар",
                    "quest_count": 7,
                },
            }
        ],
        online_players=["Dev"],
    )
    assert "закрыл всю главу" in res_ch.events_text
    assert "Глава 1: Пар" in res_ch.events_text
    assert "quest_milestone" not in res_ch.events_text

    res_q = bog.observe_detailed(
        events=[
            {
                "type": "quest_milestone",
                "player": "ArsenMC",
                "payload": {
                    "kind": "quest",
                    "chapter_title": "Глава 2: LV",
                    "quest_title": "Первый диод",
                },
            }
        ],
        online_players=["ArsenMC"],
    )
    assert "ключевой квест" in res_q.events_text
    assert "Первый диод" in res_q.events_text
    assert "Глава 2: LV" in res_q.events_text
    assert "quest_milestone" not in res_q.events_text


def test_batched_events_format_cleanly_together() -> None:
    bog, _ = _make_bog()
    res = bog.observe_detailed(
        events=[
            {
                "type": "tilt_discharge",
                "player": "Dev",
                "payload": {
                    "machine": "Паровой измельчитель",
                    "tier": "LV",
                    "cables_melted": 3,
                    "gear_exploded": 0,
                    "nearest_player": "Dev",
                },
            },
            {
                "type": "player_report",
                "player": "ArsenMC",
                "payload": {
                    "reporter": "ArsenMC",
                    "target": "Dev",
                    "reasons": ["Сказал «ваще похуй» и сжёг кабель"],
                    "reporter_sent_total": 1,
                    "target_received_total": 2,
                },
            },
        ],
        online_players=["Dev", "ArsenMC"],
    )
    lines = res.events_text.splitlines()
    assert len(lines) == 3  # online line + 2 events
    assert "Паровой измельчитель (LV)" in lines[1]
    assert "рапорт F8" in lines[2]


def test_pipeline_remember_events_stores_readable_russian_lines(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("RAG_ENABLED", "false")
    from app.rag.settings import get_rag_settings

    get_rag_settings.cache_clear()
    pipe = RagPipeline()
    pipe.startup()

    pipe.remember_events(
        [
            SimpleNamespace(
                type="player_report",
                player="Dev",
                payload={
                    "reporter": "Dev",
                    "target": "Arsen",
                    "reasons": ["Потел за ММР"],
                    "reporter_sent_total": 2,
                    "target_received_total": 4,
                },
            ),
            SimpleNamespace(
                type="tilt_discharge",
                player="Dev",
                payload={
                    "machine": "Скуф-турбина",
                    "tier": "MV",
                    "cables_melted": 1,
                    "gear_exploded": 1,
                    "nearest_player": "Dev",
                },
            ),
            SimpleNamespace(
                type="quest_milestone",
                player="Dev",
                payload={"kind": "chapter", "chapter_title": "Глава 1: Пар", "quest_count": 6},
            ),
        ]
    )

    assert pipe.session is not None
    recent = pipe.session.recent(10)
    texts = [entry.text for entry in recent]
    assert any("рапорт F8" in t and "Arsen" in t for t in texts)
    assert any("Скуф-турбина (MV)" in t for t in texts)
    assert any("Глава 1: Пар" in t for t in texts)
    assert not any("→ player_report" in t or "→ tilt_discharge" in t or "→ quest_milestone" in t for t in texts)
