"""TDD tests for SKU-108 game guide: build_game_guide.py, app/guide.py, and /events integration."""

from __future__ import annotations

import importlib.util
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_builder():
    script_path = REPO_ROOT / "scripts" / "build_game_guide.py"
    spec = importlib.util.spec_from_file_location("build_game_guide", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_build_guide_data_parses_real_snbt_chapters_and_novice_basics() -> None:
    builder = _load_builder()
    quests_dir = REPO_ROOT / "quests" / "config" / "ftbquests" / "quests"
    lang_path = REPO_ROOT / "src" / "main" / "resources" / "assets" / "skufaddon" / "lang" / "ru_ru.json"

    data = builder.build_guide_data(quests_dir, lang_path)
    chapters = data["chapters"]
    quests = data["quests"]

    assert len(chapters) >= 6
    assert chapters[0]["filename"] == "steam"
    assert len(quests) >= 25
    assert data["stats"]["dangling_dependencies"] == []

    # Real Steam quest 1.1 parsed cleanly without '&' color codes
    q1 = next(q for q in quests if "Скуфит из земли" in q["title"])
    assert q1["chapter"] == "steam"
    assert "&b" not in " ".join(q1["description"])
    assert any("Y=16" in line for line in q1["description"])
    assert q1["tasks"][0]["item"] == "skufaddon:raw_skufit"

    # Novice Minecraft + GTCEu cheat-sheet topics included
    topics_text = " ".join(t["title"] + " " + t["body"] for t in data["basics"]).lower()
    assert "jei" in topics_text and "ftb quests" in topics_text
    assert "дожд" in topics_text or "напряж" in topics_text


def test_is_guide_query_detects_prefix_and_questions_without_banter_false_positives() -> None:
    from app.guide import is_guide_query

    assert is_guide_query("? че с этой штукой делать") is True
    assert is_guide_query("я смотрю ? че тут лежит") is True
    assert is_guide_query("че тут лежит в сундуке") is True
    assert is_guide_query("куда нажать чтобы открыть квесты?") is True
    assert is_guide_query("как скрафтить честную сталь") is True
    assert is_guide_query("где копать скуфит") is True
    assert is_guide_query("арсен опять заруинил линию ахах") is False
    assert is_guide_query("го доту") is False


def test_game_guide_builds_grounded_context_from_snapshot_and_quests() -> None:
    from app.guide import GameGuide

    guide = GameGuide()
    assert guide.ready is True

    snapshot = {
        "held_item": {"id": "skufaddon:raw_skufit", "name": "Сырой Скуфит", "count": 5},
        "looking_at": {
            "id": "minecraft:chest",
            "name": "Сундук",
            "contents": [{"name": "Гнилая плоть", "count": 12}],
        },
        "inventory": [{"name": "Сырой Скуфит", "count": 5}, {"name": "Уголь", "count": 8}],
        "dimension": "minecraft:overworld",
        "y": 42,
        "recipes": [
            {
                "type": "smelting",
                "machine": "Печь",
                "inputs": ["Сырой Скуфит x1"],
                "outputs": ["Скуфитовый слиток x1"],
            }
        ],
        "ftb_quests": {
            "completed_count": 1,
            "total_count": 51,
            "current_chapter": "Steam - Грязный двор",
            "frontier": [
                {"id": "664BF6490CB41688", "chapter": "Steam - Грязный двор", "title": "1.2 · Нормис-пыль"},
                {"id": "4B5F2702876AE320", "chapter": "Steam - Грязный двор", "title": "1.3 · Слитки Скуфита"},
            ],
        },
    }

    ctx = guide.build_guide_context("? че делать с этим скуфитом и куда идти дальше", snapshot)
    assert "Сырой Скуфит" in ctx
    assert "Сундук" in ctx and "Гнилая плоть" in ctx
    assert "Скуфитовый слиток" in ctx
    assert "1.2 · Нормис-пыль" in ctx
    assert "1.3 · Слитки Скуфита" in ctx
    assert "JEI" in ctx


def test_events_endpoint_wires_guide_snapshot_into_boga_guide_context(monkeypatch) -> None:
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    import app.main as main_mod
    from app.bog_a import BogA
    from app.corpus import CorpusBundle, LorebookResolver
    from app.router import LLMRouter, RouteSpec

    captured: dict = {}

    class SpyRouter(LLMRouter):
        def call_route(self, route: RouteSpec, messages: list[dict[str, str]], **kwargs):
            captured["messages"] = messages
            captured["temperature"] = kwargs.get("temperature")
            return SimpleNamespace(
                content="ё жми\nскуфит плавь в печке\nне тупи ска",
                route_key=route.key,
                provider=route.provider,
                model_used="spy/m1",
                latency_ms=10,
            )

    corpus = CorpusBundle(
        corpus_dir=None,
        soul_text="Ты Артур.",
        soul_source="test",
        author_note="стаккато",
        fewshots=[],
        lorebook=LorebookResolver(entities_data={}),
        reticl=None,
        reticl_k=0,
    )
    spy_boga = BogA(router=SpyRouter([RouteSpec("openrouter", "m1")]), corpus=corpus)
    monkeypatch.setattr(main_mod, "bog_arthur", spy_boga)
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)

    client = TestClient(main_mod.app)
    resp = client.post(
        "/events",
        json={
            "events": [
                {
                    "event_id": "g1",
                    "timestamp": 1.0,
                    "player": "Артур",
                    "type": "chat",
                    "payload": {
                        "message": "? че делать с этим скуфитом",
                        "guide_snapshot": {
                            "held_item": {"id": "skufaddon:raw_skufit", "name": "Сырой Скуфит", "count": 4},
                            "recipes": [
                                {"machine": "Печь", "inputs": ["Сырой Скуфит x1"], "outputs": ["Скуфитовый слиток x1"]}
                            ],
                        },
                    },
                }
            ],
            "online_players": ["Артур"],
        },
    )
    assert resp.status_code == 200
    assert "скуфит" in (resp.json()["comment"] or "").lower()
    assert captured["temperature"] == 0.25
    user_prompt = captured["messages"][-1]["content"]
    assert "[ПОДСКАЗКА ПО ИГРЕ]" in user_prompt
    assert "Скуфитовый слиток x1" in user_prompt
    assert "guide_snapshot" not in user_prompt




def _rich_snapshot() -> dict:
    return {
        "vitals": {
            "hp": 8.0,
            "max_hp": 20.0,
            "food": 6,
            "armor": 10,
            "on_fire": True,
            "effects": [{"name": "Отравление", "sec": 12}],
        },
        "looking_at": {
            "id": "gtceu:lv_macerator",
            "name": "Макератор (LV)",
            "gt_machine": {
                "name": "Макератор (LV)",
                "tier": "LV",
                "status": "WAITING",
                "waiting_reason": "Не хватает энергии",
                "energy_stored": 0,
                "energy_capacity": 512,
                "fluids": [{"name": "Вода", "amount_mb": 1000}],
                "facade_tilt": 35,
            },
        },
        "open_container": {
            "menu_type": "minecraft:generic_9x3",
            "carried": {"name": "Алмаз", "count": 2},
            "slots": [{"slot": 0, "name": "Уголь", "count": 12}],
        },
        "client_gui": {
            "camera": "third_person_back",
            "screen_open": True,
            "screen_title": "Сундук",
            "known_gui": True,
            "hovered_slot": {"name": "Уголь", "count": 12, "tooltip": ["Топливо"]},
            "jei": {
                "hovered_ingredient": {"name": "Скуфитовый слиток"},
                "recipe_screen_open": True,
                "search_text": "скуфит",
            },
        },
    }


def test_game_guide_formats_vitals_gt_machine_open_container_and_client_gui() -> None:
    from app.guide import GameGuide

    ctx = GameGuide().build_guide_context("почему станок не работает", _rich_snapshot())
    assert "HP 8" in ctx and "еда 6" in ctx and "горит" in ctx and "Отравление" in ctx
    assert "LV" in ctx and "WAITING" in ctx and "Не хватает энергии" in ctx
    assert "Вода" in ctx and "35" in ctx
    assert "Алмаз" in ctx and "Уголь" in ctx
    assert "третьего лица" in ctx
    assert "Сундук" in ctx and "Топливо" in ctx
    assert "Скуфитовый слиток" in ctx and "скуфит" in ctx


def test_game_guide_progression_includes_chapters_beyond_steam() -> None:
    from app.guide import GameGuide, is_guide_query

    assert is_guide_query("какая прогрессия в LV и что дальше после steam?") is True

    guide = GameGuide()
    steam_snap = {
        "ftb_quests": {
            "current_chapter": "Steam - Грязный двор",
            "completed_count": 0,
            "total_count": 51,
            "frontier": [{"id": "49C5E0626E9485DA", "title": "1.1 · Скуфит из земли", "chapter": "Steam - Грязный двор"}],
        }
    }
    ctx_prog = guide.build_guide_context(
        "подскажи с каких квестов начинать и какая по ним прогрессия",
        steam_snap,
    )
    assert "Steam - Грязный двор" in ctx_prog
    assert "LV - ЧПУ-станкчанин" in ctx_prog
    assert "MV - Разрабская неоднозначность" in ctx_prog
    assert "HV - Челябинский Провал" in ctx_prog
    assert "EV - Сауна Егора" in ctx_prog
    assert "IV - Абсолютный Похуизм" in ctx_prog
    assert "2.1 · Тлеющий Пукан" in ctx_prog
    assert "3.1 · Первый Похуит" in ctx_prog

    # Follow-up without explicit keywords like 'прогрессия' still surfaces next chapters
    ctx_followup = guide.build_guide_context("посерчи какие еще квесты после этго", steam_snap)
    assert "LV - ЧПУ-станкчанин" in ctx_followup
    assert "2.1 · Тлеющий Пукан" in ctx_followup

    # Specific tier lookup works even without FTB snapshot
    ctx_mv = guide.build_guide_context("какие квесты в MV и HV?")
    assert "3.1 · Первый Похуит" in ctx_mv
    assert "4.1 · Запиздош-мейнфрейм" in ctx_mv

    # Routine non-quest queries stay clean without injecting full chapter tree
    ctx_scene = guide.build_guide_context("какие животные рядом", {"nearby_entities": []})
    assert "Прогрессия глав" not in ctx_scene



def test_format_scene_telemetry_includes_camera_and_machine_status() -> None:
    from app.guide import format_scene_telemetry

    _biome, _look, _pos, scene = format_scene_telemetry(_rich_snapshot())
    assert "третьего лица" in scene
    assert "WAITING" in scene
