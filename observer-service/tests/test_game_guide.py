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
    assert q1["title"] == "Скуфит из земли"
    assert all(" · " not in q["title"] for q in quests)
    assert all(1 <= len(q["description"]) <= 3 for q in quests)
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
    assert is_guide_query("артур как получить дым от пыхчения?") is True
    assert is_guide_query("как его скрафтить артур") is True
    assert is_guide_query("как это добыть") is True
    assert is_guide_query("как это сварить?") is True
    assert is_guide_query("как выплавить честную сталь") is True
    assert is_guide_query("арсен опять заруинил линию ахах") is False
    assert is_guide_query("го доту") is False
    assert is_guide_query("го в доту после майнкрафта через полчаса?") is False
    assert is_guide_query("да похуй вроде не ебанет, Артур че думаешь?") is False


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
                {"id": "664BF6490CB41688", "chapter": "Steam - Грязный двор", "title": "Прах Нормиса"},
                {"id": "4B5F2702876AE320", "chapter": "Steam - Грязный двор", "title": "Слитки Скуфита"},
            ],
        },
    }

    ctx = guide.build_guide_context("? че делать с этим скуфитом и куда идти дальше", snapshot)
    assert "Сырой Скуфит" in ctx
    assert "Сундук" in ctx and "Гнилая плоть" in ctx
    assert "Скуфитовый слиток" in ctx
    assert "вход: Сырой Скуфит x1 → получается: Скуфитовый слиток x1" in ctx
    assert "Прах Нормиса" in ctx
    assert "Слитки Скуфита" in ctx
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
            "frontier": [{"id": "49C5E0626E9485DA", "title": "Скуфит из земли", "chapter": "Steam - Грязный двор"}],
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
    assert "Тлеющий Пукан" in ctx_prog
    assert "Первый Похуит" in ctx_prog

    # Follow-up without explicit keywords like 'прогрессия' still surfaces next chapters
    ctx_followup = guide.build_guide_context("посерчи какие еще квесты после этго", steam_snap)
    assert "LV - ЧПУ-станкчанин" in ctx_followup
    assert "Тлеющий Пукан" in ctx_followup

    # Specific tier lookup works even without FTB snapshot
    ctx_mv = guide.build_guide_context("какие квесты в MV и HV?")
    assert "Первый Похуит" in ctx_mv
    assert "Запиздош-мейнфрейм" in ctx_mv

    # Routine non-quest queries stay clean without injecting full chapter tree
    ctx_scene = guide.build_guide_context("какие животные рядом", {"nearby_entities": []})
    assert "Прогрессия глав" not in ctx_scene



def test_format_scene_telemetry_includes_camera_and_machine_status() -> None:
    from app.guide import format_scene_telemetry

    _biome, _look, _pos, scene = format_scene_telemetry(_rich_snapshot())
    assert "третьего лица" in scene
    assert "WAITING" in scene


def test_game_guide_chapter_steam_cyrillic_returns_all_chapter_quests() -> None:
    from app.guide import GameGuide, is_guide_query

    assert is_guide_query("че там в стиме") is True
    assert is_guide_query("назови квесты в главе стим") is True
    assert is_guide_query("что в грязном дворе по заданиям") is True

    guide = GameGuide()
    steam_snap = {
        "ftb_quests": {
            "current_chapter": "Steam - Грязный двор",
            "completed_count": 0,
            "total_count": 51,
            "frontier": [
                {"id": "49C5E0626E9485DA", "title": "Скуфит из земли", "chapter": "Steam - Грязный двор"}
            ],
        }
    }

    for q in ("че по квестам в главе стим", "назови квесты в главе стим"):
        ctx = guide.build_guide_context(q, steam_snap)
        assert "Скуфит из земли" in ctx, q
        assert "Прах Нормиса" in ctx, q
        assert "Слитки Скуфита" in ctx, q
        assert "Честная Сталь" in ctx, q
        # Specific chapter listing must NOT push the "press ~ (yo)" dodge or unrelated MV/LV/ZPM quests
        assert "Как открыть книгу квестов" not in ctx, q
        assert "Жижняк" not in ctx and "Стабилизатор Смысла" not in ctx, q

    # Even larger chapters (LV=12) list all their quests when explicitly asked about that chapter
    ctx_lv = guide.build_guide_context("назови квесты в главе лв")
    assert "Тлеющий Пукан" in ctx_lv
    assert "Жижняк" in ctx_lv

    ctx_uhv = guide.build_guide_context("назови все квесты в главе UHV")
    assert ctx_uhv.index("Тлеющий Пукан") < ctx_uhv.index("Фомка")
    assert "Ведро Деревенской Тишины x1" in ctx_uhv
    assert "Жидкость останется у тебя" in ctx_uhv
    assert "Сингулярность «Деревенский Покой»" in ctx_uhv

    # Explicit question about opening the book STILL keeps the book basics entry
    ctx_open = guide.build_guide_context("как открыть книгу квестов?")
    assert "Как открыть книгу квестов" in ctx_open


def test_game_guide_scene_only_and_anti_spoiler_prevents_random_mv_leaks() -> None:
    from app.guide import GameGuide

    guide = GameGuide()
    steam_scene_snap = {
        "dimension": "minecraft:overworld",
        "pos": [10, 64, -20],
        "biome": "minecraft:plains",
        "ftb_quests": {
            "current_chapter": "Steam - Грязный двор",
            "completed_count": 0,
            "total_count": 51,
            "frontier": [
                {"id": "49C5E0626E9485DA", "title": "Скуфит из земли", "chapter": "Steam - Грязный двор"}
            ],
        },
    }

    # 1. Non-guide banter (include_guide_lookup=False) keeps scene telemetry only — zero quests or MV noise
    ctx_banter = guide.build_guide_context(
        "че ты за матерей спрашиваешь артур",
        steam_scene_snap,
        include_guide_lookup=False,
    )
    assert "Позиция:" in ctx_banter
    assert "Подходящие квесты" not in ctx_banter
    assert "Прогрессия глав" not in ctx_banter
    assert "Правильная Материя" not in ctx_banter
    assert "ПРАВИЛО ГИДА" not in ctx_banter

    # 2. Even if phrased with '?', anti-spoiler blocks MV quests while player is in Steam without asking about MV
    ctx_q = guide.build_guide_context("че ты за матерей спрашиваешь?", steam_scene_snap, include_guide_lookup=True)
    assert "Правильная Материя" not in ctx_q
    assert "Стабилизатор Вайба MV" not in ctx_q
    assert "[MV - " not in ctx_q

    # 3. Flavor quote mention of 'Артур' does not match unrelated quests on 'привет артур?'
    ctx_hi = guide.build_guide_context("привет артур?", {"dimension": "minecraft:overworld", "pos": [0, 64, 0]})
    assert "Подходящие квесты" not in ctx_hi

    # 4. Explicit MV tier lookup STILL returns MV quests even when current chapter is Steam
    ctx_mv = guide.build_guide_context("какие квесты в MV?", steam_scene_snap, include_guide_lookup=True)
    assert "Правильная Материя" in ctx_mv


def test_events_endpoint_banter_with_scene_telemetry_does_not_leak_mv_or_guide_note(monkeypatch) -> None:
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    import app.main as main_mod
    from app.bog_a import BogA
    from app.corpus import CorpusBundle, LorebookResolver
    from app.router import LLMRouter, RouteSpec

    captured: dict = {}

    class SpyRouter(LLMRouter):
        def call_route(self, route: RouteSpec, messages: list[dict[str, str]], **kwargs):
            captured.setdefault("calls", []).append(messages)
            captured["temperature"] = kwargs.get("temperature")
            return SimpleNamespace(
                content="хз",
                route_key=route.key,
                provider=route.provider,
                model_used="spy/m1",
                latency_ms=10,
            )

    corpus = CorpusBundle(
        corpus_dir=None,
        soul_text="Ты Артур.",
        soul_source="test",
        author_note="не помогай как ИИ, реагируй как Артур: коротко, криво, похуй",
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
                    "event_id": "banter-1",
                    "timestamp": 1.0,
                    "player": "Dev",
                    "type": "chat",
                    "payload": {
                        "message": "че ты за матерей спрашиваешь",
                        "guide_snapshot": {
                            "dimension": "minecraft:overworld",
                            "pos": [0, 64, 0],
                            "biome": "minecraft:plains",
                            "ftb_quests": {
                                "current_chapter": "Steam - Грязный двор",
                                "completed_count": 0,
                                "total_count": 51,
                                "frontier": [
                                    {
                                        "id": "49C5E0626E9485DA",
                                        "title": "Скуфит из земли",
                                        "chapter": "Steam - Грязный двор",
                                    }
                                ],
                            },
                        },
                    },
                }
            ],
            "online_players": ["Dev"],
        },
    )
    assert resp.status_code == 200
    user_prompt = captured["calls"][0][-1]["content"]
    assert "Правильная Материя" not in user_prompt
    assert "Стабилизатор Вайба" not in user_prompt
    assert "[ПОДСКАЗКА ПО ИГРЕ]" not in user_prompt
    assert "[СЦЕНА В ИГРЕ]" in user_prompt
    assert "Позиция:" in user_prompt
    assert "не помогай как ИИ" in user_prompt
    assert "выдай конкретные факты, шаги и названия квестов" not in user_prompt


def test_game_guide_uses_jei_hovered_ingredient_and_formats_fluid() -> None:
    from app.guide import GameGuide

    guide = GameGuide()

    ctx_jei = guide.build_guide_context(
        "как это скрафтить?",
        {
            "client_gui": {
                "jei": {
                    "hovered_ingredient": {
                        "id": "skufaddon:raw_skufit",
                        "name": "Сырой Скуфит",
                    }
                }
            }
        },
    )
    assert "Скуфит из земли" in ctx_jei

    ctx_slot = guide.build_guide_context(
        "как это скрафтить?",
        {
            "client_gui": {
                "hovered_slot": {
                    "id": "skufaddon:raw_skufit",
                    "name": "Сырой Скуфит",
                }
            }
        },
    )
    assert "Скуфит из земли" in ctx_slot

    ctx_fluid = guide.build_guide_context(
        "как это сварить?",
        {
            "client_gui": {
                "jei": {
                    "hovered_ingredient": {
                        "id": "skufaddon:jizhnyak",
                        "name": "Жижняк",
                        "kind": "fluid",
                    }
                }
            }
        },
    )
    assert "жидкость Жижняк" in ctx_fluid


def test_events_endpoint_guide_query_with_pronoun_and_obtain_uses_low_temp_and_recipes(monkeypatch) -> None:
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
                content="в центрифуге на c5 из праха нормиса",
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
                    "event_id": "g-obt-1",
                    "timestamp": 1.0,
                    "player": "Dev",
                    "type": "chat",
                    "payload": {
                        "message": "артур как получить дым от пыхчения?",
                        "guide_snapshot": {
                            "recipes": [
                                {
                                    "type": "gtceu",
                                    "machine": "centrifuge",
                                    "tier": "LV",
                                    "eut": 16,
                                    "inputs": ["Прах Нормиса x1", "Интегральная схема (c5)"],
                                    "outputs": ["Дым от Пыхчения 250mB"],
                                }
                            ],
                        },
                    },
                }
            ],
            "online_players": ["Dev"],
        },
    )
    assert resp.status_code == 200
    assert captured["temperature"] == 0.25
    user_prompt = captured["messages"][-1]["content"]
    assert "[ПОДСКАЗКА ПО ИГРЕ]" in user_prompt
    assert "(c5)" in user_prompt


def test_game_guide_uses_emi_hovered_ingredient_and_formats_fluid() -> None:
    from app.guide import GameGuide

    guide = GameGuide()

    ctx_emi = guide.build_guide_context(
        "как это скрафтить?",
        {
            "client_gui": {
                "emi": {
                    "hovered_ingredient": {
                        "id": "skufaddon:raw_skufit",
                        "name": "Сырой Скуфит",
                    },
                    "recipe_screen_open": True,
                }
            }
        },
    )
    assert "Скуфит из земли" in ctx_emi
    assert "EMI:" in ctx_emi
    assert "открыт экран рецепта" in ctx_emi

    ctx_fluid = guide.build_guide_context(
        "как это сварить?",
        {
            "client_gui": {
                "emi": {
                    "hovered_ingredient": {
                        "id": "skufaddon:jizhnyak",
                        "name": "Жижняк",
                        "kind": "fluid",
                    }
                }
            }
        },
    )
    assert "жидкость Жижняк" in ctx_fluid


def test_events_endpoint_vision_hover_ask_caption_triggers_guide_mode_and_recipes(monkeypatch) -> None:
    import base64
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    import app.main as main_mod
    from app.bog_a import BogA
    from app.corpus import CorpusBundle, LorebookResolver
    from app.router import LLMRouter, RouteSpec

    captured: dict = {}

    class SpyRouter(LLMRouter):
        def call_route(self, route: RouteSpec, messages: list[dict[str, str]], **kwargs):
            captured.setdefault("calls", []).append(
                {"messages": messages, "temperature": kwargs.get("temperature")}
            )
            return SimpleNamespace(
                content="это правильная вещь",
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

    fake_jpeg = base64.b64encode(b"\xff\xd8\xff\xe0" + b"\x00" * 16).decode("ascii")
    client = TestClient(main_mod.app)
    resp = client.post(
        "/events",
        json={
            "events": [
                {
                    "event_id": "v-hov-1",
                    "timestamp": 1.0,
                    "player": "Dev",
                    "type": "vision",
                    "payload": {
                        "caption": "? что это под курсором и как это скрафтить?",
                        "image_mime": "image/jpeg",
                        "image_b64": fake_jpeg,
                        "guide_snapshot": {
                            "client_gui": {
                                "emi": {
                                    "hovered_ingredient": {
                                        "id": "skufaddon:pravilnaya_vesh",
                                        "name": "Правильная Вещь",
                                    }
                                }
                            },
                            "recipes": [
                                {
                                    "type": "gtceu",
                                    "machine": "assembler",
                                    "tier": "MV",
                                    "eut": 120,
                                    "inputs": ["Correct Matter Gem x2"],
                                    "outputs": ["Correct Thing x1"],
                                }
                            ],
                        },
                    },
                }
            ],
            "online_players": ["Dev"],
        },
    )
    assert resp.status_code == 200
    guide_call = captured["calls"][0]
    assert guide_call["temperature"] == 0.25
    user_content = guide_call["messages"][-1]["content"]
    user_text = (
        "\n".join(p.get("text", "") for p in user_content if isinstance(p, dict))
        if isinstance(user_content, list)
        else str(user_content)
    )
    assert "[ПОДСКАЗКА ПО ИГРЕ]" in user_text
    assert "Correct Thing x1" in user_text
    assert "EMI: под курсором Правильная Вещь" in user_text


def test_game_guide_tier_progression_covers_through_uhv() -> None:
    import json

    guide_path = REPO_ROOT / "observer-service" / "knowledge" / "game_guide.json"
    data = json.loads(guide_path.read_text(encoding="utf-8"))
    voltage_topic = next(t for t in data["basics"] if t["id"] == "gtceu_voltage_explosions")
    body = voltage_topic["body"]
    for tier in ("Steam", "LV", "MV", "HV", "EV", "IV", "LuV", "ZPM", "UV", "UHV"):
        assert tier in body, f"Missing tier {tier} in gtceu_voltage_explosions: {body}"

