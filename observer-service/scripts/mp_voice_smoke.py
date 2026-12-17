"""Multi-player voice smoke harness for observer-service (ScopeTurnCoalescer, Shift+V whisper isolation, /voice/call all)."""

from __future__ import annotations

import argparse
import asyncio
import base64
import io
import json
import math
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from typing import Any

import httpx


def make_pcm_sine_16k(duration_s: float = 0.6, freq_hz: float = 440.0, amp: int = 4000) -> bytes:
    n_samples = max(320, int(16000 * duration_s))
    return b"".join(
        struct.pack("<h", int(amp * math.sin(2.0 * math.pi * freq_hz * i / 16000.0)))
        for i in range(n_samples)
    )


def make_wav_b64(pcm16k: bytes | None = None, *, freq_hz: float = 440.0) -> str:
    raw = pcm16k if pcm16k is not None else make_pcm_sine_16k(freq_hz=freq_hz)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(raw)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _file_to_wav_b64(path: Path) -> str | None:
    if path.suffix.lower() == ".wav":
        return base64.b64encode(path.read_bytes()).decode("ascii")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        out_path = Path(tf.name)
    try:
        subprocess.run(
            [ffmpeg, "-y", "-i", str(path), "-ac", "1", "-ar", "16000", "-f", "wav", str(out_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=15,
        )
        return base64.b64encode(out_path.read_bytes()).decode("ascii")
    except Exception:
        return None
    finally:
        out_path.unlink(missing_ok=True)


def load_wav_b64_samples(wav_dir: Path | None = None, count: int = 3) -> list[str]:
    out: list[str] = []
    if wav_dir is not None and wav_dir.is_dir():
        candidates = sorted(
            p for p in wav_dir.iterdir() if p.is_file() and p.suffix.lower() in {".wav", ".m4a"}
        )
        for cand in candidates[:count]:
            b64 = _file_to_wav_b64(cand)
            if b64:
                out.append(b64)
    while len(out) < count:
        out.append(make_wav_b64(freq_hz=330.0 + 90.0 * len(out)))
    return out[:count]


async def _post_voice_stream(client: httpx.AsyncClient, payload: dict[str, Any]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    async with client.stream("POST", "/voice/input/stream", json=payload) as resp:
        resp.raise_for_status()
        async for line in resp.aiter_lines():
            if line.strip():
                events.append(json.loads(line))
    return events


async def run_coalesce_check(
    client: httpx.AsyncClient,
    wav_dev: str,
    wav_arsen: str,
    wav_kostyan: str,
    *,
    delay_s: float = 0.08,
    trigger_first: bool = False,
) -> dict[str, Any]:
    """Verify multiple players speaking during Bog A playback coalesce into a single turn."""
    dev_task: asyncio.Task[list[dict[str, Any]]] | None = None
    first_audio_ready = asyncio.Event()

    async def _run_dev_live() -> list[dict[str, Any]]:
        evs: list[dict[str, Any]] = []
        async with client.stream(
            "POST",
            "/voice/input/stream",
            json={
                "player": "Dev",
                "wav_b64": wav_dev,
                "whispering": False,
                "mic_mode": "always",
                "online_players": ["Dev", "Arsen", "Kostyan"],
            },
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.strip():
                    continue
                ev = json.loads(line)
                evs.append(ev)
                if ev.get("type") == "audio":
                    first_audio_ready.set()
        first_audio_ready.set()
        return evs

    if trigger_first:
        dev_task = asyncio.create_task(_run_dev_live())
        try:
            await asyncio.wait_for(first_audio_ready.wait(), timeout=20.0)
        except asyncio.TimeoutError:
            pass
        await asyncio.sleep(0.15)

    async def _delayed(player: str, wav_b64: str, wait_s: float) -> list[dict[str, Any]]:
        if wait_s > 0:
            await asyncio.sleep(wait_s)
        return await _post_voice_stream(
            client,
            {
                "player": player,
                "wav_b64": wav_b64,
                "whispering": False,
                "mic_mode": "always",
                "online_players": ["Dev", "Arsen", "Kostyan"],
            },
        )

    arsen_evs, kostyan_evs = await asyncio.gather(
        _delayed("Arsen", wav_arsen, 0.0),
        _delayed("Kostyan", wav_kostyan, delay_s),
    )
    dev_evs = await dev_task if dev_task is not None else []

    by_player = {"Arsen": arsen_evs, "Kostyan": kostyan_evs}
    if dev_evs:
        by_player["Dev"] = dev_evs

    merged_count = sum(
        1
        for evs in (arsen_evs, kostyan_evs)
        if any(ev.get("type") == "meta" and ev.get("merged") is True for ev in evs)
    )
    leader_texts = [
        ev.get("comment", "")
        for evs in (arsen_evs, kostyan_evs)
        for ev in evs
        if ev.get("type") == "text"
    ]
    return {
        "merged_count": merged_count,
        "leader_texts": leader_texts,
        "events_by_player": by_player,
    }


async def run_whisper_isolation_check(
    client: httpx.AsyncClient,
    wav_dev: str,
    wav_arsen: str,
) -> dict[str, Any]:
    """Verify Shift+V whispers isolate per-player private history with zero global/peer leaks."""
    dev_evs, arsen_evs = await asyncio.gather(
        _post_voice_stream(
            client,
            {
                "player": "Dev",
                "wav_b64": wav_dev,
                "whispering": True,
                "mic_mode": "always",
                "online_players": ["Dev", "Arsen"],
            },
        ),
        _post_voice_stream(
            client,
            {
                "player": "Arsen",
                "wav_b64": wav_arsen,
                "whispering": True,
                "mic_mode": "always",
                "online_players": ["Dev", "Arsen"],
            },
        ),
    )

    h_dev = (await client.get("/boga/dm/history?player=Dev&limit=50")).json()
    h_arsen = (await client.get("/boga/dm/history?player=Arsen&limit=50")).json()
    dev_msgs = h_dev.get("messages", [])
    arsen_msgs = h_arsen.get("messages", [])

    dev_priv_ok = all(ev.get("private") is True for ev in dev_evs if ev.get("type") == "meta")
    arsen_priv_ok = all(ev.get("private") is True for ev in arsen_evs if ev.get("type") == "meta")
    dev_texts = " ".join(m.get("text", "") for m in dev_msgs).lower()
    arsen_texts = " ".join(m.get("text", "") for m in arsen_msgs).lower()
    no_cross_leak = ("арсена" not in dev_texts) and ("дева" not in arsen_texts)
    isolated = dev_priv_ok and arsen_priv_ok and len(dev_msgs) >= 1 and len(arsen_msgs) >= 1 and no_cross_leak

    return {
        "isolated": isolated,
        "dev_count": len(dev_msgs),
        "arsen_count": len(arsen_msgs),
        "no_cross_leak": no_cross_leak,
    }


async def run_group_call_with_testclient(sync_client: Any, pcm16k: bytes | None = None) -> dict[str, Any]:
    """Run /voice/call mode='all' verification using Starlette TestClient."""
    chunk = pcm16k or make_pcm_sine_16k(0.2)
    with sync_client.websocket_connect("/voice/call") as ws:
        ws.send_json({"type": "start", "player": "Dev", "mode": "all", "online_players": ["Dev", "Arsen", "Kostyan"]})
        ready = ws.receive_json()
        ws.send_json({"type": "speaker", "player": "Dev"})
        ws.send_bytes(chunk)
        ws.send_json({"type": "speaker", "player": "Arsen"})
        ws.send_bytes(chunk)
        ws.send_json({"type": "audio_end"})
        ws.send_json({"type": "hangup"})
        ended = ws.receive_json()
        while ended.get("type") != "ended":
            ended = ws.receive_json()
        return {"ready": ready, "ended": ended}


async def run_group_call_live(ws_url: str, pcm16k: bytes | None = None) -> dict[str, Any]:
    """Run /voice/call mode='all' verification over live WebSocket."""
    import websockets

    chunk = pcm16k or make_pcm_sine_16k(0.3)
    async with websockets.connect(ws_url) as ws:
        await ws.send(
            json.dumps(
                {"type": "start", "player": "Dev", "mode": "all", "online_players": ["Dev", "Arsen", "Kostyan"]}
            )
        )
        ready = json.loads(await asyncio.wait_for(ws.recv(), timeout=15.0))
        await ws.send(json.dumps({"type": "speaker", "player": "Dev"}))
        await ws.send(chunk)
        await ws.send(json.dumps({"type": "speaker", "player": "Arsen"}))
        await ws.send(chunk)
        await ws.send(json.dumps({"type": "audio_end"}))
        await asyncio.sleep(0.3)
        await ws.send(json.dumps({"type": "hangup"}))
        ended: dict[str, Any] = {}
        for _ in range(20):
            raw = await asyncio.wait_for(ws.recv(), timeout=10.0)
            if isinstance(raw, bytes):
                continue
            ev = json.loads(raw)
            if ev.get("type") == "ended":
                ended = ev
                break
        return {"ready": ready, "ended": ended}


async def run_live_suite(base_url: str, wav_dir: Path | None) -> dict[str, Any]:
    wavs = load_wav_b64_samples(wav_dir, count=3)
    ws_base = base_url.rstrip("/").replace("http://", "ws://").replace("https://", "wss://")
    async with httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=60.0) as client:
        coalesce = await run_coalesce_check(client, wavs[0], wavs[1], wavs[2], delay_s=0.15, trigger_first=True)
        whisper = await run_whisper_isolation_check(client, wavs[0], wavs[1])
    group_call = await run_group_call_live(f"{ws_base}/voice/call")
    return {
        "coalesce_merged": coalesce["merged_count"],
        "coalesce_leader_replies": len(coalesce["leader_texts"]),
        "whisper": whisper,
        "group_call": group_call,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Multi-player voice smoke check for Skuf observer-service")
    parser.add_argument("--base-url", default="http://127.0.0.1:8088")
    parser.add_argument("--wav-dir", default="")
    args = parser.parse_args(argv)
    wav_dir = Path(args.wav_dir) if args.wav_dir else None
    summary = asyncio.run(run_live_suite(args.base_url, wav_dir))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
