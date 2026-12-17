from __future__ import annotations

import base64
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient


def test_sqlite_history_page_paginates_by_before_id_and_isolates_scopes(tmp_path: Path) -> None:
    from app.rag.sqlite_store import SqliteMemoryStore

    store = SqliteMemoryStore(tmp_path / "memory.db", vec_enabled=False)
    try:
        dev_ids: list[int] = []
        for idx in range(6):
            tid = store.add_history(
                role="player" if idx % 2 == 0 else "observer",
                text=f"сообщение {idx}",
                player="Dev" if idx % 2 == 0 else None,
                event_type="chat" if idx % 2 == 0 else None,
                ts=100.0 + idx,
                scope="private:dev",
            )
            dev_ids.append(tid)
        store.add_history(
            role="event",
            text="[ЛС от Arsen] секрет арсена",
            player="Arsen",
            event_type="chat",
            ts=200.0,
            scope="private:arsen",
        )
        store.add_history(
            role="event",
            text="общий чат",
            player="Dev",
            event_type="chat",
            ts=201.0,
            scope="global",
        )

        page1, has_more1 = store.history_page(scope="private:dev", limit=4)
        assert has_more1 is True
        assert [r["id"] for r in page1] == dev_ids[2:]
        assert [r["text"] for r in page1] == ["сообщение 2", "сообщение 3", "сообщение 4", "сообщение 5"]

        page2, has_more2 = store.history_page(scope="private:dev", limit=4, before_id=page1[0]["id"])
        assert has_more2 is False
        assert [r["id"] for r in page2] == dev_ids[:2]
        assert [r["text"] for r in page2] == ["сообщение 0", "сообщение 1"]
    finally:
        store.close()


def test_get_boga_dm_history_cleans_prefixes_marks_voice_and_isolates_players(
    monkeypatch, tmp_path: Path
) -> None:
    from app import main as main_mod
    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_ROUTES", "kilo:nvidia/nemotron-3.5-super-vl:free")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.setenv("AUTO_FACT_EXTRACTION", "false")
    monkeypatch.setenv("VOICE_ENABLED", "false")
    monkeypatch.setenv("RAG_ENABLED", "false")
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)
    get_rag_settings.cache_clear()
    get_pipeline.cache_clear()

    with TestClient(main_mod.app) as client:
        pipe = get_pipeline()
        assert pipe.store is not None
        pipe.store.add_history(
            role="event",
            text="[ЛС от Dev] Dev пишет тебе в личку (остальные игроки НЕ видят): где мой сундук?",
            player="Dev",
            event_type="chat",
            ts=10.0,
            scope="private:dev",
        )
        pipe.store.add_history(
            role="event",
            text="[ЛС от Dev] Dev шепчет в микрофон в личку (остальные игроки НЕ видят): запомни код 42",
            player="Dev",
            event_type="chat",
            ts=11.0,
            scope="private:dev",
        )
        pipe.store.add_history(
            role="event",
            text="[ЛС от Dev] Dev показывает экран в личку (остальные игроки НЕ видят): зацени печку",
            player="Dev",
            event_type="vision",
            ts=12.0,
            scope="private:dev",
        )
        pipe.store.add_history(
            role="observer",
            text="ответ\nв две строки",
            player=None,
            event_type=None,
            ts=13.0,
            scope="private:dev",
        )

        r_dev = client.get("/boga/dm/history?player=Dev&limit=100")
        assert r_dev.status_code == 200
        d_dev = r_dev.json()
        assert d_dev["ok"] is True
        assert d_dev["scope"] == "private:dev"
        assert d_dev["has_more"] is False
        msgs = d_dev["messages"]
        assert len(msgs) == 4
        assert msgs[0]["role"] == "user"
        assert msgs[0]["text"] == "где мой сундук?"
        assert msgs[0]["voice"] is False
        assert msgs[1]["role"] == "user"
        assert msgs[1]["text"] == "запомни код 42"
        assert msgs[1]["voice"] is True
        assert msgs[2]["role"] == "user"
        assert "зацени печку" in msgs[2]["text"]
        assert msgs[3]["role"] == "assistant"
        assert msgs[3]["text"] == "ответ\nв две строки"
        assert d_dev["oldest_id"] == msgs[0]["id"]

        r_arsen = client.get("/boga/dm/history?player=Arsen&limit=100")
        assert r_arsen.status_code == 200
        assert r_arsen.json()["messages"] == []

    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()


def test_events_private_vision_routes_to_private_scope(monkeypatch, tmp_path: Path) -> None:
    from app import main as main_mod
    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings
    from app.router import RouteSpec

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_ROUTES", "kilo:nvidia/nemotron-3.5-super-vl:free")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.setenv("AUTO_FACT_EXTRACTION", "false")
    monkeypatch.setenv("VOICE_ENABLED", "false")
    monkeypatch.setenv("RAG_ENABLED", "false")
    monkeypatch.setenv("VISION_MEMORY_CAPTION", "false")
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)
    get_rag_settings.cache_clear()
    get_pipeline.cache_clear()

    fake_jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"\xff\xd9"

    with TestClient(main_mod.app) as client:
        assert main_mod.bog_arthur is not None

        def fake_call(route: RouteSpec, messages: list[dict], **kwargs: object) -> SimpleNamespace:
            return SimpleNamespace(
                content="кривая печка у тебя",
                route_key=route.key,
                provider=route.provider,
                model_used=route.key,
                latency_ms=10,
            )

        monkeypatch.setattr(main_mod.bog_arthur.router, "call_route", fake_call)

        resp = client.post(
            "/events",
            json={
                "online_players": ["Dev", "Arsen"],
                "events": [
                    {
                        "event_id": "vis-dm-1",
                        "timestamp": 1.0,
                        "player": "Dev",
                        "type": "vision",
                        "payload": {
                            "private": True,
                            "recipient": "Dev",
                            "caption": "глянь",
                            "image_mime": "image/jpeg",
                            "image_b64": base64.b64encode(fake_jpeg).decode("ascii"),
                        },
                    }
                ],
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["private"] is True
        assert body["recipient"] == "Dev"
        assert body["comment"] == "кривая печка у тебя"

        pipe = get_pipeline()
        assert pipe.store is not None
        priv_hist = pipe.store.recent_history(10, scope="private:dev")
        glob_hist = pipe.store.recent_history(10, scope="global")
        assert any("кривая печка" in r["text"] for r in priv_hist)
        assert all("кривая печка" not in r["text"] for r in glob_hist)

    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()


def test_events_private_text_skips_tts_unless_explicit(monkeypatch, tmp_path: Path) -> None:
    from app import main as main_mod
    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings
    from app.router import RouteSpec

    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_ROUTES", "kilo:nvidia/nemotron-3.5-super-vl:free")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.setenv("AUTO_FACT_EXTRACTION", "false")
    monkeypatch.setenv("VOICE_ENABLED", "false")
    monkeypatch.setenv("RAG_ENABLED", "false")
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)
    get_rag_settings.cache_clear()
    get_pipeline.cache_clear()

    synth_calls: list[str] = []

    class _FakeVoice:
        def is_active(self) -> bool:
            return True

        async def synthesize(self, text: str, **kwargs: object) -> SimpleNamespace:
            synth_calls.append(text)
            return SimpleNamespace(
                pcm=b"\x01\x00" * 480,
                sample_rate=24000,
                duration_s=0.02,
                voice="Orus",
                model="test-live",
                ttfa_ms=1,
                latency_ms=2,
            )

    monkeypatch.setattr(main_mod, "get_live_voice", lambda: _FakeVoice())

    with TestClient(main_mod.app) as client:
        assert main_mod.bog_arthur is not None

        def fake_call(route: RouteSpec, messages: list[dict], **kwargs: object) -> SimpleNamespace:
            return SimpleNamespace(
                content="тихий ответ в личку",
                route_key=route.key,
                provider=route.provider,
                model_used=route.key,
                latency_ms=10,
            )

        monkeypatch.setattr(main_mod.bog_arthur.router, "call_route", fake_call)

        r_quiet = client.post(
            "/events",
            json={
                "online_players": ["Dev"],
                "events": [
                    {
                        "event_id": "dm-quiet-1",
                        "timestamp": 1.0,
                        "player": "Dev",
                        "type": "chat",
                        "payload": {"private": True, "recipient": "Dev", "message": "привет тихо"},
                    }
                ],
            },
        )
        assert r_quiet.status_code == 200
        d_quiet = r_quiet.json()
        assert d_quiet["comment"] == "тихий ответ в личку"
        assert d_quiet["audio_pcm_b64"] is None
        assert synth_calls == []

        r_voiced = client.post(
            "/events",
            json={
                "online_players": ["Dev"],
                "events": [
                    {
                        "event_id": "dm-voiced-1",
                        "timestamp": 2.0,
                        "player": "Dev",
                        "type": "chat",
                        "payload": {
                            "private": True,
                            "recipient": "Dev",
                            "message": "привет со звуком",
                            "tts": True,
                        },
                    }
                ],
            },
        )
        assert r_voiced.status_code == 200
        d_voiced = r_voiced.json()
        assert d_voiced["comment"] == "тихий ответ в личку"
        assert d_voiced["audio_pcm_b64"] is not None
        assert len(synth_calls) == 1

    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()
