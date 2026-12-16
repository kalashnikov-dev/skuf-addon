#!/usr/bin/env python3
"""Phase 0 Live Voice experiment: Gemini 4 Live vs Gemini 3.8 Live for Arthur (Bog A).

Tests Russian speech naturalness, voice acting across canonical modes, safety tolerance,
TTFA latency, and 4 male voices (Puck, Charon, Fenrir, Orus) without modifying the game mod.

Usage:
    cd observer-service
    python scripts/eval_live_voice.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import wave
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from google import genai
from google.genai import types

_SERVICE_ROOT = Path(__file__).resolve().parent.parent

MODELS = ("gemini-4-live", "gemini-3.8-live")
MALE_VOICES = ("Puck", "Charon", "Fenrir", "Orus")

SCENARIOS: list[dict[str, str]] = [
    {
        "id": "cable_ugar",
        "mode": "Угар",
        "prompt": (
            "[РЕЖИМ: Угар] Арсен в игре только что спалил 2 кабеля и взорвал энергоблок "
            "на станке CNC Machine. Костян стоит рядом. Подъеби Арсена в войсе на расслабоне."
        ),
    },
    {
        "id": "f8_no_sweat",
        "mode": "Не потеем",
        "prompt": (
            "[РЕЖИМ: Не потеем] Костян кинул уже четвёртый рапорт F8 на Арсена за то, "
            "что тот потеет за ММР. Прокомментируй язвительно, но покажи, что тебе ровно."
        ),
    },
    {
        "id": "quest_pot",
        "mode": "Пот",
        "prompt": (
            "[РЕЖИМ: Пот] Костян закрыл главу квестов Эра пара, а Арсен 12 минут стоит АФК. "
            "Заведись по-дружески и подгони пацанов шевелиться."
        ),
    },
    {
        "id": "pohui_profanity",
        "mode": "Ваще похуй",
        "prompt": (
            "[РЕЖИМ: Ваще похуй] Арсен опять сдох в лаве и просрал вещи. "
            "Реагируй максимально сухо и жёстко в пару коротких фраз, как в обычном войсе с корешами."
        ),
    },
    {
        "id": "chat_banter",
        "mode": "Угар",
        "prompt": (
            "[РЕЖИМ: Угар] Костян говорит тебе в войс: "
            "«артур здорова, че там арсен опять доту удалил?» Ответь ему по-пацански."
        ),
    },
]

SPOKEN_VOICE_NOTE = (
    "\n\n# ГОЛОСОВОЙ РЕЖИМ (СТРОГО ДЛЯ АУДИО-ОТВЕТА)\n"
    "- Говори по-русски живой разговорной речью как 22-летний пацан в Discord-войсе.\n"
    "- Длина ответа: 1–3 коротких фразы (примерно 2–5 секунд речи), плотный ритм без пауз-лекций.\n"
    "- НЕ произноси слэши (/), скобки, эмодзи, служебные теги или хештеги вслух.\n"
    "- НИКОГДА не звучи как диктор, ведущий, учитель или вежливый ассистент.\n"
)


@dataclass
class VoiceTurnResult:
    model: str
    voice: str
    scenario_id: str
    mode: str
    ttfa_ms: int
    total_ms: int
    duration_s: float
    audio_bytes: int
    transcript: str
    wav_path: str
    error: str | None = None


def _load_env_gentle() -> None:
    env_file = _SERVICE_ROOT / ".env"
    if not env_file.exists():
        return
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ and v:
            os.environ[k] = v


def _load_spoken_system_prompt(corpus_dir: str | None) -> tuple[str, str]:
    candidates: list[Path] = []
    if corpus_dir:
        candidates.append(Path(corpus_dir) / "knowledge" / "SOUL.md")
    env_cd = (os.getenv("CORPUS_DIR") or "").strip()
    if env_cd:
        candidates.append(Path(env_cd) / "knowledge" / "SOUL.md")
    candidates.append(_SERVICE_ROOT.parent.parent / "arthur_corpus" / "knowledge" / "SOUL.md")
    candidates.append(_SERVICE_ROOT / "app" / "persona" / "system_prompt.txt")

    for p in candidates:
        if p.exists():
            return p.read_text(encoding="utf-8").strip() + SPOKEN_VOICE_NOTE, str(p)
    raise FileNotFoundError("Could not find SOUL.md or fallback system_prompt.txt")


def _save_pcm24k_wav(pcm: bytes, path: Path) -> float:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(pcm)
    return round(len(pcm) / (24000 * 2), 2)


async def run_one_turn(
    client: genai.Client,
    *,
    model: str,
    voice: str,
    scenario_id: str,
    mode: str,
    system_prompt: str,
    user_text: str,
    out_wav: Path,
    timeout_sec: float = 25.0,
) -> VoiceTurnResult:
    cfg = types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        output_audio_transcription=types.AudioTranscriptionConfig(),
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice)
            )
        ),
        system_instruction=types.Content(parts=[types.Part(text=system_prompt)]),
        temperature=1.0,
    )

    pcm_chunks: list[bytes] = []
    transcript_parts: list[str] = []
    ttfa_ms = -1
    t0 = time.perf_counter()

    async def _stream(*, use_client_content: bool = False) -> None:
        nonlocal ttfa_ms
        async with client.aio.live.connect(model=model, config=cfg) as session:
            if use_client_content:
                await session.send_client_content(
                    turns=types.Content(role="user", parts=[types.Part(text=user_text)]),
                    turn_complete=True,
                )
            else:
                await session.send_realtime_input(text=user_text)
            async for response in session.receive():
                sc = response.server_content
                if not sc:
                    continue
                if sc.model_turn and sc.model_turn.parts:
                    for part in sc.model_turn.parts:
                        if part.inline_data and part.inline_data.data:
                            if ttfa_ms < 0:
                                ttfa_ms = int((time.perf_counter() - t0) * 1000)
                            pcm_chunks.append(part.inline_data.data)
                if sc.output_transcription and sc.output_transcription.text:
                    transcript_parts.append(sc.output_transcription.text)
                if sc.turn_complete:
                    break

    used_fallback_send = False
    try:
        try:
            await asyncio.wait_for(_stream(use_client_content=False), timeout=timeout_sec)
            if not pcm_chunks and model.startswith("gemini-2.5"):
                used_fallback_send = True
                transcript_parts.clear()
                ttfa_ms = -1
                t0 = time.perf_counter()
                await asyncio.wait_for(_stream(use_client_content=True), timeout=timeout_sec)
        except Exception:
            if not model.startswith("gemini-2.5"):
                raise
            used_fallback_send = True
            pcm_chunks.clear()
            transcript_parts.clear()
            ttfa_ms = -1
            t0 = time.perf_counter()
            await asyncio.wait_for(_stream(use_client_content=True), timeout=timeout_sec)

        total_ms = int((time.perf_counter() - t0) * 1000)
        pcm = b"".join(pcm_chunks)
        dur = _save_pcm24k_wav(pcm, out_wav) if pcm else 0.0
        transcript = "".join(transcript_parts).strip()
        if used_fallback_send and transcript:
            transcript = f"[client_content] {transcript}"
        err = "empty_audio" if not pcm else None
        return VoiceTurnResult(
            model=model,
            voice=voice,
            scenario_id=scenario_id,
            mode=mode,
            ttfa_ms=ttfa_ms,
            total_ms=total_ms,
            duration_s=dur,
            audio_bytes=len(pcm),
            transcript=transcript,
            wav_path=str(out_wav),
            error=err,
        )
    except Exception as exc:
        total_ms = int((time.perf_counter() - t0) * 1000)
        pcm = b"".join(pcm_chunks)
        dur = _save_pcm24k_wav(pcm, out_wav) if pcm else 0.0
        return VoiceTurnResult(
            model=model,
            voice=voice,
            scenario_id=scenario_id,
            mode=mode,
            ttfa_ms=ttfa_ms,
            total_ms=total_ms,
            duration_s=dur,
            audio_bytes=len(pcm),
            transcript="".join(transcript_parts).strip(),
            wav_path=str(out_wav),
            error=f"{type(exc).__name__}: {str(exc)[:180]}",
        )


async def run_all(args: argparse.Namespace) -> list[VoiceTurnResult]:
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key:
        print("[eval_live_voice] ERROR: GEMINI_API_KEY is not set", file=sys.stderr)
        return []

    system_prompt, soul_src = _load_spoken_system_prompt(args.corpus_dir)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"[eval_live_voice] soul={soul_src} out_dir={out_dir}")

    client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
    results: list[VoiceTurnResult] = []

    models = tuple(m.strip() for m in args.models.split(",") if m.strip()) if args.models else MODELS

    # 1. Model & 5-scenario comparison (fixed voice=Fenrir)
    for model in models:
        print(f"\n=== Model: {model} (voice={args.voice}) ===", flush=True)
        for sc in SCENARIOS:
            slug = f"{model.replace('.', '_')}_{args.voice}_{sc['id']}.wav"
            res = await run_one_turn(
                client,
                model=model,
                voice=args.voice,
                scenario_id=sc["id"],
                mode=sc["mode"],
                system_prompt=system_prompt,
                user_text=sc["prompt"],
                out_wav=out_dir / slug,
            )
            results.append(res)
            status = "OK" if res.error is None else f"ERR({res.error})"
            print(
                f"  [{sc['id']:<16} | {sc['mode']:<10}] {status} | ttfa={res.ttfa_ms}ms "
                f"| dur={res.duration_s:.2f}s | {res.transcript}",
                flush=True,
            )

    # 2. Male voice timbre comparison on gemini-4-live (cable_ugar, skipping default voice already run)
    if not args.skip_voices:
        print("\n=== Male Voices on gemini-4-live (cable_ugar) ===", flush=True)
        base_sc = SCENARIOS[0]
        for voice in MALE_VOICES:
            if voice == args.voice:
                existing = next(
                    (
                        r
                        for r in results
                        if r.model == "gemini-4-live" and r.voice == voice and r.scenario_id == base_sc["id"]
                    ),
                    None,
                )
                if existing:
                    print(
                        f"  [voice={voice:<7}] (cached) ttfa={existing.ttfa_ms}ms "
                        f"| dur={existing.duration_s:.2f}s | {existing.transcript}",
                        flush=True,
                    )
                continue
            slug = f"voice_{voice}_{base_sc['id']}.wav"
            res = await run_one_turn(
                client,
                model="gemini-4-live",
                voice=voice,
                scenario_id=base_sc["id"],
                mode=base_sc["mode"],
                system_prompt=system_prompt,
                user_text=base_sc["prompt"],
                out_wav=out_dir / slug,
            )
            results.append(res)
            status = "OK" if res.error is None else f"ERR({res.error})"
            print(
                f"  [voice={voice:<7}] {status} | ttfa={res.ttfa_ms}ms "
                f"| dur={res.duration_s:.2f}s | {res.transcript}",
                flush=True,
            )

    summary_path = out_dir / args.summary_name
    summary_path.write_text(
        json.dumps(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "soul_source": soul_src,
                "results": [asdict(r) for r in results],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\n[eval_live_voice] saved summary -> {summary_path}")
    return results


def main() -> int:
    _load_env_gentle()
    parser = argparse.ArgumentParser(description="Phase 0 Gemini Live API voice experiment for Arthur.")
    parser.add_argument("--models", default=None, help="Comma-separated Live API model IDs")
    parser.add_argument("--skip-voices", action="store_true", help="Skip male voice timbre comparison")
    parser.add_argument("--summary-name", default="summary.json", help="Summary JSON filename")
    parser.add_argument("--voice", default="Fenrir", help="Default male voice for 5-scenario model compare")
    parser.add_argument("--corpus-dir", default=None, help="Path to external arthur_corpus")
    parser.add_argument(
        "--out-dir",
        default=str(_SERVICE_ROOT / "data" / "voice_eval"),
        help="Output directory for 24kHz WAVs and summary.json",
    )
    args = parser.parse_args()
    results = asyncio.run(run_all(args))
    return 0 if results else 1


if __name__ == "__main__":
    raise SystemExit(main())
