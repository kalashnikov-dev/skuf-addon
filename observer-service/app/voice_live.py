"""Live API voice synthesis for Bog A (24 kHz mono PCM16 streaming via Gemini Live WebSocket).

Primary chain (all Unlimited RPD on Free Tier):
1. gemini-3.8-live
2. gemini-4-live
3. gemini-3.1-flash-live-preview
4. gemini-2.5-flash-native-audio-preview-12-2025

Mood -> voice timbre mapping:
- ugar -> Orus (playful laughing/mocking vibe)
- pot / no_sweat / pohui -> Fenrir (grounded/bro default voice)
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

try:
    from google import genai
    from google.genai import types
except ImportError:  # pragma: no cover - optional runtime dependency fallback
    genai = None  # type: ignore[assignment]
    types = None  # type: ignore[assignment]

from app.foundry import strip_quotes

logger = logging.getLogger("observer.voice_live")

DEFAULT_VOICE_MODELS: tuple[str, ...] = (
    "gemini-3.8-live",
    "gemini-4-live",
    "gemini-3.1-flash-live-preview",
    "gemini-2.5-flash-native-audio-preview-12-2025",
)
VOICE_BY_MOOD: dict[str, str] = {
    "ugar": "Orus",
    "pot": "Fenrir",
    "no_sweat": "Fenrir",
    "pohui": "Fenrir",
}
DEFAULT_VOICE = "Fenrir"
SAMPLE_RATE = 24000
MAX_AUDIO_BYTES = 1_440_000  # 30s of 24 kHz 16-bit mono PCM
MIN_AUDIO_BYTES = 1600  # ~33ms

_SKA_RE = re.compile(r"\bска\b", re.IGNORECASE | re.UNICODE)
_ALLOWED_SPEECH_CHARS_RE = re.compile(r"[^0-9A-Za-zА-Яа-яЁё\s.,!?:\-—]+")
_NEWLINES_RE = re.compile(r"[\r\n]+")
_MULTI_SPACE_RE = re.compile(r"\s{2,}")


def prepare_spoken_text(text: str, max_chars: int = 320) -> str:
    """Normalize Bog A reply text for Russian Gemini Live TTS."""
    if not text:
        return ""
    cleaned = _NEWLINES_RE.sub(", ", text.strip())
    # Avoid literal 'sak' mispronunciation observed on Gemini Live for abbreviated 'ска'.
    cleaned = _SKA_RE.sub("сука", cleaned)
    cleaned = _ALLOWED_SPEECH_CHARS_RE.sub(" ", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip(" ,")
    if len(cleaned) <= max_chars:
        return cleaned
    clipped = cleaned[:max_chars]
    if " " in clipped:
        clipped = clipped.rsplit(" ", 1)[0]
    return clipped.strip(" ,")


class ClauseBuffer:
    """Accumulates streamed staccato LLM deltas and flushes speakable clauses early."""

    _BREAK_CHARS = ("\n", ".", "!", "?")

    def __init__(self, *, min_chars: int = 28, max_chars: int = 120) -> None:
        self.min_chars = max(8, int(min_chars))
        self.max_chars = max(self.min_chars, int(max_chars))
        self._buf: str = ""

    def push(self, delta: str) -> list[str]:
        if not delta:
            return []
        self._buf += delta
        ready: list[str] = []
        while self._buf:
            cut = self._find_cut_index()
            if cut <= 0:
                break
            chunk = self._buf[:cut].strip()
            self._buf = self._buf[cut:].lstrip(" \t\r\n")
            if chunk:
                ready.append(chunk)
        return ready

    def _find_cut_index(self) -> int:
        if len(self._buf) < self.min_chars:
            return 0
        best = -1
        for ch in self._BREAK_CHARS:
            idx = self._buf.find(ch, self.min_chars - 1)
            if idx != -1:
                cand = idx + 1
                if best == -1 or cand < best:
                    best = cand
        if best != -1:
            return best
        if len(self._buf) >= self.max_chars:
            space_idx = self._buf.rfind(" ", self.min_chars, self.max_chars + 1)
            return (space_idx + 1) if space_idx > 0 else self.max_chars
        return 0

    def flush(self) -> str:
        rem = self._buf.strip()
        self._buf = ""
        return rem


def _parse_models(raw: str | None) -> tuple[str, ...]:
    if not raw or not raw.strip():
        return DEFAULT_VOICE_MODELS
    items = tuple(m.strip() for m in raw.split(",") if m.strip())
    return items or DEFAULT_VOICE_MODELS


def _env_bool(raw: str | None, *, default: bool) -> bool:
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(slots=True)
class LiveVoiceResult:
    pcm: bytes = b""
    sample_rate: int = SAMPLE_RATE
    voice: str = DEFAULT_VOICE
    model: str = ""
    latency_ms: int = 0
    ttfa_ms: int = 0
    duration_s: float = 0.0
    error: str | None = None


@dataclass(slots=True)
class PreconnectedLiveSession:
    model: str
    voice: str
    ctx: Any
    session: Any
    connect_ms: int = 0
    closed: bool = False

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            await self.ctx.__aexit__(None, None, None)
        except Exception:
            pass


class LiveVoiceService:
    """Thread/async-safe Gemini streaming HTTP TTS + Live API audio synthesizer with cooldown fallback."""

    def __init__(
        self,
        *,
        api_key: str = "",
        enabled: bool = True,
        models: tuple[str, ...] = DEFAULT_VOICE_MODELS,
        timeout_sec: float = 15.0,
        total_budget_sec: float = 45.0,
        cooldown_sec: float = 60.0,
        client_factory: Callable[[str], Any] | None = None,
    ) -> None:
        self._api_key = strip_quotes(api_key or "")
        self._enabled = bool(enabled)
        self.models = tuple(models) if models else DEFAULT_VOICE_MODELS
        self.timeout_sec = max(0.1, float(timeout_sec))
        self.total_budget_sec = max(self.timeout_sec, float(total_budget_sec))
        self.cooldown_sec = max(5.0, float(cooldown_sec))
        self._client_factory = client_factory or self._default_client_factory

        self._lock = threading.Lock()
        self._cooldown_until: dict[str, float] = {}
        self.total_ok: int = 0
        self.total_errors: int = 0
        self.last_model: str = ""
        self.last_voice: str = ""
        self.last_latency_ms: int = 0
        self.last_ttfa_ms: int = 0
        self.last_duration_s: float = 0.0
        self.last_error: str | None = None

    @staticmethod
    def _default_client_factory(api_key: str) -> Any:
        return genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})

    @classmethod
    def from_env(cls) -> LiveVoiceService:
        api_key = strip_quotes(os.getenv("GEMINI_API_KEY") or "")
        env_enabled = os.getenv("VOICE_ENABLED")
        if env_enabled is not None and env_enabled.strip():
            enabled = _env_bool(env_enabled, default=bool(api_key))
        elif "PYTEST_CURRENT_TEST" in os.environ:
            # Keep unrelated FastAPI tests offline unless VOICE_ENABLED is explicitly opted in.
            enabled = False
        else:
            enabled = bool(api_key)

        models = _parse_models(os.getenv("VOICE_LIVE_MODELS"))
        try:
            timeout_sec = float(strip_quotes(os.getenv("VOICE_TIMEOUT_SECONDS") or "") or "15.0")
        except ValueError:
            timeout_sec = 15.0
        try:
            total_budget_sec = float(strip_quotes(os.getenv("VOICE_TOTAL_BUDGET_SECONDS") or "") or "45.0")
        except ValueError:
            total_budget_sec = 45.0
        try:
            cooldown_sec = float(strip_quotes(os.getenv("VOICE_COOLDOWN_SECONDS") or "") or "60.0")
        except ValueError:
            cooldown_sec = 60.0

        return cls(
            api_key=api_key,
            enabled=enabled,
            models=models,
            timeout_sec=timeout_sec,
            total_budget_sec=total_budget_sec,
            cooldown_sec=cooldown_sec,
        )

    def configured(self) -> bool:
        has_sdk = genai is not None and types is not None
        has_custom_factory = self._client_factory is not self._default_client_factory
        return bool(self._api_key) and (has_sdk or has_custom_factory)

    def is_active(self) -> bool:
        with self._lock:
            return self._enabled and self.configured()

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            self._enabled = bool(enabled)

    @staticmethod
    def voice_for_mood(mood_code: str) -> str:
        code = (mood_code or "").strip().lower()
        return VOICE_BY_MOOD.get(code, DEFAULT_VOICE)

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

    @staticmethod
    def _supports_thinking_level(model: str) -> bool:
        return (model or "").strip().lower().startswith("gemini-4")

    @classmethod
    def _build_live_config(cls, *, model: str, voice: str, mood_label: str) -> Any:
        system_instruction = (
            "Ты диктор озвучки (TTS). Прочитай вслух ДОСЛОВНО ровно ту фразу, которую дал пользователь, "
            "без единого лишнего слова. Не добавляй приветствий, междометий, ответов, продолжений или комментариев "
            f"ни до, ни после фразы. Голос живой разговорный, настроение: {mood_label}. "
            "Если фраза из одного слова — произнеси ровно это одно слово и замолчи."
        )
        kwargs: dict[str, Any] = {
            "response_modalities": [types.Modality.AUDIO],
            "speech_config": types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice)
                )
            ),
            "system_instruction": types.Content(parts=[types.Part(text=system_instruction)]),
            "temperature": 0.0,
        }
        if (
            cls._supports_thinking_level(model)
            and hasattr(types, "ThinkingConfig")
            and hasattr(types, "ThinkingLevel")
        ):
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_level=types.ThinkingLevel.MINIMAL)
        return types.LiveConnectConfig(**kwargs)

    async def synthesize(
        self,
        text: str,
        *,
        mood_code: str = "ugar",
        mood_label: str = "Угар",
        voice_override: str | None = None,
        force: bool = False,
    ) -> LiveVoiceResult:
        if (genai is None or types is None) and self._client_factory is self._default_client_factory:
            return LiveVoiceResult(error="google_genai_not_installed")
        if not self.configured():
            return LiveVoiceResult(error="gemini_not_configured")
        if not force and not self.is_active():
            return LiveVoiceResult(error="voice_disabled")

        spoken = prepare_spoken_text(text)
        if not spoken:
            return LiveVoiceResult(error="empty_text")

        voice = voice_override or self.voice_for_mood(mood_code)
        live_client = self._client_factory(self._api_key)
        last_err = "no_models"
        t0_all = time.perf_counter()
        deadline = t0_all + self.total_budget_sec
        min_remaining = min(1.0, self.timeout_sec * 0.25)

        for model in self._ordered_candidates():
            remaining = deadline - time.perf_counter()
            if remaining < min_remaining:
                last_err = f"{last_err};budget_exhausted"
                logger.warning("LiveVoice total budget %.1fs exhausted before trying %s", self.total_budget_sec, model)
                break
            live_cfg = self._build_live_config(model=model, voice=voice, mood_label=mood_label)
            t0 = time.perf_counter()
            try:
                pcm, ttfa_ms = await asyncio.wait_for(
                    self._fetch_model_pcm(
                        live_client,
                        model=model,
                        cfg=live_cfg,
                        spoken=spoken,
                        chunk_timeout=self.timeout_sec,
                        deadline=deadline,
                    ),
                    timeout=remaining,
                )
                pcm_len = len(pcm) & ~1
                pcm = pcm[:pcm_len]
                if pcm_len < MIN_AUDIO_BYTES:
                    last_err = f"{model}:empty_audio({pcm_len}B)"
                    logger.warning("LiveVoice %s yielded insufficient PCM (%d bytes)", model, pcm_len)
                    self._mark_cooldown(model)
                    continue

                latency_ms = int((time.perf_counter() - t0) * 1000)
                duration_s = round(pcm_len / (SAMPLE_RATE * 2), 2)
                self._clear_cooldown(model)
                with self._lock:
                    self.total_ok += 1
                    self.last_model = model
                    self.last_voice = voice
                    self.last_latency_ms = latency_ms
                    self.last_ttfa_ms = ttfa_ms
                    self.last_duration_s = duration_s
                    self.last_error = None
                return LiveVoiceResult(
                    pcm=pcm,
                    sample_rate=SAMPLE_RATE,
                    voice=voice,
                    model=model,
                    latency_ms=latency_ms,
                    ttfa_ms=ttfa_ms,
                    duration_s=duration_s,
                )
            except Exception as exc:
                last_err = f"{model}:{type(exc).__name__}"
                logger.warning("LiveVoice %s failed (%s): %s", model, type(exc).__name__, exc)
                self._mark_cooldown(model)

        total_ms = int((time.perf_counter() - t0_all) * 1000)
        with self._lock:
            self.total_errors += 1
            self.last_voice = voice
            self.last_latency_ms = total_ms
            self.last_error = last_err
        return LiveVoiceResult(voice=voice, latency_ms=total_ms, error=last_err)

    async def preconnect(
        self,
        *,
        mood_code: str = "ugar",
        mood_label: str = "Угар",
        voice_override: str | None = None,
        timeout_sec: float = 4.0,
    ) -> PreconnectedLiveSession | None:
        """Pre-open the primary Live WS session in parallel with LLM generation to hide handshake latency."""
        if (genai is None or types is None) and self._client_factory is self._default_client_factory:
            return None
        if not self.is_active():
            return None
        candidates = self._ordered_candidates()
        if not candidates:
            return None
        model = candidates[0]
        voice = voice_override or self.voice_for_mood(mood_code)
        live_client = self._client_factory(self._api_key)
        live_cfg = self._build_live_config(model=model, voice=voice, mood_label=mood_label)
        t0 = time.perf_counter()
        ctx = live_client.aio.live.connect(model=model, config=live_cfg)
        try:
            session = await asyncio.wait_for(
                ctx.__aenter__(),
                timeout=max(0.1, min(float(timeout_sec), self.timeout_sec)),
            )
            connect_ms = int((time.perf_counter() - t0) * 1000)
            return PreconnectedLiveSession(
                model=model,
                voice=voice,
                ctx=ctx,
                session=session,
                connect_ms=connect_ms,
            )
        except Exception as exc:
            logger.debug("LiveVoice preconnect %s skipped (%s): %s", model, type(exc).__name__, exc)
            try:
                await ctx.__aexit__(type(exc), exc, exc.__traceback__)
            except Exception:
                pass
            return None

    async def synthesize_stream(
        self,
        text: str,
        *,
        mood_code: str = "ugar",
        mood_label: str = "Угар",
        voice_override: str | None = None,
        force: bool = False,
        preconnected: PreconnectedLiveSession | None = None,
    ) -> AsyncIterator[tuple[bytes, str, str, int]]:
        """Stream 24 kHz mono PCM16 chunks `(piece, model, voice, sample_rate)` with fallback."""
        if (genai is None or types is None) and self._client_factory is self._default_client_factory:
            if preconnected is not None:
                await preconnected.close()
            return
        if not self.configured() or (not force and not self.is_active()):
            if preconnected is not None:
                await preconnected.close()
            return
        spoken = prepare_spoken_text(text)
        if not spoken:
            if preconnected is not None:
                await preconnected.close()
            return

        voice = voice_override or self.voice_for_mood(mood_code)
        t0_all = time.perf_counter()
        deadline = t0_all + self.total_budget_sec
        min_remaining = min(1.0, self.timeout_sec * 0.25)
        last_err = "no_models"
        pre_model: str | None = None

        if preconnected is not None and not preconnected.closed and (voice_override is None or preconnected.voice == voice):
            pre_model = preconnected.model
            t0 = time.perf_counter()
            emitted_bytes = 0
            ttfa_ms = 0
            try:
                remaining = max(0.05, deadline - time.perf_counter())
                async with asyncio.timeout(remaining):
                    async for piece in self._stream_open_session_pcm(
                        preconnected.session,
                        spoken=spoken,
                        chunk_timeout=self.timeout_sec,
                        deadline=deadline,
                    ):
                        if not ttfa_ms:
                            ttfa_ms = int((time.perf_counter() - t0) * 1000)
                        even_len = len(piece) & ~1
                        if even_len:
                            emitted_bytes += even_len
                            yield piece[:even_len], pre_model, preconnected.voice, SAMPLE_RATE
                if emitted_bytes >= MIN_AUDIO_BYTES:
                    latency_ms = int((time.perf_counter() - t0) * 1000)
                    duration_s = round(emitted_bytes / (SAMPLE_RATE * 2), 2)
                    self._clear_cooldown(pre_model)
                    with self._lock:
                        self.total_ok += 1
                        self.last_model = pre_model
                        self.last_voice = preconnected.voice
                        self.last_latency_ms = latency_ms
                        self.last_ttfa_ms = ttfa_ms
                        self.last_duration_s = duration_s
                        self.last_error = None
                    return
                last_err = f"{pre_model}:empty_audio({emitted_bytes}B)"
                logger.warning("Preconnected LiveVoice %s yielded insufficient PCM (%d bytes)", pre_model, emitted_bytes)
                self._mark_cooldown(pre_model)
            except Exception as exc:
                last_err = f"{pre_model}:{type(exc).__name__}"
                logger.warning("Preconnected LiveVoice %s failed (%s): %s", pre_model, type(exc).__name__, exc)
                self._mark_cooldown(pre_model)
                if emitted_bytes > 0:
                    return
            finally:
                await preconnected.close()
        elif preconnected is not None:
            await preconnected.close()

        live_client = self._client_factory(self._api_key)

        for model in self._ordered_candidates():
            if pre_model is not None and model == pre_model:
                continue
            remaining = deadline - time.perf_counter()
            if remaining < min_remaining:
                last_err = f"{last_err};budget_exhausted"
                break

            live_cfg = self._build_live_config(model=model, voice=voice, mood_label=mood_label)
            t0 = time.perf_counter()
            emitted_bytes = 0
            ttfa_ms = 0
            try:
                async with asyncio.timeout(remaining):
                    async for piece in self._iter_live_ws_pcm(
                        live_client,
                        model=model,
                        cfg=live_cfg,
                        spoken=spoken,
                        chunk_timeout=self.timeout_sec,
                        deadline=deadline,
                    ):
                        if not ttfa_ms:
                            ttfa_ms = int((time.perf_counter() - t0) * 1000)
                        even_len = len(piece) & ~1
                        if even_len:
                            emitted_bytes += even_len
                            yield piece[:even_len], model, voice, SAMPLE_RATE

                if emitted_bytes >= MIN_AUDIO_BYTES:
                    latency_ms = int((time.perf_counter() - t0) * 1000)
                    duration_s = round(emitted_bytes / (SAMPLE_RATE * 2), 2)
                    self._clear_cooldown(model)
                    with self._lock:
                        self.total_ok += 1
                        self.last_model = model
                        self.last_voice = voice
                        self.last_latency_ms = latency_ms
                        self.last_ttfa_ms = ttfa_ms
                        self.last_duration_s = duration_s
                        self.last_error = None
                    return
                last_err = f"{model}:empty_audio({emitted_bytes}B)"
                logger.warning("LiveVoice stream %s yielded insufficient PCM (%d bytes)", model, emitted_bytes)
                self._mark_cooldown(model)
            except Exception as exc:
                last_err = f"{model}:{type(exc).__name__}"
                logger.warning("LiveVoice stream %s failed (%s): %s", model, type(exc).__name__, exc)
                self._mark_cooldown(model)
                if emitted_bytes > 0:
                    break

        total_ms = int((time.perf_counter() - t0_all) * 1000)
        with self._lock:
            self.total_errors += 1
            self.last_voice = voice
            self.last_latency_ms = total_ms
            self.last_error = last_err

    @staticmethod
    def _step_timeout(chunk_timeout: float | None, deadline: float | None) -> float | None:
        limits: list[float] = []
        if chunk_timeout is not None:
            limits.append(max(0.05, float(chunk_timeout)))
        if deadline is not None:
            limits.append(max(0.05, deadline - time.perf_counter()))
        return min(limits) if limits else None

    @classmethod
    async def _stream_open_session_pcm(
        cls,
        session: Any,
        *,
        spoken: str,
        chunk_timeout: float | None = None,
        deadline: float | None = None,
    ) -> AsyncIterator[bytes]:
        total_bytes = 0
        ending = "" if spoken and spoken[-1] in ".!?" else "."
        send_coro = session.send_realtime_input(text=f"Произнеси дословно: {spoken}{ending}")
        send_t = cls._step_timeout(chunk_timeout, deadline)
        if send_t is not None:
            await asyncio.wait_for(send_coro, timeout=send_t)
        else:
            await send_coro

        recv_iter = session.receive().__aiter__()
        while True:
            step_t = cls._step_timeout(chunk_timeout, deadline)
            try:
                if step_t is not None:
                    response = await asyncio.wait_for(recv_iter.__anext__(), timeout=step_t)
                else:
                    response = await recv_iter.__anext__()
            except StopAsyncIteration:
                break
            sc = getattr(response, "server_content", None)
            if not sc:
                continue
            model_turn = getattr(sc, "model_turn", None)
            parts = getattr(model_turn, "parts", None) if model_turn else None
            if parts:
                for part in parts:
                    inline_data = getattr(part, "inline_data", None)
                    data = getattr(inline_data, "data", None) if inline_data else None
                    if data:
                        remaining = MAX_AUDIO_BYTES - total_bytes
                        if remaining <= 0:
                            break
                        piece = data[:remaining] if len(data) > remaining else data
                        total_bytes += len(piece)
                        yield piece
            if (
                total_bytes >= MAX_AUDIO_BYTES
                or getattr(sc, "generation_complete", False)
                or getattr(sc, "turn_complete", False)
            ):
                break

    @classmethod
    async def _iter_live_ws_pcm(
        cls,
        client: Any,
        *,
        model: str,
        cfg: Any,
        spoken: str,
        chunk_timeout: float | None = None,
        deadline: float | None = None,
    ) -> AsyncIterator[bytes]:
        ctx = client.aio.live.connect(model=model, config=cfg)
        conn_t = cls._step_timeout(chunk_timeout, deadline)
        if conn_t is not None:
            session = await asyncio.wait_for(ctx.__aenter__(), timeout=conn_t)
        else:
            session = await ctx.__aenter__()
        try:
            async for piece in cls._stream_open_session_pcm(
                session,
                spoken=spoken,
                chunk_timeout=chunk_timeout,
                deadline=deadline,
            ):
                yield piece
        finally:
            await ctx.__aexit__(None, None, None)

    @classmethod
    async def _fetch_model_pcm(
        cls,
        client: Any,
        *,
        model: str,
        cfg: Any,
        spoken: str,
        chunk_timeout: float | None = None,
        deadline: float | None = None,
    ) -> tuple[bytes, int]:
        t0 = time.perf_counter()
        ttfa_ms = 0
        chunks: list[bytes] = []
        async for piece in cls._iter_live_ws_pcm(
            client,
            model=model,
            cfg=cfg,
            spoken=spoken,
            chunk_timeout=chunk_timeout,
            deadline=deadline,
        ):
            if not ttfa_ms:
                ttfa_ms = int((time.perf_counter() - t0) * 1000)
            chunks.append(piece)
        return b"".join(chunks), ttfa_ms

    def snapshot(self) -> dict[str, Any]:
        configured = self.configured()
        with self._lock:
            return {
                "enabled": self._enabled,
                "configured": configured,
                "active": self._enabled and configured,
                "models": list(self.models),
                "default_voice": DEFAULT_VOICE,
                "ugar_voice": VOICE_BY_MOOD["ugar"],
                "timeout_sec": self.timeout_sec,
                "total_budget_sec": self.total_budget_sec,
                "total_ok": self.total_ok,
                "total_errors": self.total_errors,
                "last_model": self.last_model or None,
                "last_voice": self.last_voice or None,
                "last_latency_ms": self.last_latency_ms,
                "last_ttfa_ms": self.last_ttfa_ms,
                "last_duration_s": self.last_duration_s,
                "last_error": self.last_error,
            }
