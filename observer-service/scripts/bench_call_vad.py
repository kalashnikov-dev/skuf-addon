"""A/B live benchmark for /boga call: Baseline vs 2A (ru-RU + START_SENSITIVITY_LOW + subtitle filter) + 1A idle nudge check."""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from google import genai
from google.genai import types

SERVICE_ROOT = Path(__file__).resolve().parent.parent
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from app.voice_call import (  # noqa: E402
    INPUT_SAMPLE_RATE,
    build_live_call_config,
    build_live_call_system_prompt,
    should_emit_user_subtitle,
)

DEFAULT_RECORDINGS = Path.home() / "Documents" / "Sound Recordings"
_CYR_RE = re.compile(r"[А-Яа-яЁё]")
_LATIN_RE = re.compile(r"[A-Za-zÀ-ÿ]")


def _load_key(use_hkcu: bool) -> str:
    if use_hkcu and sys.platform == "win32":
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as rk:
            try:
                val, _ = winreg.QueryValueEx(rk, "GEMINI_API_KEY")
                if val.strip():
                    os.environ["GEMINI_API_KEY"] = val.strip()
            except FileNotFoundError:
                pass
    load_dotenv(SERVICE_ROOT / ".env", override=False)
    key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not key:
        raise SystemExit("GEMINI_API_KEY is empty")
    return key


def _load_pcm16k_clips(rec_dir: Path) -> list[tuple[str, bytes]]:
    ffmpeg = shutil.which("ffmpeg")
    clips: list[tuple[str, bytes]] = []
    files = sorted([*rec_dir.glob("*.wav"), *rec_dir.glob("*.m4a")])
    with tempfile.TemporaryDirectory() as td:
        for f in files[:3]:
            wav_path = f
            if f.suffix.lower() != ".wav":
                if not ffmpeg:
                    raise SystemExit(f"ffmpeg required to convert {f}")
                wav_path = Path(td) / (f.stem + ".wav")
                subprocess.run(
                    [ffmpeg, "-y", "-i", str(f), "-ac", "1", "-ar", str(INPUT_SAMPLE_RATE), "-f", "wav", str(wav_path)],
                    check=True,
                    capture_output=True,
                )
            with wave.open(str(wav_path), "rb") as w:
                pcm = w.readframes(w.getnframes())
            clips.append((f.name, pcm))
    return clips


async def _run_clip(
    client: Any,
    *,
    model: str,
    voice: str,
    sys_prompt: str,
    clip_name: str,
    pcm: bytes,
    language_code: str,
    vad_low: bool,
) -> dict[str, Any]:
    cfg = build_live_call_config(
        voice=voice,
        system_prompt=sys_prompt,
        language_code=language_code,
        vad_low=vad_low,
    )
    t0 = time.perf_counter()
    first_audio_ms = 0
    in_tr: list[str] = []
    out_tr: list[str] = []
    audio_bytes = 0
    timed_out = False
    async with client.aio.live.connect(model=model, config=cfg) as sess:
        chunk_bytes = 960  # 30ms @ 16 kHz mono PCM16
        for off in range(0, len(pcm), chunk_bytes):
            await sess.send_realtime_input(
                audio=types.Blob(data=pcm[off : off + chunk_bytes], mime_type=f"audio/pcm;rate={INPUT_SAMPLE_RATE}")
            )
            await asyncio.sleep(0.02)
        t_end_audio = time.perf_counter()
        await sess.send_realtime_input(audio_stream_end=True)

        try:
            async with asyncio.timeout(15.0):
                async for msg in sess.receive():
                    sc = getattr(msg, "server_content", None)
                    if sc is None:
                        continue
                    if getattr(sc, "model_turn", None) and getattr(sc.model_turn, "parts", None):
                        for p in sc.model_turn.parts:
                            inl = getattr(p, "inline_data", None)
                            if inl is not None and getattr(inl, "data", None):
                                if first_audio_ms == 0:
                                    first_audio_ms = int((time.perf_counter() - t_end_audio) * 1000)
                                audio_bytes += len(inl.data)
                    if getattr(sc, "input_transcription", None) and sc.input_transcription.text:
                        in_tr.append(sc.input_transcription.text)
                    if getattr(sc, "output_transcription", None) and sc.output_transcription.text:
                        out_tr.append(sc.output_transcription.text)
        except TimeoutError:
            timed_out = True

    in_txt = "".join(in_tr).strip()
    out_txt = "".join(out_tr).strip()
    cyr_n = len(_CYR_RE.findall(out_txt))
    lat_n = len(_LATIN_RE.findall(out_txt))
    return {
        "clip": clip_name,
        "ttfa_ms": first_audio_ms,
        "total_ms": int((time.perf_counter() - t0) * 1000),
        "audio_bytes": audio_bytes,
        "in_tr": in_txt,
        "out_tr": out_txt,
        "subtitle_shown": should_emit_user_subtitle(in_txt),
        "reply_is_ru": cyr_n > lat_n and cyr_n > 0,
        "timed_out": timed_out,
    }


async def _run_idle_ladder_probe(client: Any, *, model: str, voice: str, sys_prompt: str) -> None:
    print("\n--- Live 1A Idle Nudge + Farewell Probe (gemini-4-live) ---")
    cfg = build_live_call_config(voice=voice, system_prompt=sys_prompt, language_code="ru-RU", vad_low=True)
    async with client.aio.live.connect(model=model, config=cfg) as sess:
        for step_name, prompt in (
            ("NUDGE", "[СИСТЕМА: игрок молчит. Коротко подколи его по-русски — спроси че молчит или уснул.]"),
            ("FAREWELL", "[СИСТЕМА: игрок так и не ответил. Коротко попрощайся в 3-6 слов по-русски и скажи что сбрасываешь трубку.]"),
        ):
            t0 = time.perf_counter()
            await sess.send_client_content(
                turns=types.Content(role="user", parts=[types.Part(text=prompt)]),
                turn_complete=True,
            )
            tr: list[str] = []
            audio_b = 0
            async with asyncio.timeout(15.0):
                async for msg in sess.receive():
                    sc = getattr(msg, "server_content", None)
                    if sc is None:
                        continue
                    if getattr(sc, "model_turn", None) and getattr(sc.model_turn, "parts", None):
                        for p in sc.model_turn.parts:
                            inl = getattr(p, "inline_data", None)
                            if inl is not None and getattr(inl, "data", None):
                                audio_b += len(inl.data)
                    if getattr(sc, "output_transcription", None) and sc.output_transcription.text:
                        tr.append(sc.output_transcription.text)
            ms = int((time.perf_counter() - t0) * 1000)
            print(f"{step_name}: {ms}ms audio={audio_b}B reply={''.join(tr).strip()!r}")


async def main_async(args: argparse.Namespace) -> None:
    key = _load_key(args.hkcu_key)
    client = genai.Client(api_key=key, http_options={"api_version": "v1beta"})
    clips = _load_pcm16k_clips(Path(args.recordings_dir))
    if not clips:
        raise SystemExit(f"No clips found in {args.recordings_dir}")

    sys_prompt = build_live_call_system_prompt(mood_code="ugar", mood_label="Угар", mode="private", caller="Dev")
    variants = [
        ("baseline", "", False),
        ("2A_ru_vad_low", "ru-RU", True),
    ]
    for label, lang, vad_low in variants:
        print(f"\n=== Variant: {label} (lang={lang or 'auto'}, vad_low={vad_low}) ===")
        for name, pcm in clips:
            res = await _run_clip(
                client,
                model=args.model,
                voice=args.voice,
                sys_prompt=sys_prompt,
                clip_name=name,
                pcm=pcm,
                language_code=lang,
                vad_low=vad_low,
            )
            print(
                f"  {res['clip']} | ttfa={res['ttfa_ms']}ms | ru={res['reply_is_ru']} | "
                f"sub={res['subtitle_shown']} | in={res['in_tr']!r} -> out={res['out_tr']!r}"
            )
    if args.test_idle:
        await _run_idle_ladder_probe(client, model=args.model, voice=args.voice, sys_prompt=sys_prompt)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recordings-dir", default=str(DEFAULT_RECORDINGS))
    ap.add_argument("--model", default="gemini-4-live")
    ap.add_argument("--voice", default="Orus")
    ap.add_argument("--hkcu-key", action="store_true", default=True)
    ap.add_argument("--test-idle", action="store_true", default=False)
    args = ap.parse_args()
    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()
