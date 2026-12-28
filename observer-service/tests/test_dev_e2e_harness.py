"""Unit tests for dev_e2e_harness.py (mocked TTS/HTTP, zero network or .env)."""

from __future__ import annotations

import importlib.util
import wave
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx

_SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "dev_e2e_harness.py"
_SPEC = importlib.util.spec_from_file_location("dev_e2e_harness", _SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
harness = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(harness)


def _write_dummy_wav(path: Path, sample_rate: int = 16000, frames: int = 1600) -> Path:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * frames)
    return path


def test_synthesize_wav_16k_sapi_dispatch(tmp_path: Path) -> None:
    out = tmp_path / "out.wav"
    with patch.object(
        harness,
        "_synthesize_sapi",
        side_effect=lambda t, p, voice="pavel": _write_dummy_wav(p),
    ) as mock_sapi:
        meta = harness.synthesize_wav_16k("Привет", out, voice="irina")
    mock_sapi.assert_called_once_with("Привет", out, voice="irina")
    assert meta == {"path": str(out), "engine": "sapi", "voice": "irina"}
    info = harness.wav_info(out)
    assert info["sample_rate"] == 16000
    assert info["channels"] == 1


def test_prepare_input_wav_uses_existing_file(tmp_path: Path) -> None:
    src = _write_dummy_wav(tmp_path / "src.wav", sample_rate=24000)
    out = tmp_path / "dst.wav"
    with (
        patch.object(harness, "_synthesize_sapi") as mock_sapi,
        patch.object(
            harness,
            "_convert_to_16k_mono_wav",
            side_effect=lambda s, d: _write_dummy_wav(d),
        ) as mock_conv,
    ):
        meta = harness.prepare_input_wav(out, wav=src)
    mock_sapi.assert_not_called()
    mock_conv.assert_called_once_with(src, out)
    assert meta["engine"] == "file"
    assert meta["path"] == str(out)


def test_wait_for_boga_clips_filters_player_and_returns_boga() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        since = int(request.url.params.get("since", "0"))
        all_clips = [{"id": 1, "role": "player", "transport": "voice_wav"}]
        if calls["n"] >= 2:
            all_clips.append({"id": 2, "role": "boga", "transport": "svc_stream_dm", "wav_path": "clip.wav"})
        filtered = [c for c in all_clips if c["id"] > since]
        return httpx.Response(200, json={"ok": True, "latest_id": all_clips[-1]["id"], "clips": filtered})

    with httpx.Client(base_url="http://127.0.0.1:8089", transport=httpx.MockTransport(handler)) as client:
        clips = harness.wait_for_boga_clips(client, since_id=0, timeout_s=5.0, settle_s=0.05)
    assert len(clips) == 1
    assert clips[0]["id"] == 2
    assert clips[0]["role"] == "boga"


def test_wait_for_chat_substring() -> None:
    resp = MagicMock()
    resp.json.return_value = {"recent_chat": ["[Бог А] На линии (gemini-live)"]}
    client = MagicMock()
    client.get.return_value = resp
    assert harness.wait_for_chat_substring(client, "на линии", timeout_s=1.0) is True
