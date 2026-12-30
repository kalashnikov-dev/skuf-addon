"""Unit and endpoint tests for iPhone 13 voice report parsing (POST /voice/report)."""

from __future__ import annotations

import base64
import io
import wave
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.voice_report import (
    MAX_CUSTOM_REASON_LEN,
    infer_reason_mask,
    match_report_target,
    parse_voice_report,
    sanitize_custom_reason,
)


def _make_wav_b64(duration_ms: int = 200) -> str:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * int(16 * duration_ms))
    return base64.b64encode(buf.getvalue()).decode("ascii")


def test_match_report_target_russian_cases_and_nicknames() -> None:
    candidates = ["ArsenPlay", "Ivan", "Egor"]
    nick_map = {"arsenplay": "Арсен", "ivan": "Иван"}

    target, conf = match_report_target("Арсена опять кабеля перепутал", candidates, nick_map)
    assert target == "ArsenPlay"
    assert conf >= 0.8

    target2, conf2 = match_report_target("Иван потел за ммр", candidates, nick_map)
    assert target2 == "Ivan"
    assert conf2 >= 0.8

    target3, conf3 = match_report_target("Ване надо выписать штраф за сауну", candidates, nick_map)
    assert target3 == "Ivan"
    assert conf3 >= 0.75

    # Also match Latin-only nicknames against Cyrillic STT without nickname_map
    target_tr, conf_tr = match_report_target("Арсен опять перепутал кабеля", ["Arsen", "Ivan"], None)
    assert target_tr == "Arsen"
    assert conf_tr >= 0.8

    target4, conf4 = match_report_target("Артур несёт полную дичь", candidates, nick_map)
    assert target4 == "Бог А"
    assert conf4 >= 0.9


def test_infer_reason_mask_and_clamp() -> None:
    assert infer_reason_mask("Арсен потел за ммр и спалил кабель") == (1 | 16)
    assert infer_reason_mask("пересматривал демку втихаря") == 2
    assert infer_reason_mask("испортил вайб в сауне") == 4
    assert infer_reason_mask("списал фид на радиацию") == 8
    assert infer_reason_mask("нет реги не летит вообще") == 32
    assert infer_reason_mask("мозг гниёт уже второй час") == 64
    assert infer_reason_mask("спать лёг вместо катки") == 128
    assert infer_reason_mask("просто бегает по базе") == 0

    long_text = "  привет\n\t" + "а" * 160
    clamped = sanitize_custom_reason(long_text)
    assert len(clamped) <= MAX_CUSTOM_REASON_LEN
    assert "\n" not in clamped and "\t" not in clamped


def test_ambiguous_or_missing_target_sets_needs_picker() -> None:
    res = parse_voice_report("кто-то снова сломал ферму", ["Arsen", "Ivan"])
    assert res["target_name"] is None
    assert res["needs_picker"] is True
    assert res["custom_reason"] == "кто-то снова сломал ферму"

    tie = parse_voice_report("Арсена и Ивана надо наказать", ["Arsen", "Ivan"], nickname_map={"arsen": "Арсен", "ivan": "Иван"})
    assert tie["needs_picker"] is True


def test_voice_report_endpoint_invalid_empty_and_ok() -> None:
    import app.main as main_mod

    client = TestClient(main_mod.app)

    # 1. Invalid WAV
    r_bad = client.post("/voice/report", json={"player": "Dev", "wav_b64": "not-wav", "candidates": ["Arsen"]})
    assert r_bad.status_code == 200
    assert r_bad.json()["ok"] is False
    assert r_bad.json()["reason"] == "invalid_wav"

    # 2. Empty STT
    fake_empty = SimpleNamespace(transcribe=lambda _b: SimpleNamespace(text="", error="silence", model="gigaam", latency_ms=12))
    with patch.object(main_mod, "get_voice_stt", return_value=fake_empty):
        r_empty = client.post(
            "/voice/report",
            json={"player": "Dev", "wav_b64": _make_wav_b64(), "candidates": ["Arsen"]},
        )
    assert r_empty.status_code == 200
    assert r_empty.json()["ok"] is False
    assert r_empty.json()["reason"] == "silence"

    # 3. Valid STT matching player + reason
    fake_ok = SimpleNamespace(
        transcribe=lambda _b: SimpleNamespace(text="Арсена опять сжёг кабель похуй", error="", model="gigaam", latency_ms=40)
    )
    fake_corpus = SimpleNamespace(lorebook=SimpleNamespace(nickname_map={"arsen": "Арсен"}))
    fake_boga = SimpleNamespace(corpus=fake_corpus)
    with patch.object(main_mod, "get_voice_stt", return_value=fake_ok), patch.object(main_mod, "bog_arthur", fake_boga):
        r_ok = client.post(
            "/voice/report",
            json={"player": "Dev", "wav_b64": _make_wav_b64(), "candidates": ["Arsen", "Ivan"]},
        )
    assert r_ok.status_code == 200
    data = r_ok.json()
    assert data["ok"] is True
    assert data["target_name"] == "Arsen"
    assert (data["reasons_mask"] & 16) != 0
    assert data["needs_picker"] is False
