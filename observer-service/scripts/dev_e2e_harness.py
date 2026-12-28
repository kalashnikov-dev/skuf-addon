"""Offline Windows SAPI TTS / WAV input + DevBridge voice/video E2E harness."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path
from typing import Any

import httpx

TARGET_SAMPLE_RATE = 16000


def _convert_to_16k_mono_wav(src_audio: Path, dst_wav: Path) -> Path:
    ffmpeg = shutil.which("ffmpeg")
    dst_wav.parent.mkdir(parents=True, exist_ok=True)
    if ffmpeg:
        subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(src_audio),
                "-ac",
                "1",
                "-ar",
                str(TARGET_SAMPLE_RATE),
                "-sample_fmt",
                "s16",
                "-f",
                "wav",
                str(dst_wav),
            ],
            check=True,
            timeout=30,
        )
        return dst_wav

    if src_audio.suffix.lower() != ".wav":
        raise RuntimeError(f"ffmpeg is required to convert non-WAV file: {src_audio}")

    import numpy as np

    with wave.open(str(src_audio), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        raw = wf.readframes(wf.getnframes())
    pcm = np.frombuffer(raw, dtype=np.int16)
    if ch > 1:
        pcm = pcm.reshape(-1, ch).mean(axis=1).astype(np.int16)
    if sr != TARGET_SAMPLE_RATE and len(pcm) > 0:
        n_out = max(1, int(round(len(pcm) * TARGET_SAMPLE_RATE / sr)))
        idx = np.linspace(0, len(pcm) - 1, n_out)
        pcm = np.clip(np.interp(idx, np.arange(len(pcm)), pcm.astype(np.float64)), -32768, 32767).astype(np.int16)
    with wave.open(str(dst_wav), "wb") as out_wf:
        out_wf.setnchannels(1)
        out_wf.setsampwidth(2)
        out_wf.setframerate(TARGET_SAMPLE_RATE)
        out_wf.writeframes(pcm.tobytes())
    return dst_wav


def _synthesize_sapi(text: str, out_wav: Path, voice: str = "pavel") -> Path:
    voice_match = "Irina" if (voice or "").lower() == "irina" else "Pavel"
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        raw_wav = Path(tf.name)
    try:
        escaped_text = text.replace("'", "''")
        escaped_out = str(raw_wav).replace("'", "''")
        ps_cmd = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"$v = $s.GetInstalledVoices() | Where-Object {{ $_.VoiceInfo.Name -like '*{voice_match}*' -and $_.VoiceInfo.Culture.Name -eq 'ru-RU' }} | Select-Object -First 1; "
            "if ($v) { $s.SelectVoice($v.VoiceInfo.Name) }; "
            f"$s.SetOutputToWaveFile('{escaped_out}'); "
            f"$s.Speak('{escaped_text}'); "
            "$s.Dispose()"
        )
        subprocess.run(["pwsh", "-NoProfile", "-Command", ps_cmd], check=True, timeout=30)
        return _convert_to_16k_mono_wav(raw_wav, out_wav)
    finally:
        raw_wav.unlink(missing_ok=True)


def synthesize_wav_16k(
    text: str,
    out_wav: Path,
    *,
    voice: str = "pavel",
) -> dict[str, Any]:
    """Synthesize Russian speech to 16 kHz mono PCM16 WAV via offline Windows SAPI."""
    chosen_voice = "irina" if (voice or "").lower() == "irina" else "pavel"
    path = _synthesize_sapi(text, out_wav, voice=chosen_voice)
    return {"path": str(path), "engine": "sapi", "voice": chosen_voice}


def prepare_input_wav(
    out_wav: Path,
    *,
    text: str | None = None,
    wav: str | Path | None = None,
    voice: str = "pavel",
) -> dict[str, Any]:
    """Prepare a 16 kHz mono PCM16 WAV from either an existing audio file or Windows SAPI TTS."""
    if wav:
        src = Path(wav)
        if not src.is_file():
            raise FileNotFoundError(f"Input audio file not found: {src}")
        path = _convert_to_16k_mono_wav(src, out_wav)
        return {"path": str(path), "engine": "file", "source": str(src.resolve())}
    if text:
        return synthesize_wav_16k(text, out_wav, voice=voice)
    raise ValueError("Provide either --text or --wav")


def wav_info(path: Path) -> dict[str, Any]:
    with wave.open(str(path), "rb") as wf:
        frames = wf.getnframes()
        sr = wf.getframerate()
        return {
            "channels": wf.getnchannels(),
            "sample_width": wf.getsampwidth(),
            "sample_rate": sr,
            "frames": frames,
            "duration_ms": int(round((frames * 1000.0) / sr)) if sr > 0 else 0,
        }


def wait_for_boga_clips(
    client: httpx.Client,
    *,
    since_id: int,
    timeout_s: float = 35.0,
    settle_s: float = 2.0,
) -> list[dict[str, Any]]:
    deadline = time.monotonic() + timeout_s
    found: list[dict[str, Any]] = []
    last_found_at = 0.0
    cursor = since_id
    while time.monotonic() < deadline:
        resp = client.get("/voice_clips", params={"since": cursor})
        resp.raise_for_status()
        data = resp.json()
        for clip in data.get("clips", []):
            cursor = max(cursor, int(clip.get("id", 0)))
            if clip.get("role") == "boga":
                found.append(clip)
                last_found_at = time.monotonic()
        if found and (time.monotonic() - last_found_at) >= settle_s:
            return found
        time.sleep(0.5)
    return found


def wait_for_chat_substring(client: httpx.Client, needle: str, *, timeout_s: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout_s
    target = needle.lower()
    while time.monotonic() < deadline:
        st = client.get("/state").json()
        for line in st.get("recent_chat", []):
            if target in str(line).lower():
                return True
        time.sleep(0.5)
    return False


def cmd_say(client: httpx.Client, args: argparse.Namespace) -> dict[str, Any]:
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        wav_path = Path(tf.name)
    try:
        audio_meta = prepare_input_wav(wav_path, text=args.text, wav=args.wav, voice=args.voice)
        before = client.get("/voice_clips", params={"since": 0}).json()
        since_id = int(before.get("latest_id", 0))
        res = client.post(
            "/voice_wav",
            json={
                "wav_path": str(wav_path.resolve()),
                "whispering": bool(args.whisper),
                "mic_mode": args.mic_mode,
            },
        )
        res.raise_for_status()
        clips = wait_for_boga_clips(client, since_id=since_id, timeout_s=args.wait_clip) if args.wait_clip > 0 else []
        state = client.get("/state").json()
        return {
            "audio": audio_meta,
            "inject": res.json(),
            "boga_clips": clips,
            "recent_chat_tail": state.get("recent_chat", [])[-6:],
        }
    finally:
        wav_path.unlink(missing_ok=True)


def cmd_call_say(client: httpx.Client, args: argparse.Namespace) -> dict[str, Any]:
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        wav_path = Path(tf.name)
    try:
        audio_meta = prepare_input_wav(wav_path, text=args.text, wav=args.wav, voice=args.voice)
        before = client.get("/voice_clips", params={"since": 0}).json()
        since_id = int(before.get("latest_id", 0))
        res = client.post("/call_wav", json={"wav_path": str(wav_path.resolve())})
        res.raise_for_status()
        clips = wait_for_boga_clips(client, since_id=since_id, timeout_s=args.wait_clip) if args.wait_clip > 0 else []
        state = client.get("/state").json()
        return {
            "audio": audio_meta,
            "inject": res.json(),
            "boga_clips": clips,
            "recent_chat_tail": state.get("recent_chat", [])[-6:],
        }
    finally:
        wav_path.unlink(missing_ok=True)


def cmd_demo_e2e(client: httpx.Client, args: argparse.Namespace) -> dict[str, Any]:
    report: dict[str, Any] = {"steps": {}}
    client.post("/voice_clips/clear").raise_for_status()
    rec_start = client.post(
        "/record_start",
        json={
            "label": args.label,
            "fps": args.fps,
            "scale": args.scale,
            "max_seconds": args.max_seconds,
            "mux_audio": not args.no_audio,
        },
    ).json()
    report["record_start"] = rec_start
    if not rec_start.get("ok"):
        return report

    try:
        time.sleep(0.8)
        normal_args = argparse.Namespace(
            text="Артур, здорова, как дела, слышишь меня?",
            wav=None,
            whisper=False,
            mic_mode="always",
            wait_clip=35.0,
            voice=args.voice,
        )
        report["steps"]["normal_voice"] = cmd_say(client, normal_args)
        time.sleep(1.0)

        client.post("/key", json={"key": "f7"}).raise_for_status()
        time.sleep(0.8)
        whisper_args = argparse.Namespace(
            text="Артур, шепчу тебе по секрету, ты тут?",
            wav=None,
            whisper=True,
            mic_mode="always",
            wait_clip=35.0,
            voice=args.voice,
        )
        report["steps"]["whisper_dm"] = cmd_say(client, whisper_args)
        time.sleep(1.5)
        client.post("/key", json={"key": "esc"}).raise_for_status()
        time.sleep(0.6)

        client.post("/chat", json={"message": "/boga call"}).raise_for_status()
        call_ready = wait_for_chat_substring(client, "на линии", timeout_s=20.0)
        report["steps"]["call_ready"] = call_ready
        if call_ready:
            time.sleep(1.0)
            call_args = argparse.Namespace(
                text="Алло Артур, проверка звонка, скажи пару слов",
                wav=None,
                wait_clip=35.0,
                voice=args.voice,
            )
            report["steps"]["call_say"] = cmd_call_say(client, call_args)
            time.sleep(1.0)
            client.post("/chat", json={"message": "/boga hangup"}).raise_for_status()
            time.sleep(1.0)
    finally:
        report["record_stop"] = client.post("/record_stop").json()
        report["all_clips"] = client.get("/voice_clips", params={"since": 0}).json()
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="SkufAddon DevBridge voice/video E2E harness")
    parser.add_argument("--bridge-url", default="http://127.0.0.1:8089")
    sub = parser.add_subparsers(dest="command", required=True)

    p_tts = sub.add_parser("tts")
    p_tts.add_argument("--text", required=True)
    p_tts.add_argument("--out", required=True)
    p_tts.add_argument("--voice", choices=["pavel", "irina"], default="pavel")

    p_say = sub.add_parser("say")
    say_src = p_say.add_mutually_exclusive_group(required=True)
    say_src.add_argument("--text")
    say_src.add_argument("--wav")
    p_say.add_argument("--whisper", action="store_true")
    p_say.add_argument("--mic-mode", choices=["wake", "always"], default="always")
    p_say.add_argument("--wait-clip", type=float, default=35.0)
    p_say.add_argument("--voice", choices=["pavel", "irina"], default="pavel")

    p_call = sub.add_parser("call-say")
    call_src = p_call.add_mutually_exclusive_group(required=True)
    call_src.add_argument("--text")
    call_src.add_argument("--wav")
    p_call.add_argument("--wait-clip", type=float, default=35.0)
    p_call.add_argument("--voice", choices=["pavel", "irina"], default="pavel")

    p_clips = sub.add_parser("clips")
    p_clips.add_argument("--since", type=int, default=0)
    p_clips.add_argument("--clear", action="store_true")

    p_rs = sub.add_parser("record-start")
    p_rs.add_argument("--label", default="demo")
    p_rs.add_argument("--fps", type=int, default=30)
    p_rs.add_argument("--scale", type=float, default=1.0)
    p_rs.add_argument("--max-seconds", type=int, default=180)
    p_rs.add_argument("--no-audio", action="store_true")

    sub.add_parser("record-stop")
    sub.add_parser("record-status")

    p_demo = sub.add_parser("demo-e2e")
    p_demo.add_argument("--label", default="voice_video_demo")
    p_demo.add_argument("--fps", type=int, default=30)
    p_demo.add_argument("--scale", type=float, default=1.0)
    p_demo.add_argument("--max-seconds", type=int, default=180)
    p_demo.add_argument("--no-audio", action="store_true")
    p_demo.add_argument("--voice", choices=["pavel", "irina"], default="pavel")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "tts":
        meta = synthesize_wav_16k(args.text, Path(args.out), voice=args.voice)
        meta["wav_info"] = wav_info(Path(args.out))
        print(json.dumps(meta, ensure_ascii=False, indent=2))
        return 0

    with httpx.Client(base_url=args.bridge_url.rstrip("/"), timeout=60.0) as client:
        if args.command == "say":
            out = cmd_say(client, args)
        elif args.command == "call-say":
            out = cmd_call_say(client, args)
        elif args.command == "clips":
            out = (
                client.post("/voice_clips/clear").json()
                if args.clear
                else client.get("/voice_clips", params={"since": args.since}).json()
            )
        elif args.command == "record-start":
            out = client.post(
                "/record_start",
                json={
                    "label": args.label,
                    "fps": args.fps,
                    "scale": args.scale,
                    "max_seconds": args.max_seconds,
                    "mux_audio": not args.no_audio,
                },
            ).json()
        elif args.command == "record-stop":
            out = client.post("/record_stop").json()
        elif args.command == "record-status":
            out = client.get("/record_status").json()
        elif args.command == "demo-e2e":
            out = cmd_demo_e2e(client, args)
        else:
            raise ValueError(args.command)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
