"""Reproducible voice pipeline latency benchmark on real user recordings (.m4a -> 16 kHz WAV)."""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv

SERVICE_ROOT = Path(__file__).resolve().parent.parent
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

DEFAULT_RECORDINGS = Path(r"E:\Users\fast1\Documents\Sound Recordings")


def _load_key(use_hkcu: bool) -> None:
    if use_hkcu and sys.platform == "win32":
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as rk:
            for var_name in ("GEMINI_API_KEY", "GROQ_API_KEY"):
                try:
                    val, _ = winreg.QueryValueEx(rk, var_name)
                    if val.strip():
                        os.environ[var_name] = val.strip()
                except FileNotFoundError:
                    pass
    load_dotenv(SERVICE_ROOT / ".env", override=False)
    if not (os.getenv("GEMINI_API_KEY") or "").strip():
        raise SystemExit("GEMINI_API_KEY is empty")


def _convert_recordings(rec_dir: Path) -> dict[str, bytes]:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise SystemExit("ffmpeg not found in PATH")
    wavs: dict[str, bytes] = {}
    for p in sorted(rec_dir.glob("*.m4a")):
        wavs[p.name] = subprocess.check_output(
            [ffmpeg, "-v", "error", "-i", str(p), "-ac", "1", "-ar", "16000", "-f", "wav", "pipe:1"]
        )
    if not wavs:
        raise SystemExit(f"No .m4a recordings found in {rec_dir}")
    return wavs


async def _run_pass(
    label: str,
    *,
    wavs: dict[str, bytes],
    stt_models: tuple[str, ...],
    tts_models: tuple[str, ...],
    vad_ms: int,
) -> None:
    from app.bog_a import BogA
    from app.voice_live import LiveVoiceService
    from app.voice_stt import VoiceSttService, should_trigger_voice_turn

    api_key = os.environ["GEMINI_API_KEY"].strip()
    boga = BogA()
    stt = VoiceSttService(api_key=api_key, enabled=True, models=stt_models, timeout_sec=15.0)
    tts = LiveVoiceService(api_key=api_key, enabled=True, models=tts_models, timeout_sec=15.0)

    print(f"\n=== {label} (STT={stt_models[0]}, TTS={tts_models[0]}, VAD={vad_ms}ms) ===")
    rows: list[tuple[int, int, int, int, int]] = []
    for name, wav in wavs.items():
        t_all = time.perf_counter()
        sres = stt.transcribe(wav)
        trig, _ = should_trigger_voice_turn(sres.text, mic_mode="wake")

        t_llm = time.perf_counter()
        obs = boga.observe_detailed(
            [{"type": "chat", "player": "Dev", "payload": {"message": sres.text}}],
            online_players=["Dev"],
        )
        llm_ms = int((time.perf_counter() - t_llm) * 1000)
        reply = (obs.reply or "").strip()

        vres = await tts.synthesize(reply or "ага", mood_code="ugar", mood_label="Угар")
        total_ms = int((time.perf_counter() - t_all) * 1000)
        rows.append((sres.latency_ms, llm_ms, vres.ttfa_ms, vres.latency_ms, total_ms))
        preview = reply.replace("\n", " / ")[:55]
        print(
            f"  {name:30s} | STT={sres.latency_ms:4d}ms ({sres.model}) | "
            f"LLM={llm_ms:4d}ms | TTS ttfa={vres.ttfa_ms:4d}ms total={vres.latency_ms:4d}ms ({vres.model}) | "
            f"E2E={total_ms:5d}ms (+VAD={total_ms + vad_ms:5d}ms) | trig={trig} | {sres.text!r} -> {preview!r}"
        )

    n = len(rows)
    avg = [sum(r[i] for r in rows) // n for i in range(5)]
    print(
        f"  AVG [{label}]: STT={avg[0]}ms | LLM={avg[1]}ms | "
        f"TTS ttfa={avg[2]}ms total={avg[3]}ms | E2E={avg[4]}ms (+{vad_ms}ms VAD = {avg[4] + vad_ms}ms)"
    )


async def _run_2b_stream_pass(wavs: dict[str, bytes], *, stt_models_override: str = "") -> None:
    import socket

    import uvicorn

    os.environ["MCP_ENABLED"] = "false"
    os.environ["DREAM_ENABLED"] = "false"
    os.environ["AUTO_FACT_EXTRACTION"] = "false"
    os.environ["VOICE_ENABLED"] = "true"
    os.environ["VOICE_STT_ENABLED"] = "true"
    if stt_models_override:
        os.environ["VOICE_STT_MODELS"] = stt_models_override

    from app import main as main_mod

    main_mod.voice_stt = None

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    config = uvicorn.Config(main_mod.app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    srv_task = asyncio.create_task(server.serve())
    base_url = f"http://127.0.0.1:{port}"
    vad_ms = 650
    print(f"\n=== Stage 2B (Live TCP uvicorn {base_url}/voice/input/stream, VAD={vad_ms}ms) ===")

    try:
        async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
            for _ in range(50):
                try:
                    hr = await client.get("/health")
                    if hr.status_code == 200:
                        break
                except Exception:
                    pass
                await asyncio.sleep(0.1)

            rows: list[tuple[int, int, int, int, int]] = []
            for name, wav in wavs.items():
                t0 = time.perf_counter()
                meta_ms = text_ms = first_audio_ms = 0
                stt_ms = llm_ms = 0
                transcript = comment = vmodel = ""
                audio_chunks = 0
                audio_bytes = 0
                async with client.stream(
                    "POST",
                    "/voice/input/stream",
                    json={"player": "Dev", "wav_b64": base64.b64encode(wav).decode("ascii"), "mic_mode": "wake"},
                ) as resp:
                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        ev = json.loads(line)
                        now_ms = int((time.perf_counter() - t0) * 1000)
                        et = ev.get("type")
                        if et == "meta":
                            meta_ms = now_ms
                            stt_ms = int(ev.get("stt_latency_ms") or now_ms)
                            transcript = ev.get("transcript") or ""
                        elif et == "text":
                            text_ms = now_ms
                            llm_ms = int(ev.get("llm_latency_ms") or 0)
                            comment = ev.get("comment") or ""
                        elif et == "audio":
                            if not first_audio_ms:
                                first_audio_ms = now_ms
                            vmodel = ev.get("voice_model") or ""
                            audio_chunks += 1
                            audio_bytes += len(base64.b64decode(ev["pcm_b64"]))
                total_ms = int((time.perf_counter() - t0) * 1000)
                rows.append((stt_ms, llm_ms, first_audio_ms or total_ms, text_ms or total_ms, total_ms))
                preview = comment.replace("\n", " / ")[:50]
                dur = round(audio_bytes / 48000, 2)
                print(
                    f"  {name:30s} | STT(meta)={meta_ms:4d}ms | Text={text_ms:4d}ms | "
                    f"1stAudio(TTFA)={first_audio_ms:4d}ms (+VAD={first_audio_ms + vad_ms:4d}ms) | "
                    f"Total={total_ms:4d}ms ({audio_chunks}ch, {dur}s {vmodel}) | "
                    f"{transcript!r} -> {preview!r}"
                )
            n = len(rows)
            avg = [sum(r[i] for r in rows) // n for i in range(5)]
            print(
                f"  AVG [Stage 2B]: STT={avg[0]}ms | LLM={avg[1]}ms | Text={avg[3]}ms | "
                f"1stAudio(TTFA)={avg[2]}ms (+{vad_ms}ms VAD = {avg[2] + vad_ms}ms) | Total={avg[4]}ms"
            )
    finally:
        server.should_exit = True
        await srv_task


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--recordings-dir", type=Path, default=DEFAULT_RECORDINGS)
    parser.add_argument("--mode", choices=("baseline", "2a", "2b", "all"), default="2b")
    parser.add_argument("--stt-models", default="")
    parser.add_argument("--use-hkcu", action="store_true")
    args = parser.parse_args()

    _load_key(args.use_hkcu)
    wavs = _convert_recordings(args.recordings_dir)

    async def _run() -> None:
        if args.mode in ("baseline", "all"):
            await _run_pass(
                "Baseline (Block 3)",
                wavs=wavs,
                stt_models=("gemini-3.5-flash-lite",),
                tts_models=("gemini-4-live",),
                vad_ms=1000,
            )
        if args.mode in ("2a", "all"):
            await _run_pass(
                "Stage 2A",
                wavs=wavs,
                stt_models=("gemini-transcribe-1", "gemini-3.5-flash-lite"),
                tts_models=("gemini-4-live", "gemini-3.8-live"),
                vad_ms=650,
            )
        if args.mode in ("2b", "all"):
            await _run_2b_stream_pass(wavs, stt_models_override=args.stt_models)

    asyncio.run(_run())


if __name__ == "__main__":
    main()
