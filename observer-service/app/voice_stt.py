"""Gemini speech-to-text (STT) + wake-word / follow-up gate for Simple Voice Chat input."""

from __future__ import annotations

import base64
import logging
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

try:
    from google import genai
except ImportError:  # pragma: no cover - optional runtime dependency fallback
    genai = None  # type: ignore[assignment]

from app.foundry import strip_quotes

logger = logging.getLogger("observer.voice_stt")

DEFAULT_STT_MODELS: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-transcribe-1",
    "gemini-3.5-transcribe",
)

DEFAULT_CUSTOM_VOCABULARY: tuple[str, ...] = (
    "Бог А",
    "Артур",
    "скуфит",
    "Арсен",
    "Костян",
    "Егор",
    "Димас",
    "тильт",
    "рапорт",
    "грегтех",
    "дробилка",
    "сундук",
    "кабель",
    "JEI",
    "EMI",
    "FTB",
)

WAKE_WORD_RE = re.compile(
    r"\b(?:артур\w*|arthur\w*|artur\w*|бог\s*а|бога|богу|артурчик\w*|артюх\w*)\b",
    re.IGNORECASE | re.UNICODE,
)


def _parse_models(raw: str | None) -> tuple[str, ...]:
    if not raw or not raw.strip():
        return DEFAULT_STT_MODELS
    items = tuple(m.strip() for m in raw.split(",") if m.strip())
    return items or DEFAULT_STT_MODELS


def _env_bool(raw: str | None, *, default: bool) -> bool:
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(slots=True)
class SttResult:
    text: str = ""
    model: str = ""
    latency_ms: int = 0
    error: str | None = None


def should_trigger_voice_turn(
    transcript: str,
    *,
    mic_mode: str = "wake",
    last_reply_ts: float = 0.0,
    follow_up_sec: float = 15.0,
    now: float | None = None,
) -> tuple[bool, str]:
    """Decide whether a transcribed mic utterance should trigger Bog A."""
    mode = (mic_mode or "wake").strip().lower()
    if mode == "off":
        return False, "mic_off"

    clean = (transcript or "").strip()
    if not clean:
        return False, "empty_transcript"

    if mode == "always":
        return True, "always"

    if WAKE_WORD_RE.search(clean):
        return True, "wake_word"

    ts_now = now if now is not None else time.time()
    if last_reply_ts > 0 and (ts_now - last_reply_ts) <= max(0.0, float(follow_up_sec)):
        return True, "follow_up"

    return False, "no_wake_word"


class VoiceSttService:
    """Speech-to-text transcriber using Gemini Interactions API with per-model cooldown fallback."""

    def __init__(
        self,
        *,
        api_key: str = "",
        enabled: bool = True,
        models: tuple[str, ...] = DEFAULT_STT_MODELS,
        custom_vocabulary: tuple[str, ...] = DEFAULT_CUSTOM_VOCABULARY,
        timeout_sec: float = 15.0,
        cooldown_sec: float = 60.0,
        client_factory: Callable[[str], Any] | None = None,
    ) -> None:
        self._api_key = strip_quotes(api_key or "")
        self._enabled = bool(enabled)
        self.models = tuple(models) if models else DEFAULT_STT_MODELS
        self.custom_vocabulary = tuple(custom_vocabulary)
        self.timeout_sec = max(1.0, float(timeout_sec))
        self.cooldown_sec = max(5.0, float(cooldown_sec))
        self._client_factory = client_factory or self._default_client_factory

        self._lock = threading.Lock()
        self._cooldown_until: dict[str, float] = {}
        self.total_ok: int = 0
        self.total_errors: int = 0
        self.last_model: str = ""
        self.last_latency_ms: int = 0
        self.last_error: str | None = None

    @staticmethod
    def _default_client_factory(api_key: str) -> Any:
        return genai.Client(api_key=api_key)

    @classmethod
    def from_env(cls) -> VoiceSttService:
        api_key = strip_quotes(os.getenv("GEMINI_API_KEY") or "")
        env_enabled = os.getenv("VOICE_STT_ENABLED")
        if env_enabled is not None and env_enabled.strip():
            enabled = _env_bool(env_enabled, default=bool(api_key))
        elif "PYTEST_CURRENT_TEST" in os.environ:
            enabled = False
        else:
            enabled = bool(api_key)

        models = _parse_models(os.getenv("VOICE_STT_MODELS"))
        try:
            timeout_sec = float(strip_quotes(os.getenv("VOICE_STT_TIMEOUT_SECONDS") or "") or "15.0")
        except ValueError:
            timeout_sec = 15.0

        return cls(
            api_key=api_key,
            enabled=enabled,
            models=models,
            timeout_sec=timeout_sec,
        )

    def configured(self) -> bool:
        has_sdk = genai is not None
        has_custom = self._client_factory is not self._default_client_factory
        return bool(self._api_key) and (has_sdk or has_custom)

    def is_active(self) -> bool:
        with self._lock:
            return self._enabled and self.configured()

    def _ordered_candidates(self) -> list[str]:
        now = time.monotonic()
        with self._lock:
            ready: list[str] = []
            cooled: list[str] = []
            for m in self.models:
                if self._cooldown_until.get(m, 0.0) > now:
                    cooled.append(m)
                else:
                    ready.append(m)
            return ready + cooled

    def _mark_cooldown(self, model: str) -> None:
        with self._lock:
            self._cooldown_until[model] = time.monotonic() + self.cooldown_sec

    def _clear_cooldown(self, model: str) -> None:
        with self._lock:
            self._cooldown_until.pop(model, None)

    def transcribe(self, wav_bytes: bytes) -> SttResult:
        if not wav_bytes:
            return SttResult(error="empty_audio")
        if genai is None and self._client_factory is self._default_client_factory:
            return SttResult(error="google_genai_not_installed")
        if not self.configured():
            return SttResult(error="gemini_not_configured")

        wav_b64 = base64.b64encode(wav_bytes).decode("ascii")
        client = self._client_factory(self._api_key)
        t0_all = time.perf_counter()
        last_err = "no_models"

        for model in self._ordered_candidates():
            t0 = time.perf_counter()
            try:
                audio_part = {"type": "audio", "data": wav_b64, "mime_type": "audio/wav"}
                if "transcribe" in model:
                    res = client.interactions.create(
                        model=model,
                        input=[audio_part],
                        generation_config={
                            "transcription_config": {
                                "language_codes": ["ru-RU"],
                                "custom_vocabulary": list(self.custom_vocabulary),
                            }
                        },
                    )
                else:
                    vocab = ", ".join(self.custom_vocabulary)
                    res = client.interactions.create(
                        model=model,
                        input=[
                            {
                                "type": "text",
                                "text": (
                                    "Расшифруй голосовое сообщение игрока Minecraft СТРОГО НА РУССКОМ ЯЗЫКЕ кириллицей "
                                    "(никогда не переводи и не пиши на английском или польском!). "
                                    f"Частые слова и имена: {vocab}. "
                                    "Если в аудио только шум или тишина — верни пустую строку. Без комментариев."
                                ),
                            },
                            audio_part,
                        ],
                    )
                text = str(getattr(res, "output_text", "") or "").strip()
                latency_ms = int((time.perf_counter() - t0) * 1000)
                self._clear_cooldown(model)
                with self._lock:
                    self.total_ok += 1
                    self.last_model = model
                    self.last_latency_ms = latency_ms
                    self.last_error = None
                return SttResult(text=text, model=model, latency_ms=latency_ms)
            except Exception as exc:
                last_err = f"{model}:{type(exc).__name__}"
                logger.warning("VoiceSTT %s failed (%s): %s", model, type(exc).__name__, exc)
                self._mark_cooldown(model)

        total_ms = int((time.perf_counter() - t0_all) * 1000)
        with self._lock:
            self.total_errors += 1
            self.last_latency_ms = total_ms
            self.last_error = last_err
        return SttResult(latency_ms=total_ms, error=last_err)

    def snapshot(self) -> dict[str, Any]:
        configured = self.configured()
        with self._lock:
            return {
                "enabled": self._enabled,
                "configured": configured,
                "active": self._enabled and configured,
                "models": list(self.models),
                "total_ok": self.total_ok,
                "total_errors": self.total_errors,
                "last_model": self.last_model or None,
                "last_latency_ms": self.last_latency_ms,
                "last_error": self.last_error,
            }
