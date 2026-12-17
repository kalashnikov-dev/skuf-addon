from __future__ import annotations

import base64
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.bog_a import BogA
from app.corpus import CorpusBundle, LorebookResolver
from app.main import GameEvent, _extract_valid_image, app
from app.router import LLMRouter, RouteSpec


def _sample_jpeg_b64(size_pad: int = 16) -> str:
    raw = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + (b"\x42" * size_pad) + b"\xff\xd9"
    return base64.b64encode(raw).decode("ascii")


def _sample_png_b64() -> str:
    raw = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01"
    return base64.b64encode(raw).decode("ascii")


def test_extract_valid_image_validation() -> None:
    ok_jpg = GameEvent(event_id="1", timestamp=1.0, player="Dev", type="vision", payload={"image_b64": _sample_jpeg_b64()})
    b64, mime = _extract_valid_image([ok_jpg])
    assert b64 is not None and mime == "image/jpeg"

    ok_png = GameEvent(event_id="2", timestamp=1.0, player="Dev", type="vision", payload={"image_b64": _sample_png_b64()})
    b64_p, mime_p = _extract_valid_image([ok_png])
    assert b64_p is not None and mime_p == "image/png"

    bad_magic = GameEvent(
        event_id="3",
        timestamp=1.0,
        player="Dev",
        type="vision",
        payload={"image_b64": base64.b64encode(b"NOT_AN_IMAGE_DATA").decode("ascii")},
    )
    assert _extract_valid_image([bad_magic]) == (None, "image/jpeg")

    bad_b64 = GameEvent(event_id="4", timestamp=1.0, player="Dev", type="vision", payload={"image_b64": "%%%not-base64%%%"})
    assert _extract_valid_image([bad_b64]) == (None, "image/jpeg")

    oversized = GameEvent(event_id="5", timestamp=1.0, player="Dev", type="vision", payload={"image_b64": _sample_jpeg_b64(size_pad=260_000)})
    assert _extract_valid_image([oversized]) == (None, "image/jpeg")


def test_boga_vision_builds_multimodal_user_message_with_stable_prefix(tmp_path: Path) -> None:
    corpus = CorpusBundle(
        corpus_dir=tmp_path,
        soul_text="Ты Артур.",
        soul_source="test",
        author_note="коротко",
        fewshots=[{"setup": "привет", "arthur": "здаров"}],
        lorebook=LorebookResolver(entities_data={}),
        reticl=None,
        reticl_k=0,
    )

    seen_calls: list[list[dict[str, Any]]] = []

    class CaptureVisionRouter(LLMRouter):
        def call_route(self, route: RouteSpec, messages: list[dict[str, Any]], **kwargs: Any) -> Any:
            seen_calls.append(messages)
            return SimpleNamespace(
                content="норм коробка\nкабели кривые ток",
                route_key=route.key,
                provider=route.provider,
                model_used=route.key,
                latency_ms=55,
            )

    boga = BogA(router=CaptureVisionRouter([RouteSpec("kilo", "nvidia/nemotron-3.5-super-vl:free")]), corpus=corpus)
    b64 = _sample_jpeg_b64()
    res = boga.observe_detailed(
        [{"player": "Костян", "type": "vision", "payload": {"caption": "зацени базу"}}],
        online_players=["Костян"],
        image_b64=b64,
        image_mime="image/jpeg",
    )
    assert res.reply == "норм коробка\nкабели кривые ток"
    assert len(seen_calls) == 1
    msgs = seen_calls[0]
    assert msgs[0]["role"] == "system" and "Ты Артур." in msgs[0]["content"]
    user_content = msgs[-1]["content"]
    assert isinstance(user_content, list)
    assert user_content[0]["type"] == "text"
    assert "[ЗРЕНИЕ]" in user_content[0]["text"]
    assert "Костян показывает экран: зацени базу" in user_content[0]["text"]
    assert user_content[1] == {
        "type": "image_url",
        "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
    }


def test_fastapi_events_vision_with_guide_snapshot_no_base64_leak(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_ROUTES", "kilo:nvidia/nemotron-3.5-super-vl:free")
    monkeypatch.setenv("DREAM_ENABLED", "false")
    monkeypatch.setenv("AUTO_FACT_EXTRACTION", "false")
    monkeypatch.setenv("VOICE_ENABLED", "false")
    monkeypatch.setenv("VISION_MEMORY_CAPTION", "false")
    monkeypatch.delenv("EVENTS_API_KEY", raising=False)

    from app import main as main_mod
    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings

    get_rag_settings.cache_clear()
    get_pipeline.cache_clear()

    b64 = _sample_jpeg_b64()
    captured: list[dict[str, Any]] = []

    with TestClient(app) as client:
        assert main_mod.bog_arthur is not None

        def fake_call_route(route: RouteSpec, messages: list[dict[str, Any]], **kwargs: Any) -> Any:
            captured.append({"messages": messages})
            return SimpleNamespace(
                content="огонь цнцшка\nно кабели сгорят",
                route_key=route.key,
                provider=route.provider,
                model_used=route.key,
                latency_ms=40,
            )

        monkeypatch.setattr(main_mod.bog_arthur.router, "call_route", fake_call_route)

        resp = client.post(
            "/events",
            json={
                "online_players": ["Костян"],
                "events": [
                    {
                        "event_id": "vis-1",
                        "timestamp": 1.0,
                        "player": "Костян",
                        "type": "vision",
                        "payload": {
                            "caption": "зацени цех",
                            "image_mime": "image/jpeg",
                            "image_b64": b64,
                            "guide_snapshot": {
                                "dimension": "overworld",
                                "y": 64,
                                "looking_at": {"name": "CNC Machine (LV)", "id": "skufaddon:lv_cnc_machine"},
                                "inventory": [{"name": "Скуфитовый слиток", "count": 1}],
                            },
                        },
                    }
                ],
            },
        )
        assert resp.status_code == 200
        assert resp.json()["comment"] == "огонь цнцшка\nно кабели сгорят"

        assert len(captured) == 1
        u_content = captured[0]["messages"][-1]["content"]
        assert isinstance(u_content, list)
        assert "CNC Machine (LV)" in u_content[0]["text"]
        assert u_content[1]["image_url"]["url"] == f"data:image/jpeg;base64,{b64}"

        # Ensure raw base64 never leaked into trajectories.jsonl or history.json
        for fn in ("trajectories.jsonl", "history.json"):
            p = tmp_path / fn
            if p.exists():
                assert b64 not in p.read_text(encoding="utf-8")

    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()
