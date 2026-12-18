from __future__ import annotations


def test_recent_event_ledger_tracks_15m_window_and_formats_factcheck() -> None:
    from app.dossier import RecentEventLedger

    ledger = RecentEventLedger(window_sec=900.0)
    t0 = 10_000.0

    empty_hint = ledger.format_factcheck_hint(["Dev"], now=t0)
    assert "[ФАКТЧЕК" in empty_hint
    assert "онлайн=Dev" in empty_hint
    assert "кабели=0" in empty_hint
    assert "смерти=0" in empty_hint
    assert "F8=0" in empty_hint

    ledger.record_events(
        [
            {
                "player": "Dev",
                "type": "chat",
                "dimension": "minecraft:overworld",
                "pos": [10, 87, 20],
                "payload": {"message": "привет"},
            },
            {
                "player": "кто-то",
                "type": "tilt_discharge",
                "payload": {
                    "cables_melted": 2,
                    "gear_exploded": 0,
                    "machine": "CNC Machine (LV)",
                    "nearest_player": "Арсен",
                },
            },
            {
                "player": "Арсен",
                "type": "death",
                "payload": {"cause": "lava"},
            },
            {
                "player": "Костян",
                "type": "player_report",
                "payload": {"reporter": "Костян", "target": "Арсен"},
            },
        ],
        now=t0,
    )

    hint = ledger.format_factcheck_hint(["Dev", "Арсен"], now=t0 + 60.0)
    assert "Dev(overworld,y=87)" in hint
    assert "кабели=2" in hint
    assert "смерти=1" in hint
    assert "F8=1" in hint
    assert "Арсен" in hint

    # Events older than 900s must be pruned out
    pruned_hint = ledger.format_factcheck_hint(["Dev"], now=t0 + 950.0)
    assert "кабели=0" in pruned_hint
    assert "смерти=0" in pruned_hint
    assert "F8=0" in pruned_hint


def test_format_game_event_auto_peek_roasts_dm() -> None:
    from app.bog_a import format_game_event

    txt, mentioned = format_game_event(
        "vision",
        "Dev",
        {"auto_peek": True, "peek_reason": "тишина 18 мин", "has_image": True},
    )
    assert "ПОДСМОТРЕЛ" in txt
    assert "Dev" in txt
    assert "ЛИЧНО в F7" in txt
    assert "тишина 18 мин" in txt
    assert mentioned == ["Dev"]

    manual_txt, _ = format_game_event(
        "vision",
        "Dev",
        {"caption": "глянь цех", "has_image": True},
    )
    assert manual_txt == "Dev показывает экран: глянь цех"


def test_events_factcheck_ledger_and_auto_peek_gating(monkeypatch, tmp_path) -> None:
    import base64
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from app import main as main_mod
    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings
    from app.router import RouteSpec

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_ROUTES", "kilo:nvidia/nemotron-3.5-super-vl:free")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.setenv("AUTO_FACT_EXTRACTION", "false")
    monkeypatch.setenv("VOICE_ENABLED", "false")
    monkeypatch.setenv("VISION_MEMORY_CAPTION", "false")
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)

    get_rag_settings.cache_clear()
    get_pipeline.cache_clear()

    boga_prompts: list[str] = []
    jpeg_b64 = base64.b64encode(
        b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\x42\xff\xd9"
    ).decode("ascii")

    with TestClient(main_mod.app) as client:
        assert main_mod.bog_arthur is not None

        def fake_call(route: RouteSpec, messages: list[dict], **kwargs: object) -> SimpleNamespace:
            last = messages[-1]["content"]
            txt = last[0]["text"] if isinstance(last, list) else str(last)
            boga_prompts.append(txt)
            return SimpleNamespace(
                content="норм реакция",
                route_key=route.key,
                provider=route.provider,
                model_used=route.key,
                latency_ms=10,
            )

        monkeypatch.setattr(main_mod.bog_arthur.router, "call_route", fake_call)

        # 1. Player lies in chat ("Арсен опять кабель спалил!") -> [ФАКТЧЕК ... кабели=0] injected
        r1 = client.post(
            "/events",
            json={
                "online_players": ["Dev", "Арсен"],
                "events": [
                    {
                        "event_id": "fc-1",
                        "timestamp": 1.0,
                        "player": "Dev",
                        "type": "chat",
                        "dimension": "minecraft:overworld",
                        "pos": [0, 70, 0],
                        "payload": {"message": "Арсен опять кабель спалил!"},
                    }
                ],
            },
        )
        assert r1.status_code == 200
        assert "[ФАКТЧЕК" in boga_prompts[-1] and "кабели=0" in boga_prompts[-1]

        # 2. Unforced auto-peek right after recent chat -> gated out by ProactiveArbiter (no LLM call)
        calls_before = len(boga_prompts)
        r2 = client.post(
            "/events",
            json={
                "online_players": ["Dev"],
                "events": [
                    {
                        "event_id": "peek-1",
                        "timestamp": 2.0,
                        "player": "Dev",
                        "type": "vision",
                        "payload": {
                            "auto_peek": True,
                            "force_peek": False,
                            "peek_reason": "тишина",
                            "image_mime": "image/jpeg",
                            "image_b64": jpeg_b64,
                        },
                    }
                ],
            },
        )
        assert r2.status_code == 200
        assert r2.json()["comment"] is None
        assert len(boga_prompts) == calls_before

        # 3. Forced auto-peek (/boga peek now) -> bypasses silence gate & formats public roast
        r3 = client.post(
            "/events",
            json={
                "online_players": ["Dev"],
                "events": [
                    {
                        "event_id": "peek-2",
                        "timestamp": 3.0,
                        "player": "Dev",
                        "type": "vision",
                        "payload": {
                            "auto_peek": True,
                            "force_peek": True,
                            "peek_reason": "ручная проверка",
                            "image_mime": "image/jpeg",
                            "image_b64": jpeg_b64,
                        },
                    }
                ],
            },
        )
        assert r3.status_code == 200
        assert r3.json()["comment"] == "норм реакция"
        assert r3.json()["private"] is True
        assert r3.json()["recipient"] == "Dev"
        assert r3.json()["proactive"] is True
        assert "ПОДСМОТРЕЛ ЗА Dev" in boga_prompts[-1]
        assert "ЛИЧНО в F7" in boga_prompts[-1]

        # 4. /boga/status includes recent_ledger
        st = client.get("/boga/status")
        assert st.status_code == 200
        assert "recent_ledger" in st.json()

    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()


def test_recent_event_ledger_detects_lies_and_allows_real_incidents_and_questions() -> None:
    from app.dossier import RecentEventLedger

    ledger = RecentEventLedger(window_sec=900.0)
    t0 = 20_000.0
    known = ["Арсен", "Костян", "Егор"]

    # Empty ledger, only Dev online -> cable / death / F8 claims must flag contradictions
    c_cable = ledger.detect_contradictions(
        [{"player": "Dev", "type": "chat", "payload": {"message": "Арсен опять кабель спалил!"}}],
        ["Dev"],
        known_players=known,
        now=t0,
    )
    assert "[ПРОТИВОРЕЧИЕ" in c_cable
    assert "кабел" in c_cable.lower()
    assert "Арсен" in c_cable and "нет на сервере" in c_cable.lower() or "не онлайн" in c_cable.lower()

    c_death = ledger.detect_contradictions(
        [{"player": "Dev", "type": "chat", "payload": {"message": "Костян сдох в лаве хаха"}}],
        ["Dev", "Костян"],
        known_players=known,
        now=t0,
    )
    assert "[ПРОТИВОРЕЧИЕ" in c_death and "смерти=0" in c_death

    c_f8 = ledger.detect_contradictions(
        [{"player": "Dev", "type": "chat", "payload": {"message": "Арсен кинул на меня рапорт f8"}}],
        ["Dev", "Арсен"],
        known_players=known,
        now=t0,
    )
    assert "[ПРОТИВОРЕЧИЕ" in c_f8 and "F8=0" in c_f8

    # Questions must NOT trigger lie accusations
    c_q = ledger.detect_contradictions(
        [{"player": "Dev", "type": "chat", "payload": {"message": "Арсен опять кабель спалил?"}}],
        ["Dev"],
        known_players=known,
        now=t0,
    )
    assert c_q == ""

    # When a real cable burn happened and Arsen is online -> NO contradiction
    ledger.record_events(
        [
            {
                "player": "кто-то",
                "type": "tilt_discharge",
                "payload": {"cables_melted": 2, "gear_exploded": 0, "nearest_player": "Арсен"},
            }
        ],
        now=t0,
    )
    c_real = ledger.detect_contradictions(
        [{"player": "Dev", "type": "chat", "payload": {"message": "Арсен опять кабель спалил!"}}],
        ["Dev", "Арсен"],
        known_players=known,
        now=t0 + 10.0,
    )
    assert c_real == ""


def test_boga_places_contradiction_cue_after_events_at_recency_edge(tmp_path) -> None:
    from types import SimpleNamespace

    from app.bog_a import BogA
    from app.corpus import CorpusBundle, LorebookResolver

    corpus = CorpusBundle(
        corpus_dir=tmp_path,
        soul_text="Ты Артур.",
        soul_source="test",
        author_note="коротко",
        fewshots=[],
        lorebook=LorebookResolver(entities_data={}),
        reticl=None,
        reticl_k=0,
    )
    boga = BogA(router=SimpleNamespace(ready=False, routes=[]), corpus=corpus)
    prompt = boga._build_dynamic_user_prompt(
        events_text="Dev: Арсен опять кабель спалил!",
        dynamic_hints=[
            "[РЕЖИМ БОГА А: Угар]",
            "[ПРОТИВОРЕЧИЕ — ПОЙМАН НА ВРАНЬЕ] Dev ПИЗДИТ в чате",
        ],
    )
    assert prompt.index("[РЕЖИМ БОГА А") < prompt.index("Арсен опять кабель спалил!")
    assert prompt.index("[ПРОТИВОРЕЧИЕ") > prompt.index("Арсен опять кабель спалил!")


def test_recent_event_ledger_distinguishes_ingame_anchors_from_out_of_scope() -> None:
    from app.dossier import RecentEventLedger

    ledger = RecentEventLedger(window_sec=900.0)
    t0 = 30_000.0
    known = ["Арсен", "Костян", "Егор"]

    def check(msg: str, online: list[str] | None = None) -> str:
        return ledger.detect_contradictions(
            [{"player": "Dev", "type": "chat", "payload": {"message": msg}}],
            online if online is not None else ["Dev"],
            known_players=known,
            now=t0,
        )

    # 1. Explicit in-game / present-scene anchors + offline Arsen -> must catch the lie
    for msg in (
        "арсен уебище ломает блоки тут рядом специально",
        "я говорю арсен убил медведя здесь в игре",
        "арсен копает скуфит в шахте",
    ):
        res = check(msg)
        assert "[ПРОТИВОРЕЧИЕ" in res, msg
        assert "Арсен" in res and "НЕ онлайн" in res, msg

    # 2. Out-of-Scope / real life / other games / ambiguous -> must NOT trigger
    for msg in (
        "арсен долбаеб убил медведя",
        "арсен вчера мышку сломал",
        "арсен в доте сдох на рошане",
        "арсен в реале блок сигарет купил",
        "арсен дома на даче баню построил",
    ):
        assert check(msg) == "", msg

    # 3. True absence / departure / hypotheticals -> must NOT trigger
    for msg in (
        "арсена нет в игре",
        "арсен вышел с сервера",
        "где арсен на сервере",
        "когда арсен зайдёт на базу",
        "если арсен придет в шахту",
    ):
        assert check(msg) == "", msg

    # 4. When Arsen IS online -> NO contradiction
    assert check("арсен уебище ломает блоки тут рядом специально", online=["Dev", "Арсен"]) == ""


def test_recent_event_ledger_disambiguates_vocative_vs_live_arthur() -> None:
    from app.dossier import RecentEventLedger

    ledger = RecentEventLedger(window_sec=900.0)
    t0 = 1000.0
    known = ["Dev", "Арсен", "Артур"]

    def check(msg: str, online: list[str] | None = None) -> str:
        return ledger.detect_contradictions(
            [{"player": "Dev", "type": "chat", "payload": {"message": msg}}],
            online if online is not None else ["Dev"],
            known_players=known,
            now=t0,
        )

    # Vocative questions to Bog A without '?' must NEVER trigger offline-Arthur contradiction
    for msg in (
        "артур ты в последний раз видел овцу или крипера",
        "артур в последний раз ты видел крипера",
        "артур, а ты крипера видел",
    ):
        assert check(msg) == "", msg

    # 3rd-person assertions about live player Arthur while offline DO trigger contradiction
    assert "[ПРОТИВОРЕЧИЕ" in check("артур убил крипера в пещере")
    assert "[ПРОТИВОРЕЧИЕ" in check("артур, артур убил крипера в пещере")

    # Once live player Arthur joins, 3rd-person statements about him are not contradictions
    assert check("артур убил крипера в пещере", online=["Dev", "Артур"]) == ""


def test_boga_guide_turn_uses_positive_grounding_instead_of_no_help_authors_note(tmp_path) -> None:
    from types import SimpleNamespace

    from app.bog_a import BogA
    from app.corpus import CorpusBundle, LorebookResolver

    corpus = CorpusBundle(
        corpus_dir=tmp_path,
        soul_text="Ты Артур.",
        soul_source="test",
        author_note="не помогай как ИИ, реагируй как Артур: коротко, криво, похуй",
        fewshots=[],
        lorebook=LorebookResolver(entities_data={}),
        reticl=None,
        reticl_k=0,
    )
    boga = BogA(router=SimpleNamespace(ready=False, routes=[]), corpus=corpus)

    # Guide turn: conflicting 'не помогай' note must be replaced by positive guide-grounding instruction
    guide_prompt = boga._build_dynamic_user_prompt(
        events_text="Dev: назови квесты в главе стим",
        guide_context="1.1 · Скуфит из земли\n1.2 · Нормис-пыль",
    )
    assert "не помогай" not in guide_prompt.lower()
    assert "[ПОДСКАЗКА ПО ИГРЕ]" in guide_prompt
    assert "назван" in guide_prompt.lower() or "факт" in guide_prompt.lower()

    # Non-guide banter turn: preserves original AUTHOR'S NOTE verbatim
    banter_prompt = boga._build_dynamic_user_prompt(events_text="Dev: го в доту")
    assert "не помогай как ИИ" in banter_prompt

    # Static system prompt covers quests/chapters/mechanics beyond just 'как что-то сделать'
    assert "квест" in boga.system.lower() and "[ПОДСКАЗКА ПО ИГРЕ]" in boga.system
