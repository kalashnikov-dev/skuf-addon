"""Gemini speech-to-text (STT) + wake-word / follow-up gate for Simple Voice Chat input."""

from __future__ import annotations

import base64
import importlib.util
import logging
import os
import re
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import httpx

try:
    from google import genai
except ImportError:  # pragma: no cover - optional runtime dependency fallback
    genai = None  # type: ignore[assignment]

from app.foundry import strip_quotes

logger = logging.getLogger("observer.voice_stt")

INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
GROQ_STT_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
GIGAAM_MODEL_NAME = "ai-sage/GigaAM-v3"
DEFAULT_STT_MODELS: tuple[str, ...] = (
    "gemini-transcribe-1",
    "gemini-3.5-flash-lite",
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
    "алло",
    "алё",
    "привет",
    "здорово",
    "здарова",
    "дарова",
    "короче",
    "слушай",
    "скажи",
    "где",
    "запомни",
    "долбоёб",
    "еблан",
    "додик",
    "квесты",
    "выполнять",
    "JEI",
    "EMI",
    "FTB",
)

WAKE_WORD_RE = re.compile(
    r"\b(?:артур\w*|arthur\w*|artur\w*|бог\s*а|бога|богу|артурчик\w*|артюх\w*)\b",
    re.IGNORECASE | re.UNICODE,
)
_VOICE_ADDRESSED_VISION_RE = re.compile(
    r"(?:бог\s*а|артур\w*|arthur\w*)\b[\s\S]{0,48}\b(?:зацен\w*|посмотр\w*|смотр\w*|глян\w*|оцен\w*|видиш\w*|скрин\w*)"
    r"|\b(?:зацен\w*|посмотр\w*|смотр\w*|глян\w*|оцен\w*|видиш\w*|скрин\w*)[\s\S]{0,48}\b(?:бог\s*а|артур\w*|arthur\w*)",
    re.IGNORECASE | re.UNICODE,
)
_VOICE_ADDRESSED_POINT_RE = re.compile(
    r"(?:бог\s*а|артур\w*|arthur\w*)\b[\s\S]{0,36}\b(?:(?:а\s+)?(?:это\s+(?:ч[её]|что)(?:\s+такое)?|(?:что|ч[её])\s+это(?:\s+такое)?|что\s+передо\s+мной|ч[её]\s+тут))\b",
    re.IGNORECASE | re.UNICODE,
)
_VOICE_DIRECT_VISION_RE = re.compile(
    r"\b(?:зацени|глянь|посмотри|смотри|оцени)\s+"
    r"(?:сюда|на\s+это|базу|цех|постройк\w*|дом|машин\w*|кабел\w*|че\s+тут|что\s+тут|чё\s+тут|че\s+построил|что\s+построил)",
    re.IGNORECASE | re.UNICODE,
)
_VOICE_FOLLOWUP_IMPERATIVE_RE = re.compile(
    r"\b(?:посмотр\w*|смотр\w*|глян\w*|зацен\w*|оцен\w*)\b",
    re.IGNORECASE | re.UNICODE,
)
_VOICE_PAST_VISUAL_RE = re.compile(
    r"(?:\b(?:видел|увидел\w*|был[оаи]?|в\s+последний\s+раз|до\s+этого|только\s+что|какого\s+цвета|цветом)\b)",
    re.IGNORECASE | re.UNICODE,
)


def is_voice_vision_trigger(text: str, *, is_followup: bool = False) -> bool:
    """Return True if a spoken phrase asks Bog A to look at the player's screen."""
    s = (text or "").strip()
    if not s:
        return False
    if _VOICE_ADDRESSED_VISION_RE.search(s) or _VOICE_DIRECT_VISION_RE.search(s):
        return True
    has_past_recall = bool(_VOICE_PAST_VISUAL_RE.search(s))
    if is_followup and _VOICE_FOLLOWUP_IMPERATIVE_RE.search(s) and not has_past_recall:
        return True
    if _VOICE_ADDRESSED_POINT_RE.search(s) and not has_past_recall:
        return True
    return False


_VOICE_VISUAL_SCENE_RE = re.compile(
    r"(?:баз[ауые]|постройк\w*|\bдом\b|\bдом[аеу]\b|\bцех\w*|красив\w*|выгляж\w*|выгляд\w*|скин\w*"
    r"|пейзаж\w*|\bвид\b|интерьер\w*|декор\w*|дизайн\w*|архитектур\w*|скрин\w*|фотк\w*|картинк\w*"
    r"|что\s+на\s+фоне|какого\s+цвета)",
    re.IGNORECASE | re.UNICODE,
)
_VOICE_DATA_QUESTION_RE = re.compile(
    r"(?:слот\w*|хотбар\w*|инвентар\w*|в\s+руке|в\s+руках|от\s+какого\s+лица|первого\s+лица"
    r"|третьего\s+лица|камер\w*|почему\s+.{0,36}?(?:не\s+работ|встал|стоит|молчит)"
    r"|станок|станк\w*|машин\w*|сундук\w*|\bхп\b|здоровь\w*|эффект\w*|биом\w*|координат\w*"
    r"|сколько\s+(?:у\s+меня|тут|вокруг|здесь|рядом)|\bjei\b|\bemi\b|рецепт\w*|крафт\w*"
    r"|что\s+(?:у\s+меня|лежит|там|здесь|тут)|ч[её]\s+лежит)",
    re.IGNORECASE | re.UNICODE,
)


def should_request_voice_screenshot(
    text: str,
    guide_snapshot: dict | None = None,
    *,
    is_followup: bool = False,
) -> bool:
    """Smart-Skip: True only if a vision phrase really needs a JPEG (visual scene / unknown mod GUI).

    Data questions (slots, hotbar, camera, machines, known GUIs, JEI) are answered from fresh telemetry.
    Mirrors Java ServerVisionAssembler.decideVisionMode().
    """
    if not is_voice_vision_trigger(text, is_followup=is_followup):
        return False
    gui = guide_snapshot.get("client_gui") if isinstance(guide_snapshot, dict) else None
    screen_open = bool(isinstance(gui, dict) and gui.get("screen_open"))
    known_gui = bool(isinstance(gui, dict) and gui.get("known_gui"))
    if screen_open and not known_gui:
        return True
    clean = (text or "").strip()
    if _VOICE_VISUAL_SCENE_RE.search(clean):
        return True
    if _VOICE_DATA_QUESTION_RE.search(clean):
        return False
    if screen_open:
        return False
    return True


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
        groq_api_key: str = "",
        gigaam_device: str = "cpu",
        enabled: bool = True,
        models: tuple[str, ...] = DEFAULT_STT_MODELS,
        custom_vocabulary: tuple[str, ...] = DEFAULT_CUSTOM_VOCABULARY,
        timeout_sec: float = 15.0,
        cooldown_sec: float = 60.0,
        client_factory: Callable[[str], Any] | None = None,
        http_client_factory: Callable[[], httpx.Client] | None = None,
        gigaam_transcriber: Callable[[bytes, str], str] | None = None,
    ) -> None:
        self._api_key = strip_quotes(api_key or "")
        self._groq_api_key = strip_quotes(groq_api_key or "")
        dev = (gigaam_device or "cpu").strip().lower()
        self.gigaam_device = dev if dev in {"cpu", "cuda", "auto"} else "cpu"
        self._enabled = bool(enabled)
        self.models = tuple(models) if models else DEFAULT_STT_MODELS
        self.custom_vocabulary = tuple(custom_vocabulary)
        self.timeout_sec = max(1.0, float(timeout_sec))
        self.cooldown_sec = max(5.0, float(cooldown_sec))
        self._client_factory = client_factory or self._default_client_factory
        self._http_client_factory = http_client_factory
        self._gigaam_transcriber = gigaam_transcriber

        self._lock = threading.Lock()
        self._gigaam_lock = threading.Lock()
        self._gigaam_models: dict[str, Any] = {}
        self._http_client: httpx.Client | None = None
        self._cooldown_until: dict[str, float] = {}
        self.total_ok: int = 0
        self.total_errors: int = 0
        self.last_model: str = ""
        self.last_latency_ms: int = 0
        self.last_error: str | None = None

    @staticmethod
    def _default_client_factory(api_key: str) -> Any:
        return genai.Client(api_key=api_key)

    def _get_http_client(self) -> Any:
        if self._http_client_factory is not None:
            return self._http_client_factory()
        with self._lock:
            if self._http_client is None or self._http_client.is_closed:
                self._http_client = httpx.Client(
                    timeout=httpx.Timeout(connect=5.0, read=self.timeout_sec, write=5.0, pool=5.0)
                )
            return self._http_client

    @staticmethod
    def _extract_interaction_text(payload: dict[str, Any]) -> str:
        out_txt = payload.get("output_text")
        if isinstance(out_txt, str) and out_txt.strip():
            return out_txt.strip()
        parts: list[str] = []
        for key in ("outputs", "steps"):
            for item in payload.get(key) or []:
                if not isinstance(item, dict):
                    continue
                if item.get("text"):
                    parts.append(str(item["text"]))
                for chunk in item.get("content") or []:
                    if isinstance(chunk, dict) and chunk.get("text"):
                        parts.append(str(chunk["text"]))
        return " ".join(parts).strip()

    @staticmethod
    def _has_gigaam_deps() -> bool:
        return (
            importlib.util.find_spec("torch") is not None
            and importlib.util.find_spec("transformers") is not None
        )

    @classmethod
    def from_env(cls) -> VoiceSttService:
        api_key = strip_quotes(os.getenv("GEMINI_API_KEY") or "")
        groq_key = strip_quotes(os.getenv("GROQ_API_KEY") or "")
        gigaam_device = strip_quotes(os.getenv("VOICE_GIGAAM_DEVICE") or "") or "cpu"
        models = _parse_models(os.getenv("VOICE_STT_MODELS"))

        has_any_backend = bool(api_key or groq_key) or (
            any(m.lower().startswith("gigaam") for m in models) and cls._has_gigaam_deps()
        )
        env_enabled = os.getenv("VOICE_STT_ENABLED")
        if env_enabled is not None and env_enabled.strip():
            enabled = _env_bool(env_enabled, default=has_any_backend)
        elif "PYTEST_CURRENT_TEST" in os.environ:
            enabled = False
        else:
            enabled = has_any_backend

        try:
            timeout_sec = float(strip_quotes(os.getenv("VOICE_STT_TIMEOUT_SECONDS") or "") or "15.0")
        except ValueError:
            timeout_sec = 15.0

        return cls(
            api_key=api_key,
            groq_api_key=groq_key,
            gigaam_device=gigaam_device,
            enabled=enabled,
            models=models,
            timeout_sec=timeout_sec,
        )

    def _model_is_runnable(self, model: str) -> bool:
        low = (model or "").strip().lower()
        if low.startswith("gigaam"):
            return self._gigaam_transcriber is not None or self._has_gigaam_deps()
        if low.startswith("groq:"):
            return bool(self._groq_api_key)
        if not self._api_key:
            return False
        mid = low.split(":", 1)[1] if low.startswith("gemini:") else low
        if "transcribe" in mid:
            return True
        return genai is not None or (self._client_factory is not self._default_client_factory)

    def configured(self) -> bool:
        return any(self._model_is_runnable(m) for m in self.models)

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

    def _load_gigaam_model(self, revision: str) -> Any:
        with self._gigaam_lock:
            cached = self._gigaam_models.get(revision)
            if cached is not None:
                return cached
            if "pyannote" not in sys.modules:
                sys.modules["pyannote"] = MagicMock()
            if "pyannote.audio" not in sys.modules:
                sys.modules["pyannote.audio"] = MagicMock()

            import torch
            import transformers.modeling_utils
            from transformers import AutoModel

            transformers.modeling_utils.PreTrainedModel.get_init_context = classmethod(lambda cls, *a, **kw: [])
            transformers.modeling_utils.PreTrainedModel._move_missing_keys_from_meta_to_device = (
                lambda *a, **kw: None
            )
            transformers.modeling_utils.PreTrainedModel.all_tied_weights_keys = property(
                lambda self: getattr(self, "_all_tied_weights_keys", {})
            )

            try:
                model = AutoModel.from_pretrained(
                    GIGAAM_MODEL_NAME,
                    revision=revision,
                    trust_remote_code=True,
                    local_files_only=True,
                )
            except OSError:
                logger.info("GigaAM-v3 (%s) not in local cache — downloading once from HuggingFace", revision)
                model = AutoModel.from_pretrained(
                    GIGAAM_MODEL_NAME,
                    revision=revision,
                    trust_remote_code=True,
                    local_files_only=False,
                )
            use_cuda = (
                self.gigaam_device == "cuda" or (self.gigaam_device == "auto" and torch.cuda.is_available())
            ) and torch.cuda.is_available()
            if use_cuda:
                model = model.to("cuda")
            self._gigaam_models[revision] = model
            return model

    def warmup(self) -> list[str]:
        """Preload configured local GigaAM models (zero Hub network calls when cached)."""
        if not self.is_active() or not self._has_gigaam_deps():
            return []
        loaded: list[str] = []
        for spec in self.models:
            if not spec.lower().startswith("gigaam"):
                continue
            revision = (spec.split(":", 1)[1].strip() if ":" in spec else "") or "ctc"
            t0 = time.perf_counter()
            self._load_gigaam_model(revision)
            ms = int((time.perf_counter() - t0) * 1000)
            logger.info("VoiceSTT warmup ready: %s (%dms)", spec, ms)
            loaded.append(spec)
        return loaded

    def _transcribe_gigaam(self, wav_bytes: bytes, spec: str) -> str:
        revision = (spec.split(":", 1)[1].strip() if ":" in spec else "") or "ctc"
        if self._gigaam_transcriber is not None:
            return str(self._gigaam_transcriber(wav_bytes, revision) or "").strip()

        import torch

        model = self._load_gigaam_model(revision)
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                tf.write(wav_bytes)
                tmp_path = Path(tf.name)

            if not (hasattr(model, "model") and isinstance(getattr(model, "model", None), torch.nn.Module)):
                raw_res = model.transcribe(str(tmp_path))
                return str(getattr(raw_res, "text", raw_res) or "").strip()

            asr = model.model
            with torch.inference_mode():
                wav, length = asr.prepare_wav(str(tmp_path))
                encoded, encoded_len = asr.forward(wav, length)
                log_probs = asr.head(encoded)

            blank_id = asr.decoding.blank_id
            vocab = asr.decoding.tokenizer.vocab
            labels = log_probs.argmax(dim=-1)[0]
            skip_mask = labels != blank_id
            if labels.numel() > 1:
                skip_mask[1:] = torch.logical_and(skip_mask[1:], labels[1:] != labels[:-1])
            skip_mask[encoded_len[0] :] = False
            emitted = labels[skip_mask].cpu().tolist()
            return "".join(vocab[lbl] for lbl in emitted).strip()
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)

    def _transcribe_groq(self, wav_bytes: bytes, spec: str) -> str:
        model_id = spec.split(":", 1)[1].strip() or "whisper-large-v3-turbo"
        prompt = ", ".join(self.custom_vocabulary)
        resp = self._get_http_client().post(
            GROQ_STT_URL,
            headers={"Authorization": f"Bearer {self._groq_api_key}"},
            data={
                "model": model_id,
                "language": "ru",
                "prompt": prompt,
                "temperature": "0",
            },
            files={"file": ("clip.wav", wav_bytes, "audio/wav")},
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Groq HTTP {resp.status_code}: {resp.text[:200]}")
        return str((resp.json() or {}).get("text") or "").strip()

    def _transcribe_gemini(
        self,
        wav_b64: str,
        spec: str,
        *,
        client: Any,
        use_custom_client: bool,
    ) -> str:
        model = spec.split(":", 1)[1].strip() if spec.lower().startswith("gemini:") else spec
        audio_part = {"type": "audio", "data": wav_b64, "mime_type": "audio/wav"}
        if "transcribe" in model and not use_custom_client:
            resp = self._get_http_client().post(
                INTERACTIONS_URL,
                headers={"x-goog-api-key": self._api_key, "Content-Type": "application/json"},
                json={
                    "model": model,
                    "input": [audio_part],
                    "generation_config": {
                        "transcription_config": {
                            "language_codes": ["ru-RU"],
                            "custom_vocabulary": list(self.custom_vocabulary),
                        }
                    },
                },
            )
            if resp.status_code != 200:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
            return self._extract_interaction_text(resp.json())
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
            return str(getattr(res, "output_text", "") or "").strip()

        if client is None:
            raise RuntimeError("google_genai_not_installed")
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
            generation_config={"thinking_level": "minimal"},
        )
        return str(getattr(res, "output_text", "") or "").strip()

    def transcribe(self, wav_bytes: bytes) -> SttResult:
        if not wav_bytes:
            return SttResult(error="empty_audio")
        if not self.configured():
            return SttResult(error="stt_not_configured")

        wav_b64 = base64.b64encode(wav_bytes).decode("ascii")
        use_custom_client = self._client_factory is not self._default_client_factory
        client = (
            self._client_factory(self._api_key)
            if (self._api_key and (use_custom_client or genai is not None))
            else None
        )
        t0_all = time.perf_counter()
        last_err = "no_models"

        for model in self._ordered_candidates():
            if not self._model_is_runnable(model):
                last_err = f"{model}:not_configured"
                continue
            t0 = time.perf_counter()
            try:
                low = model.strip().lower()
                if low.startswith("gigaam"):
                    text = self._transcribe_gigaam(wav_bytes, model)
                elif low.startswith("groq:"):
                    text = self._transcribe_groq(wav_bytes, model)
                else:
                    text = self._transcribe_gemini(
                        wav_b64,
                        model,
                        client=client,
                        use_custom_client=use_custom_client,
                    )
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
                "gigaam_device": self.gigaam_device,
                "groq_configured": bool(self._groq_api_key),
                "total_ok": self.total_ok,
                "total_errors": self.total_errors,
                "last_model": self.last_model or None,
                "last_latency_ms": self.last_latency_ms,
                "last_error": self.last_error,
            }
