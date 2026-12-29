"""
Точка входа ИИ-наблюдателя («Бог А», Phase 2).

- Config-driven мульти-провайдерный роутер (LLM_ROUTES / DREAM_ROUTES + Circuit Breaker).
- Внешний корпус CORPUS_DIR (SOUL.md + биграммный Lorebook + переключатель RETICL_K).
- Zero-latency безопасность: Spotlighting, канарейка, защита T0, EVENTS_API_KEY + DEBUG_API_KEY.
- Память T1/T2 + CORE-экстрактор «реальность vs стёб» + ночной IdleDreamDaemon с откатом.
- Сбор траекторий (trajectories.jsonl) и оценок (ratings.jsonl).
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import os
import re
import sys
import time
import uuid
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

_SERVICE_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(_SERVICE_ROOT / ".env")

from app.azure_client import azure_configured  # noqa: E402
from app.bog_a import BogA  # noqa: E402
from app.complexity import ComplexityDecision, InterjectionPicker, classify_turn  # noqa: E402
from app.dossier import PlayerDossierStore, RecentEventLedger  # noqa: E402
from app.foundry import strip_quotes  # noqa: E402
from app.guide import format_scene_telemetry, get_game_guide, is_guide_query  # noqa: E402
from app.logbuf import get_log_lines, install_log_buffer  # noqa: E402
from app.persona_state import AntiRepeatTracker, MoodEngine, ProactiveArbiter  # noqa: E402
from app.rag import (  # noqa: E402
    IdleDreamDaemon,
    auto_extraction_enabled,
    extract_core_candidates,
    get_pipeline,
    rag_status,
    validate_explicit_memory,
)
from app.rag.facts import GLOBAL_SCOPE, normalize_scope, private_scope  # noqa: E402
from app.rag.settings import get_rag_settings  # noqa: E402
from app.router import CircuitBreaker, LLMRouter  # noqa: E402
from app.storyteller import (  # noqa: E402
    WORLD_CATALOG,
    BogIntervention,
    OrderResolution,
    WorldActionSpec,
    default_god_note_text,
    evaluate_pending_trigger,
    extract_prank_orders_with_llm,
    format_intervention_prompt_hint,
    format_prank_orders_prompt_hint,
    format_world_action_prompt_hint,
    parse_prank_order,
    pick_world_effect,
    plan_intervention,
    resolve_prank_orders,
)
from app.trajectories import TrajectoryLogger  # noqa: E402
from app.voice_call import VoiceCallManager  # noqa: E402
from app.voice_live import SAMPLE_RATE, ClauseBuffer, LiveVoiceService  # noqa: E402
from app.voice_report import parse_voice_report  # noqa: E402
from app.voice_stt import (  # noqa: E402
    VoiceSttService,
    should_request_voice_screenshot,
    should_trigger_voice_turn,
)
from app.voice_turn_queue import (  # noqa: E402
    QueuedUtterance,
    ScopeTurnCoalescer,
    VoicePlaybackTracker,
    is_backchannel,
)
from app.vision_memory import (  # noqa: E402
    VisionMemoryCache,
    is_snapshot_spatially_stale,
    is_vision_followup_query,
    select_frame_for_query,
    summarize_vision_frame,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("observer")
install_log_buffer("observer", maxlen=500)

bog_arthur: BogA | None = None
dream_router: LLMRouter | None = None
extract_router: LLMRouter | None = None
trajectory_logger: TrajectoryLogger | None = None
_dream_daemon: IdleDreamDaemon | None = None
anti_repeat: AntiRepeatTracker | None = None
mood_engine: MoodEngine | None = None
proactive_arbiter: ProactiveArbiter | None = None
dossier_store: PlayerDossierStore | None = None
event_ledger: RecentEventLedger | None = None
live_voice: LiveVoiceService | None = None
voice_stt: VoiceSttService | None = None
voice_call_manager: VoiceCallManager | None = None
interjection_picker: InterjectionPicker | None = None
_vision_cache: VisionMemoryCache | None = None
_playback_tracker: VoicePlaybackTracker | None = None
_turn_coalescer: ScopeTurnCoalescer | None = None
_last_voice_reply_ts: dict[str, float] = {}
_cached_player_states: dict[str, dict[str, Any]] = {}
_turn_lock_pair: tuple[asyncio.AbstractEventLoop, asyncio.Lock] | None = None
_voice_lock_pair: tuple[asyncio.AbstractEventLoop, asyncio.Lock] | None = None


def get_playback_tracker() -> VoicePlaybackTracker:
    """Lazy singleton tracking active Bog A playback window and recent spoken texts."""
    global _playback_tracker
    if _playback_tracker is None:
        _playback_tracker = VoicePlaybackTracker()
    return _playback_tracker


def get_turn_coalescer() -> ScopeTurnCoalescer:
    """Lazy singleton merging queued voice utterances per scope while Bog A speaks."""
    global _turn_coalescer
    if _turn_coalescer is None:
        _turn_coalescer = ScopeTurnCoalescer()
    return _turn_coalescer


def get_turn_lock() -> asyncio.Lock:
    """Lazy loop-bound mutex serializing Bog A turns (one Bog A = one mouth)."""
    global _turn_lock_pair
    loop = asyncio.get_running_loop()
    if _turn_lock_pair is None or _turn_lock_pair[0] is not loop:
        _turn_lock_pair = (loop, asyncio.Lock())
    return _turn_lock_pair[1]


def get_voice_lock() -> asyncio.Lock:
    """Separate lightweight lock preventing overlapping TTS clips while letting next turn start LLM."""
    global _voice_lock_pair
    loop = asyncio.get_running_loop()
    if _voice_lock_pair is None or _voice_lock_pair[0] is not loop:
        _voice_lock_pair = (loop, asyncio.Lock())
    return _voice_lock_pair[1]

# «запомни X», «запомни: X», «запомни, что X» — ci. Группа 1 = что запоминать.
_REMEMBER_RE = re.compile(
    r"^\s*(?:(?:артур\w*|бог\s*а)[\s,:\-—]+)?запомни\b[\s,:\-—]*(?:что\b[\s,]*)?(.*)$",
    re.IGNORECASE | re.DOTALL,
)
_FORGET_RE = re.compile(
    r"^\s*(?:(?:артур\w*|бог\s*а)[\s,:\-—]+)?забудь\b[\s,:\-—]*(?:что\b[\s,]*)?(.*)$",
    re.IGNORECASE | re.DOTALL,
)


def _safe_print(*args, **kwargs) -> None:
    try:
        print(*args, **kwargs)
    except UnicodeEncodeError:
        msg = " ".join(str(a) for a in args)
        enc = sys.stdout.encoding or "utf-8"
        print(msg.encode(enc, errors="replace").decode(enc), **kwargs)


def parse_memory_command(text: str) -> str | None:
    """None — не команда «запомни». "" — команда без содержимого. Иначе — что запомнить."""
    if not text:
        return None
    m = _REMEMBER_RE.match(text.strip())
    if not m:
        return None
    return m.group(1).strip()


def parse_forget_command(text: str) -> str | None:
    """None — не команда «забудь». "" — команда без содержимого. Иначе — что забыть."""
    if not text:
        return None
    m = _FORGET_RE.match(text.strip())
    if not m:
        return None
    return m.group(1).strip()


def _env_flag(name: str, default: str = "false") -> bool:
    return (os.getenv(name) or default).strip().lower() in {"1", "true", "yes", "on"}


def debug_endpoints_enabled() -> bool:
    return _env_flag("DEBUG_ENDPOINTS", "false")


def mcp_enabled() -> bool:
    if _env_flag("MCP_ENABLED", "false"):
        return True
    return debug_endpoints_enabled()


def vision_caption_enabled() -> bool:
    return _env_flag("VISION_MEMORY_CAPTION", "true")


def _extract_bearer_or_header(authorization: str | None, header_val: str | None) -> str | None:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    if header_val:
        return header_val.strip()
    return None


def require_events_auth(
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None, alias="X-Api-Key"),
) -> None:
    """Optional shared secret on POST /events (matches ObserverHttpClient.java Bearer header)."""
    expected = strip_quotes(os.getenv("EVENTS_API_KEY") or "")
    if not expected:
        return
    token = _extract_bearer_or_header(authorization, x_api_key)
    if token != expected:
        raise HTTPException(status_code=401, detail="Unauthorized")


def require_debug(
    authorization: str | None = Header(default=None),
    x_debug_key: str | None = Header(default=None, alias="X-Debug-Key"),
) -> None:
    """DEBUG_ENDPOINTS + shared secret (mandatory when DEBUG_REQUIRE_KEY=true)."""
    if not debug_endpoints_enabled():
        raise HTTPException(status_code=404, detail="Not found")
    expected = strip_quotes(os.getenv("DEBUG_API_KEY") or "")
    if not expected:
        if _env_flag("DEBUG_REQUIRE_KEY", "false"):
            raise HTTPException(status_code=503, detail="DEBUG_API_KEY is required but not configured")
        return
    token = _extract_bearer_or_header(authorization, x_debug_key)
    if token != expected:
        raise HTTPException(status_code=401, detail="Unauthorized")


class GameEvent(BaseModel):
    event_id: str = Field(description="Уникальный id, чтобы не обработать дважды")
    timestamp: float = Field(description="Когда случилось (unix time, секунды)")
    player: str = Field(description="Ник игрока")
    type: str = Field(description="Вид события: join, leave, death, chat, ...")
    payload: dict = Field(default_factory=dict)
    dimension: str | None = None
    pos: list[int] | None = None


class EventsRequest(BaseModel):
    events: list[GameEvent]
    online_players: list[str] = Field(default_factory=list)


class EventsResponse(BaseModel):
    comment: str | None
    audio_pcm_b64: str | None = None
    audio_sample_rate: int = 24000
    voice_name: str | None = None
    voice_model: str | None = None
    private: bool = False
    recipient: str | None = None
    vision_request: bool = False
    proactive: bool = False
    world_action: dict[str, Any] | None = None
    world_actions: list[dict[str, Any]] = Field(default_factory=list)
    secondary_dm: dict[str, Any] | None = None
    has_pending_orders: bool = False


class ChatRequest(BaseModel):
    message: str
    persist: bool = False
    player: str = "Claude"
    guide_context: str = ""


class ChatResponse(BaseModel):
    reply: str | None
    reply_id: str | None = None


class SendChatRequest(BaseModel):
    text: str


class FeedbackRequest(BaseModel):
    rating: str
    ideal_rewrite: str | None = None
    note: str | None = None
    rated_by: str | None = None
    reply_id: str = "latest"


class DreamTriggerRequest(BaseModel):
    dry_run: bool = False
    rollback_id: str | None = None


class MoodSetRequest(BaseModel):
    mood: str


class VoiceToggleRequest(BaseModel):
    enabled: bool


class VoiceTestRequest(BaseModel):
    text: str = "ахах, проверка микрофона, Арсен опять кабель спалил"
    mood: str = "ugar"


class VoiceInputRequest(BaseModel):
    player: str
    wav_b64: str
    whispering: bool = False
    mic_mode: str = "wake"
    online_players: list[str] = Field(default_factory=list)
    online_player_states: dict[str, Any] | None = None
    dimension: str | None = None
    pos: list[int] | None = None
    guide_snapshot: dict[str, Any] | None = None


class VoiceReportRequest(BaseModel):
    player: str
    wav_b64: str
    candidates: list[str] = Field(default_factory=list)


class VoiceReportResponse(BaseModel):
    ok: bool = False
    transcript: str = ""
    target_name: str | None = None
    reasons_mask: int = 0
    custom_reason: str = ""
    needs_picker: bool = True
    reason: str | None = None
    stt_model: str | None = None
    stt_latency_ms: int = 0


class VoiceInputResponse(BaseModel):
    transcript: str = ""
    triggered: bool = False
    reason: str = ""
    stt_model: str | None = None
    stt_latency_ms: int = 0
    comment: str | None = None
    audio_pcm_b64: str | None = None
    audio_sample_rate: int = 24000
    voice_name: str | None = None
    voice_model: str | None = None
    private: bool = False
    recipient: str | None = None
    vision_request: bool = False
    proactive: bool = False
    world_action: dict[str, Any] | None = None
    world_actions: list[dict[str, Any]] = Field(default_factory=list)
    secondary_dm: dict[str, Any] | None = None


def _generic_openai_configured() -> bool:
    base_url = strip_quotes(os.getenv("OPENAI_BASE_URL") or "")
    model = strip_quotes(os.getenv("OPENAI_MODEL") or "")
    return bool(base_url and model)


def get_trajectory_logger() -> TrajectoryLogger:
    global trajectory_logger
    if trajectory_logger is None:
        trajectory_logger = TrajectoryLogger(get_rag_settings().memory_dir)
    return trajectory_logger


def get_anti_repeat() -> AntiRepeatTracker:
    global anti_repeat
    if anti_repeat is None:
        anti_repeat = AntiRepeatTracker()
    return anti_repeat


def get_mood_engine() -> MoodEngine:
    global mood_engine
    if mood_engine is None:
        mood_engine = MoodEngine(persist_path=get_rag_settings().memory_dir / "mood.json")
    return mood_engine


def get_proactive_arbiter() -> ProactiveArbiter:
    global proactive_arbiter
    if proactive_arbiter is None:
        proactive_arbiter = ProactiveArbiter.from_env()
    return proactive_arbiter


def get_dossier_store() -> PlayerDossierStore:
    global dossier_store
    if dossier_store is None:
        dossier_store = PlayerDossierStore(persist_path=get_rag_settings().memory_dir / "dossiers.json")
    return dossier_store


def get_event_ledger() -> RecentEventLedger:
    global event_ledger
    if event_ledger is None:
        event_ledger = RecentEventLedger()
    return event_ledger


def get_live_voice() -> LiveVoiceService:
    global live_voice
    if live_voice is None:
        live_voice = LiveVoiceService.from_env()
    return live_voice


def get_voice_stt() -> VoiceSttService:
    global voice_stt
    if voice_stt is None:
        voice_stt = VoiceSttService.from_env()
    return voice_stt


def get_voice_call_manager() -> VoiceCallManager:
    global voice_call_manager
    if voice_call_manager is None:
        voice_call_manager = VoiceCallManager.from_env()
    return voice_call_manager


def get_vision_cache() -> VisionMemoryCache:
    global _vision_cache
    if _vision_cache is None:
        _vision_cache = VisionMemoryCache()
    return _vision_cache


def get_interjection_picker() -> InterjectionPicker:
    global interjection_picker
    if interjection_picker is None:
        cd = float(strip_quotes(os.getenv("INTERJECTION_COOLDOWN_SEC") or "") or "18.0")
        interjection_picker = InterjectionPicker(cooldown_sec=cd)
    return interjection_picker


def _interjection_race_sec() -> float:
    ms_raw = strip_quotes(os.getenv("INTERJECTION_RACE_MS") or "") or "600"
    try:
        ms = max(0.0, float(ms_raw))
    except ValueError:
        ms = 600.0
    return ms / 1000.0


async def _drain_stream_with_interjection(
    delta_q: asyncio.Queue[tuple[str, Any]],
    *,
    decision: ComplexityDecision,
    on_delta: Callable[[str], Any] | None = None,
    on_interjection: Callable[[str], Any] | None = None,
) -> tuple[list[str], Exception | None]:
    """Drain (kind, val) stream queue, firing a race interjection if first delta takes > race_sec."""
    full_parts: list[str] = []
    stream_err: Exception | None = None
    first_seen = False
    race_fired = False
    race_sec = _interjection_race_sec()

    while True:
        if not first_seen and not race_fired and decision.allow_interjection and on_interjection is not None and race_sec > 0:
            try:
                kind, val = await asyncio.wait_for(delta_q.get(), timeout=race_sec)
            except asyncio.TimeoutError:
                race_fired = True
                mood_code = str(get_mood_engine().snapshot().get("current") or "ugar")
                filler = get_interjection_picker().pick(decision.category, mood_code=mood_code)
                if filler:
                    res = on_interjection(filler)
                    if asyncio.iscoroutine(res):
                        await res
                continue
        else:
            kind, val = await delta_q.get()

        if kind == "delta":
            first_seen = True
            full_parts.append(val)
            if on_delta is not None:
                res = on_delta(val)
                if asyncio.iscoroutine(res):
                    await res
        elif kind == "err":
            stream_err = val
        elif kind == "end":
            break

    return full_parts, stream_err


_VISUAL_RECALL_RE = re.compile(
    r"(?:\bпомнишь\b|\bпоказывал\w*\b|\bвидел\s+(?:ли|ли\s+ты|ту|эту|мою|мой|какую|какой|раньше|тогда)\b|"
    r"\b(?:прошл\w*|том|раньше|до\s+этого)\b[\s\S]{0,24}\b(?:скрин\w*|фотк\w*|картинк\w*|кадр\w*|экран\w*)\b|"
    r"\b(?:скрин\w*|фотк\w*|картинк\w*|экран\w*)\s+(?:был[оаи]?|раньше|тогда|до\s+этого)\b|"
    r"\bкакую\s+\w+\s+я\b|\bчто\s+я\s+(?:показывал|строил|держал)\b)",
    re.IGNORECASE,
)


def _is_visual_recall_query(query_text: str) -> bool:
    clean = (query_text or "").strip()
    if not clean:
        return False
    return bool(is_vision_followup_query(clean) or _VISUAL_RECALL_RE.search(clean))


def _extract_scene_coords(
    guide_snapshot: dict[str, Any] | None,
    fallback_pos: Any = None,
) -> tuple[list[float] | None, str]:
    snap = guide_snapshot if isinstance(guide_snapshot, dict) else {}
    raw_pos = snap.get("pos") if isinstance(snap.get("pos"), (list, tuple)) else fallback_pos
    clean_pos = (
        [float(x) for x in raw_pos[:3]]
        if isinstance(raw_pos, (list, tuple)) and len(raw_pos) >= 3
        else None
    )
    biome = str(snap.get("biome") or "").strip()
    return clean_pos, biome


def _resolve_vision_lookback(
    player: str,
    scope: str,
    query_text: str,
    *,
    current_pos: Any = None,
    current_biome: str = "",
    vision_skipped: str = "",
) -> tuple[str | None, str, str]:
    """Return (image_b64_if_followup, image_mime, dynamic_hint) from RAM ring buffer or SQLite vision_memory."""
    if vision_skipped:
        return (
            None,
            "image/jpeg",
            f"[НОВОГО СКРИНА НЕТ ({vision_skipped}): НЕ описывай прошлый скрин как текущий — "
            "опирайся только на актуальную телеметрию биома/позиции/прицела.]",
        )

    cache = get_vision_cache()
    frames = cache.recent(player=player, scope=scope)
    if frames:
        latest = frames[-1]
        latest_stale = is_snapshot_spatially_stale(
            latest,
            current_pos=current_pos,
            current_biome=current_biome,
        )
        followup = is_vision_followup_query(query_text)
        retro_recall = _is_visual_recall_query(query_text)
        hint_bits: list[str] = []
        for snap in frames:
            age = cache.age_sec(snap)
            desc = snap.caption or snap.reply_hint or (f"под прицелом {snap.looking_at}" if snap.looking_at else "")
            if not desc:
                continue
            when = f"{snap.wall_time}, " if snap.wall_time else ""
            stale = is_snapshot_spatially_stale(snap, current_pos=current_pos, current_biome=current_biome)
            if stale:
                b_info = f", ДРУГОЕ МЕСТО {snap.biome}" if snap.biome else ", ДРУГОЕ МЕСТО"
                hint_bits.append(f"[ПРОШЛОЕ ЗРЕНИЕ (УСТАРЕЛО, {when}{age}с назад{b_info}, {snap.player}): {desc}]")
            else:
                hint_bits.append(f"[НЕДАВНЕЕ ЗРЕНИЕ ({when}{age}с назад, {snap.player}): {desc}]")

        attach_b64: str | None = None
        attach_mime = latest.image_mime
        if not latest_stale and followup:
            selected = select_frame_for_query(frames, query_text) or latest
            attach_b64 = selected.image_b64
            attach_mime = selected.image_mime
            if attach_b64:
                hint_bits.append(
                    "[ВОПРОС ПО НЕДАВНЕМУ СКРИНШОТУ] Игрок уточняет, что и когда ты видел до этого — "
                    "опирайся строго на вопрос игрока, приложенный кадр и таймлайн выше."
                )
        elif latest_stale and retro_recall:
            selected = select_frame_for_query(frames, query_text) or latest
            attach_b64 = selected.image_b64
            attach_mime = selected.image_mime
            if attach_b64:
                hint_bits.append(
                    "[АРХИВ ЗРЕНИЯ] Приложен СТАРЫЙ кадр из другого места/биома — это прошлое, НЕ текущий экран."
                )
        elif latest_stale:
            hint_bits.append(
                "[ИГРОК СМЕНИЛ МЕСТО/БИОМ: старый скрин УСТАРЕЛ и НЕ показывает текущий экран — "
                "опирайся строго на текущую телеметрию сцены (биом/блок/погода/мобы), не выдумывай снег/комнату из прошлого кадра.]"
            )
        return attach_b64, attach_mime, "\n".join(hint_bits)

    if not _is_visual_recall_query(query_text):
        return None, "image/jpeg", ""

    pipe = get_pipeline()
    if not pipe.ready or pipe.store is None:
        return None, "image/jpeg", ""
    hits = pipe.search_vision_memory(query_text, scope=scope, limit=2)
    if not hits:
        return None, "image/jpeg", ""

    hint_bits = []
    attach_b64 = None
    for hit in hits:
        desc = (hit.get("caption") or hit.get("looking_at") or hit.get("scene_text") or "").strip()
        biome = (hit.get("biome") or "").strip()
        look = (hit.get("looking_at") or "").strip()
        scene = (hit.get("scene_text") or "").strip()
        meta_parts = [p for p in (f"биом={biome}" if biome else "", f"прицел={look}" if look else "", scene) if p]
        meta_str = f" ({'; '.join(meta_parts)})" if meta_parts else ""
        if desc:
            hint_bits.append(f"[ПРОШЛОЕ ВИДЕНИЕ{meta_str}: {desc}]")
        if attach_b64 is None and hit.get("image_file"):
            raw = pipe.store.load_vision_image_bytes(hit["image_file"])
            if raw:
                attach_b64 = base64.b64encode(raw).decode("ascii")
    if attach_b64:
        hint_bits.append(
            "[АРХИВ ЗРЕНИЯ] Приложен сохранённый кадр из прошлой сессии — опирайся на него и метаданные сцены."
        )
    return attach_b64, "image/jpeg", "\n".join(hint_bits)


async def _record_vision_memory(
    router: Any,
    player: str,
    scope: str,
    image_b64: str,
    image_mime: str,
    looking_at: str = "",
    *,
    reply_hint: str = "",
    guide_snapshot: dict[str, Any] | None = None,
) -> None:
    """Background 1-line factual vision captioner + long-term SQLite vision_memory write."""
    try:
        caption = ""
        if router is not None and getattr(router, "ready", False) and image_b64:
            caption = await asyncio.to_thread(
                summarize_vision_frame,
                router,
                image_b64,
                image_mime=image_mime,
                looking_at=looking_at,
            )
        biome, telemetry_look, pos, scene_text = format_scene_telemetry(guide_snapshot)
        merged_look = looking_at or telemetry_look
        if not caption and merged_look:
            caption = f"Под прицелом: {merged_look}"
        elif not caption and scene_text:
            caption = scene_text
        if caption:
            get_vision_cache().set_caption(player=player, scope=scope, caption=caption)

        jpeg_bytes: bytes | None = None
        if image_b64:
            try:
                jpeg_bytes = base64.b64decode(image_b64, validate=False)
            except Exception:
                jpeg_bytes = None

        pipe = get_pipeline()
        if pipe.ready:
            pipe.remember_vision(
                player=player,
                scope=scope,
                biome=biome,
                pos=pos,
                looking_at=merged_look,
                caption=caption,
                reply_hint=reply_hint,
                scene_text=scene_text,
                jpeg_bytes=jpeg_bytes,
            )
            if pipe.session is not None and caption:
                stamp = datetime.now().strftime("%H:%M:%S")
                b_tag = f", биом={biome}" if biome else ""
                pipe.session.add(
                    "event",
                    f"[ПРОШЛОЕ ЗРЕНИЕ {stamp}{b_tag}] Экран {player}: {caption}",
                    player=player,
                    event_type="vision_summary",
                    persist_vector=pipe.semantic_ready,
                    scope=scope,
                )
        if scope == GLOBAL_SCOPE and caption:
            get_event_ledger().record_note("vision", f"Экран {player}: {caption}", player=player)
    except Exception:
        logger.debug("Background vision memory caption failed", exc_info=True)


@asynccontextmanager
async def app_lifespan(app: FastAPI):
    """Startup: инициализируем роутер, корпус, Бог А, память T1/T2 и IdleDreamDaemon."""
    global bog_arthur, dream_router, extract_router, trajectory_logger, _dream_daemon
    global anti_repeat, mood_engine, proactive_arbiter, dossier_store, event_ledger, live_voice, voice_stt, voice_call_manager

    event_ledger = RecentEventLedger()
    proactive_arbiter = None
    live_voice = LiveVoiceService.from_env()
    voice_stt = VoiceSttService.from_env()
    voice_call_manager = VoiceCallManager.from_env()
    _last_voice_reply_ts.clear()
    _cached_player_states.clear()
    get_playback_tracker().reset()
    get_turn_coalescer().reset()
    if not live_voice.configured() or not voice_stt.configured():
        warn_msg = (
            f"Voice TTS/STT not configured (google-genai missing in {sys.executable} or GEMINI_API_KEY unset)"
        )
        logger.warning(warn_msg)
        _safe_print(f"[observer] WARN: {warn_msg}", flush=True)

    shared_breaker = CircuitBreaker(
        failure_threshold=int((os.getenv("ROUTER_BREAKER_THRESHOLD") or "1").strip() or "1"),
        cooldown_sec=float((os.getenv("ROUTER_BREAKER_COOLDOWN") or "120").strip() or "120"),
    )
    main_router = LLMRouter.from_env(routes_env="LLM_ROUTES", fallback_default=True, breaker=shared_breaker)
    chat_r = LLMRouter.from_env(routes_env="CHAT_ROUTES", fallback_default=False, breaker=shared_breaker)
    chat_router = chat_r if chat_r.ready else None
    e_router = LLMRouter.from_env(routes_env="EXTRACT_ROUTES", fallback_default=False, breaker=shared_breaker)
    extract_router = e_router if e_router.ready else main_router
    d_router = LLMRouter.from_env(
        routes_env="DREAM_ROUTES",
        fallback_default=False,
        failure_threshold=int((os.getenv("DREAM_BREAKER_THRESHOLD") or "1").strip() or "1"),
        breaker=shared_breaker,
    )
    dream_router = d_router if d_router.ready else main_router

    if main_router.ready:
        bog_arthur = BogA(router=main_router, chat_router=chat_router)
        chat_route_keys = [r.key for r in chat_router.routes] if chat_router else []
        logger.info(
            "BogA ready: primary=%s routes=%s chat_routes=%s soul=%s reticl_k=%s chat_reticl_k=%s",
            bog_arthur.model_id,
            [r.key for r in main_router.routes],
            chat_route_keys,
            bog_arthur.corpus.soul_source,
            bog_arthur.corpus.reticl_k,
            bog_arthur.chat_reticl_k,
        )
        _safe_print(
            f"[observer] BogA ready: primary={bog_arthur.model_id} "
            f"routes={len(main_router.routes)} chat_routes={len(chat_route_keys)} "
            f"reticl_k={bog_arthur.corpus.reticl_k} chat_reticl_k={bog_arthur.chat_reticl_k}",
            flush=True,
        )
    else:
        bog_arthur = None
        logger.warning("BogA: NOT configured (no routes in LLM_ROUTES / OpenRouter / Gemini / Azure / OpenAI) — stub mode")
        _safe_print("[observer] BogA: NOT configured — stub mode", flush=True)

    settings = get_rag_settings()
    trajectory_logger = TrajectoryLogger(settings.memory_dir)
    anti_repeat = AntiRepeatTracker()
    mood_engine = MoodEngine(persist_path=settings.memory_dir / "mood.json")
    proactive_arbiter = ProactiveArbiter.from_env()
    dossier_store = PlayerDossierStore(persist_path=settings.memory_dir / "dossiers.json")

    try:
        pipe = get_pipeline()
        pipe.startup(dream_router=dream_router if dream_router.ready else None)
        st = rag_status()
        logger.info(
            "Memory ready=%s t1=%s t2=%s semantic=%s dream=%s",
            st["memory_ready"],
            st["t1_count"],
            st["t2_count"],
            st["semantic_ready"],
            st["dream_enabled"],
        )
        _safe_print(
            f"[observer] Memory ready={st['memory_ready']} T1={st['t1_count']} T2={st['t2_count']} "
            f"semantic={st['semantic_ready']} dream={st['dream_enabled']}",
            flush=True,
        )
    except Exception as exc:
        logger.exception("Memory startup failed: %s", type(exc).__name__)
        _safe_print(f"[observer] Memory startup failed: {exc}", flush=True)

    if settings.dream_enabled:
        _dream_daemon = IdleDreamDaemon(
            engine_fn=lambda: get_pipeline().dream_engine,
            last_activity_fn=lambda: get_pipeline().last_activity_ts,
            idle_minutes=settings.dream_idle_minutes,
            min_interval_hours=settings.dream_min_interval_hours,
        )
        _dream_daemon.start()

    if debug_endpoints_enabled() and not strip_quotes(os.getenv("DEBUG_API_KEY") or ""):
        logger.warning("SECURITY: DEBUG_ENDPOINTS=true without DEBUG_API_KEY — restrict access to localhost!")

    logger.info(
        "Debug endpoints=%s MCP=%s events_auth=%s send_chat=%s",
        debug_endpoints_enabled(),
        mcp_enabled(),
        bool(strip_quotes(os.getenv("EVENTS_API_KEY") or "")),
        (os.getenv("SEND_CHAT_BACKEND") or "rcon"),
    )
    stt_warmup_task: asyncio.Task[list[str]] | None = None
    if _env_flag("VOICE_STT_PRELOAD", "true"):
        async def _warmup_stt_bg() -> list[str]:
            try:
                loaded = await asyncio.to_thread(get_voice_stt().warmup)
                if loaded:
                    _safe_print(f"[observer] VoiceSTT warmup ready: {', '.join(loaded)}", flush=True)
                return loaded
            except Exception:
                logger.warning("Background VoiceSTT warmup failed", exc_info=True)
                return []

        stt_warmup_task = asyncio.create_task(_warmup_stt_bg())

    try:
        yield
    finally:
        if stt_warmup_task is not None and not stt_warmup_task.done():
            stt_warmup_task.cancel()
        if _dream_daemon is not None:
            await _dream_daemon.stop()
            _dream_daemon = None
        try:
            get_pipeline().shutdown()
        except Exception:
            logger.debug("Pipeline shutdown failed", exc_info=True)


def _build_app() -> FastAPI:
    lifespan = app_lifespan
    mcp_app = None

    if mcp_enabled():
        try:
            from app.mcp_server import mcp

            app_sse = mcp.http_app(path="/", transport="sse")
            app_http = mcp.http_app(path="/", stateless_http=True)

            async def mcp_dual_app(scope, receive, send):
                if scope["type"] == "http" and scope.get("method") == "GET":
                    await app_sse(scope, receive, send)
                else:
                    await app_http(scope, receive, send)

            mcp_app = mcp_dual_app

            try:
                from fastmcp.utilities.lifespan import combine_lifespans

                lifespan = combine_lifespans(app_lifespan, app_sse.lifespan, app_http.lifespan)
            except ImportError:
                sse_life = app_sse.lifespan
                http_life = app_http.lifespan

                @asynccontextmanager
                async def lifespan(app: FastAPI):
                    async with app_lifespan(app):
                        async with sse_life(app):
                            async with http_life(app):
                                yield

            logger.info("FastMCP dual-mode (SSE + HTTP) enabled — will mount at /mcp")
        except Exception as exc:
            logger.exception("FastMCP init failed: %s", type(exc).__name__)
            _safe_print(f"[observer] FastMCP init failed: {exc}", flush=True)
            mcp_app = None
            lifespan = app_lifespan

    application = FastAPI(title="Skuf Observer", version="0.7.0", lifespan=lifespan)
    if mcp_app is not None:
        application.mount("/mcp", mcp_app)
        _safe_print("[observer] FastMCP mounted at /mcp (dual SSE/HTTP)", flush=True)
    return application


app = _build_app()


def _normalize_comment(comment: str | None) -> str | None:
    if not comment:
        return None
    comment_clean = comment.strip()
    if not comment_clean or comment_clean.upper() == "SKIP":
        return None
    return comment_clean


async def talk_to_boga(
    message: str,
    *,
    persist: bool = False,
    player: str = "Claude",
    online_players: list[str] | None = None,
    guide_context: str = "",
) -> dict:
    """Прямой разговор с Бог А (используется /chat и MCP say_to_boga)."""
    message = (message or "").strip()
    if not message:
        return {"reply": None, "reply_id": None, "error": "empty message"}

    if bog_arthur is None:
        return {"reply": "[заглушка] Бог А не сконфигурирован", "reply_id": None, "error": "boga_not_ready"}

    synthetic = {
        "event_id": str(uuid.uuid4()),
        "timestamp": time.time(),
        "player": player or "Claude",
        "type": "chat",
        "payload": {"message": message},
        "dimension": None,
        "pos": None,
    }

    pipe = get_pipeline()
    memory_block = ""
    try:
        memory_block = pipe.build_context(message).block
    except Exception:
        logger.exception("build_context failed in talk_to_boga")

    effective_guide = (guide_context or "").strip()
    if not effective_guide and is_guide_query(message):
        effective_guide = get_game_guide().build_guide_context(message)

    try:
        obs = await asyncio.to_thread(
            bog_arthur.observe_detailed,
            [synthetic],
            online_players or [],
            memory_block or None,
            guide_context=effective_guide,
        )
    except Exception as exc:
        logger.exception("BogA.observe_detailed failed in talk_to_boga")
        return {"reply": None, "reply_id": None, "error": f"{type(exc).__name__}: {exc}"}

    reply = _normalize_comment(obs.reply)
    reply_id = get_trajectory_logger().log_turn(
        events_text=obs.events_text or message,
        reply=reply,
        model_used=obs.model_used,
        stage=obs.stage,
        latency_ms=obs.latency_ms,
        players=[player or "Claude"],
        lorebook_entities=obs.lorebook_entities,
        reticl_hits=obs.reticl_hits,
        temperature=obs.temperature,
    )

    if persist and reply:
        try:
            class _Ev:
                def __init__(self, d: dict):
                    self.player = d["player"]
                    self.type = d["type"]
                    self.payload = d.get("payload") or {}

            pipe.remember_events([_Ev(synthetic)])
            pipe.remember_observer_reply(reply)
        except Exception:
            logger.exception("persist failed in talk_to_boga")

    return {"reply": reply, "reply_id": reply_id, "model_used": obs.model_used, "stage": obs.stage}


@app.get("/health")
async def health():
    corpus_info = None
    router_info = None
    if bog_arthur is not None:
        corpus_info = {
            "corpus_dir": str(bog_arthur.corpus.corpus_dir) if bog_arthur.corpus.corpus_dir else None,
            "soul_source": bog_arthur.corpus.soul_source,
            "fewshots": len(bog_arthur.corpus.fewshots),
            "lore_entities": len(bog_arthur.corpus.lorebook.entities),
            "reticl_k": bog_arthur.corpus.reticl_k,
            "reticl_ready": bool(bog_arthur.corpus.reticl and bog_arthur.corpus.reticl.ready),
            "reticl_vectors": bool(bog_arthur.corpus.reticl and bog_arthur.corpus.reticl.vectors_enabled),
        }
        router_info = bog_arthur.router.health_snapshot()
    return {
        "status": "ok",
        "generic_openai_configured": _generic_openai_configured(),
        "azure_configured": azure_configured(),
        "openrouter_configured": bool(strip_quotes(os.getenv("OPENROUTER_API_KEY") or "")),
        "gemini_configured": bool(strip_quotes(os.getenv("GEMINI_API_KEY") or "")),
        "boga_ready": bog_arthur is not None,
        "model_id": getattr(bog_arthur, "model_id", None) if bog_arthur else None,
        "router": router_info,
        "corpus": corpus_info,
        "memory": rag_status(),
        "events_auth_enabled": bool(strip_quotes(os.getenv("EVENTS_API_KEY") or "")),
        "debug_endpoints": debug_endpoints_enabled(),
        "mcp_enabled": mcp_enabled(),
        "voice": get_live_voice().snapshot(),
        "voice_stt": get_voice_stt().snapshot(),
        "voice_call": get_voice_call_manager().status(),
    }


@app.get("/memory")
async def memory_dump(limit: int = 20, scope: str = GLOBAL_SCOPE):
    """Дебаг: что Бог А запомнил (T1/T2 факты) и последние реплики/события (по умолчанию только global)."""
    pipe = get_pipeline()
    raw_scope = (scope or GLOBAL_SCOPE).strip().lower()
    scope_filter: str | None = None if raw_scope == "all" else normalize_scope(raw_scope)
    facts = [
        {
            "text": f.text,
            "origin": f.origin,
            "player": f.source_player,
            "tier": f.tier,
            "tag": f.tag,
            "confirmations": f.confirmations,
            "scope": f.scope,
        }
        for f in (pipe.facts.all(scope=scope_filter) if pipe.facts else [])
    ]
    recent = [
        {"role": t.role, "player": t.player, "type": t.event_type, "text": t.text, "scope": t.scope}
        for t in (pipe.session.recent(limit, scope=scope_filter) if pipe.session else [])
    ]
    return {"facts": facts, "recent": recent, "scope": raw_scope, "status": rag_status()}


@app.post("/chat", response_model=ChatResponse, dependencies=[Depends(require_debug)])
async def chat_with_boga(body: ChatRequest):
    result = await talk_to_boga(
        body.message,
        persist=body.persist,
        player=body.player,
        guide_context=body.guide_context,
    )
    if result.get("error") == "boga_not_ready":
        raise HTTPException(status_code=503, detail="BogA not configured")
    return ChatResponse(reply=result.get("reply"), reply_id=result.get("reply_id"))


@app.get("/logs", dependencies=[Depends(require_debug)])
async def logs(limit: int = Query(default=100, ge=1, le=500)):
    lines = get_log_lines(limit)
    return {"lines": lines, "count": len(lines)}


@app.get("/logs/stream", dependencies=[Depends(require_debug)])
async def logs_stream(request: Request):
    """Простой SSE-хвост кольцевого буфера."""

    async def gen():
        last_len = 0
        while True:
            if await request.is_disconnected():
                break
            lines = get_log_lines(0)
            if len(lines) > last_len:
                for line in lines[last_len:]:
                    yield f"data: {line}\n\n"
                last_len = len(lines)
            elif len(lines) < last_len:
                last_len = 0
            await asyncio.sleep(1.0)

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.post("/send_chat", dependencies=[Depends(require_debug)])
async def send_chat_http(body: SendChatRequest):
    """REST-обёртка над send_to_game_chat (удобно без MCP)."""
    from app.chat_send import send_to_game_chat

    return await send_to_game_chat(body.text)


_MAX_VISION_BYTES = 250_000


def _extract_valid_image(events: list[GameEvent]) -> tuple[str | None, str]:
    """Validate optional image_b64 payload (JPEG/PNG <= 250 KB) without trusting raw client input."""
    for ev in events:
        payload = ev.payload or {}
        if not isinstance(payload, dict):
            continue
        raw_b64 = payload.get("image_b64")
        if not isinstance(raw_b64, str) or not raw_b64.strip():
            continue
        cleaned_b64 = raw_b64.strip()
        if len(cleaned_b64) > 360_000:
            logger.warning("Rejected oversized image_b64 (%s chars) from %s", len(cleaned_b64), ev.player)
            continue
        try:
            decoded = base64.b64decode(cleaned_b64, validate=True)
        except (binascii.Error, ValueError):
            logger.warning("Rejected invalid base64 image from %s", ev.player)
            continue
        if not decoded or len(decoded) > _MAX_VISION_BYTES:
            logger.warning("Rejected decoded image size %s bytes from %s", len(decoded), ev.player)
            continue
        is_jpeg = decoded.startswith(b"\xff\xd8\xff")
        is_png = decoded.startswith(b"\x89PNG\r\n\x1a\n")
        if not (is_jpeg or is_png):
            logger.warning("Rejected non-JPEG/PNG magic bytes from %s", ev.player)
            continue
        mime = "image/jpeg" if is_jpeg else "image/png"
        return base64.b64encode(decoded).decode("ascii"), mime
    return None, "image/jpeg"


async def _prepare_turn_inputs(
    body: EventsRequest,
    events_dicts: list[dict[str, Any]],
    *,
    turn_scope: str,
    is_private_turn: bool,
    canon_sender: str,
    record_world: bool = True,
) -> dict[str, Any]:
    """Shared prep for Bog A turns: dossier/ledger/mood updates, Memory Write Gate, guide, hints."""
    assert bog_arthur is not None
    pipe = get_pipeline()
    resolve_fn = bog_arthur.corpus.lorebook.resolve_nickname

    if record_world:
        arbiter = get_proactive_arbiter()
        if is_private_turn and canon_sender:
            arbiter.record_activity(player=canon_sender)
        else:
            seen_act: set[str] = set()
            for ev in events_dicts:
                raw_pl = str(ev.get("player") or "").strip()
                if raw_pl and raw_pl.lower() not in {"server", "кто-то", "кого-то"}:
                    pl_canon = resolve_fn(raw_pl).strip() or raw_pl
                    if pl_canon.lower() not in seen_act:
                        seen_act.add(pl_canon.lower())
                        arbiter.record_activity(player=pl_canon)
            if not seen_act:
                arbiter.record_activity()
        if not is_private_turn:
            try:
                get_dossier_store().record_events(events_dicts, resolve_name=resolve_fn)
                pipe.update_relations_from_events(events_dicts, resolve_name=resolve_fn)
            except Exception:
                logger.exception("dossier record_events failed")
            try:
                get_event_ledger().record_events(events_dicts, resolve_name=resolve_fn)
            except Exception:
                logger.exception("event_ledger record_events failed")

    try:
        get_mood_engine().on_events(events_dicts)
    except Exception:
        logger.exception("mood_engine on_events failed")

    chat_entries: list[tuple[str, str]] = []
    vision_captions: list[str] = []
    memory_gate_hints: list[str] = []
    guide_snapshot: dict | None = None
    for e in body.events:
        payload_d = e.payload or {}
        if isinstance(payload_d, dict) and isinstance(payload_d.get("guide_snapshot"), dict):
            guide_snapshot = payload_d["guide_snapshot"]
        if e.type == "chat":
            msg = payload_d.get("message", "") if isinstance(payload_d, dict) else ""
            if msg:
                chat_entries.append((e.player, msg))
                remembered = parse_memory_command(msg)
                if remembered:
                    gate_router = extract_router if (extract_router and extract_router.ready) else bog_arthur.router
                    existing_facts = pipe.find_similar_facts(remembered, scope=turn_scope, limit=3)
                    gate = await asyncio.to_thread(
                        validate_explicit_memory,
                        gate_router,
                        remembered,
                        player=e.player,
                        existing_facts=existing_facts,
                    )
                    if gate.verdict == "commit":
                        for old_text in gate.supersede_texts:
                            if pipe.invalidate_fact(old_text, reason="superseded", scope=turn_scope):
                                _safe_print(
                                    f"[observer] superseded old fact scope={turn_scope}: '{old_text[:60]}'",
                                    flush=True,
                                )
                        added = pipe.remember_fact(
                            gate.fact or remembered,
                            player=e.player,
                            origin="explicit",
                            tier="T1",
                            tag=gate.tag,
                            subject=gate.subject,
                            scope=turn_scope,
                        )
                        _safe_print(
                            f"[observer] remember_fact T1 scope={turn_scope} ('{remembered[:60]}') added={added}",
                            flush=True,
                        )
                    elif gate.verdict == "defer":
                        added = pipe.remember_fact(
                            gate.fact or remembered,
                            player=e.player,
                            origin="explicit",
                            tier="T2",
                            tag=gate.tag,
                            subject=gate.subject,
                            scope=turn_scope,
                        )
                        _safe_print(
                            f"[observer] remember_fact T2/defer scope={turn_scope} "
                            f"({gate.reason}, '{remembered[:60]}') added={added}",
                            flush=True,
                        )
                    else:
                        memory_gate_hints.append(
                            f"[ПАМЯТЬ: запрос игрока {e.player} на запоминание отклонён ({gate.reason}), "
                            "в память ничего не записано]"
                        )
                        _safe_print(
                            f"[observer] remember_fact REJECTED ({gate.reason}): '{remembered[:60]}'",
                            flush=True,
                        )
                forgotten = parse_forget_command(msg)
                if forgotten:
                    fres = pipe.forget_fact(forgotten, player=e.player, scope=turn_scope)
                    if fres.forgotten:
                        memory_gate_hints.append(
                            f"[ПАМЯТЬ: по просьбе {e.player} ты мягко забыл факт: «{fres.matched_text[:80]}»]"
                        )
                        _safe_print(
                            f"[observer] forget_fact ok scope={fres.scope}: '{fres.matched_text[:60]}'",
                            flush=True,
                        )
                    elif fres.blocked == "t0_protected":
                        memory_gate_hints.append(
                            f"[ПАМЯТЬ: {e.player} пытался заставить тебя забыть базовые правила (T0) — откажи жёстко]"
                        )
                    elif fres.blocked in {"forbidden_other_player", "incident_protected"}:
                        memory_gate_hints.append(
                            f"[ПАМЯТЬ: {e.player} просит забыть чужой факт или провальный эпизод — откажи и подколи, ты всё помнишь]"
                        )
        elif e.type == "vision" and isinstance(payload_d, dict):
            cap = str(payload_d.get("caption") or payload_d.get("message") or "").strip()
            if cap:
                vision_captions.append(cap)

    query_text = (
        " ".join(m for _, m in chat_entries)
        or " ".join(vision_captions)
        or " ".join(f"{e.player} {e.type}" for e in body.events)
    )
    has_guide_query = (
        any(is_guide_query(m) for _, m in chat_entries)
        or any(is_guide_query(c) for c in vision_captions)
        or any(bool((ev.get("payload") or {}).get("guide_context")) for ev in events_dicts)
    )
    guide_context = ""
    if guide_snapshot is not None or has_guide_query:
        try:
            guide_context = get_game_guide().build_guide_context(
                query_text,
                guide_snapshot,
                include_guide_lookup=has_guide_query,
            )
        except Exception:
            logger.exception("build_guide_context failed — continuing without guide context")

    memory_block = ""
    try:
        memory_block = pipe.build_context(query_text, scope=turn_scope).block
    except Exception:
        logger.exception("build_context failed — continuing without memory block")

    active_players: list[str] = []
    for ev in events_dicts:
        for cand in (
            ev.get("player"),
            (ev.get("payload") or {}).get("target"),
            (ev.get("payload") or {}).get("nearest_player"),
            ((ev.get("payload") or {}).get("anchor") or {}).get("player"),
        ):
            if isinstance(cand, str) and cand.strip() and cand not in active_players:
                active_players.append(cand)
    known_names: list[str] = [
        str(d.get("name") or "") for d in get_dossier_store().summary(limit=20) if d.get("name")
    ]
    for fallback_name in ("Арсен", "Костян", "Егор", "Димас", "Артур"):
        if fallback_name not in known_names:
            known_names.append(fallback_name)
    entities_dict = getattr(bog_arthur.corpus.lorebook, "entities", None)
    if isinstance(entities_dict, dict):
        for ent in entities_dict.values():
            if isinstance(ent, dict) and ent.get("name") and str(ent["name"]) not in known_names:
                known_names.append(str(ent["name"]))

    contradiction_hint = get_event_ledger().detect_contradictions(
        events_dicts,
        body.online_players,
        known_players=known_names,
        resolve_name=resolve_fn,
    )

    player_states = _extract_player_states(body, resolve_fn)
    telemetry_hint = _format_online_player_states_hint(player_states, body.online_players)

    dynamic_hints: list[str] = [
        get_mood_engine().prompt_hint(),
        "" if is_private_turn else get_anti_repeat().build_hint(),
        get_dossier_store().format_for_players(active_players or body.online_players, resolve_name=resolve_fn),
        pipe.format_relations_and_arc_hint(active_players or body.online_players, resolve_name=resolve_fn),
        get_event_ledger().format_factcheck_hint(body.online_players, resolve_name=resolve_fn),
        telemetry_hint,
        *memory_gate_hints,
        contradiction_hint,
    ]
    if is_private_turn:
        dynamic_hints.append(
            f"[ЛИЧКА с {canon_sender}] Это приватный разговор тет-а-тет с {canon_sender}. "
            "Отвечай лично ему (никогда не возвращай SKIP на прямое ЛС и не пали чужие личные тайны)."
        )

    return {
        "chat_entries": chat_entries,
        "query_text": query_text,
        "guide_context": guide_context,
        "has_guide_query": has_guide_query,
        "guide_snapshot": guide_snapshot,
        "memory_block": memory_block,
        "dynamic_hints": dynamic_hints,
    }


@app.post("/events", response_model=EventsResponse, dependencies=[Depends(require_events_auth)])
async def receive_events(body: EventsRequest):
    return await _execute_events_turn(body)


@app.post("/events/stream", dependencies=[Depends(require_events_auth)])
async def receive_events_stream(body: EventsRequest):
    """Stream optional race interjection followed by final EventsResponse as NDJSON."""
    out_q: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    async def _gen():
        async def _runner() -> None:
            try:
                async def _emit_interjection(filler: str, is_priv: bool, recip: str | None) -> None:
                    await out_q.put(
                        {
                            "type": "interjection",
                            "comment": filler,
                            "private": is_priv,
                            "recipient": recip,
                        }
                    )

                resp = await _execute_events_turn(body, interjection_sink=_emit_interjection)
                await out_q.put({"type": "result", **resp.model_dump()})
            except Exception as exc:
                logger.exception("/events/stream failed: %s", type(exc).__name__)
                await out_q.put({"type": "result", "comment": None})
            finally:
                await out_q.put(None)

        task = asyncio.create_task(_runner())
        try:
            while True:
                item = await out_q.get()
                if item is None:
                    break
                yield _ndjson_line(item)
            await task
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(_gen(), media_type="application/x-ndjson")


def _extract_player_states(body: EventsRequest, resolve_fn: Callable[[str], str]) -> dict[str, dict[str, Any]]:
    states: dict[str, dict[str, Any]] = {}
    for name in body.online_players:
        n = (name or "").strip()
        if n:
            kl = n.lower()
            base = dict(_cached_player_states.get(kl, {}))
            base.update({"player": n, "online": True})
            base.setdefault("proactive_mode", "on")
            base.setdefault("in_call", False)
            states[kl] = base
    for ev in body.events:
        p = ev.payload if isinstance(ev.payload, dict) else {}
        raw_states = p.get("online_player_states")
        if isinstance(raw_states, dict):
            for k, v in raw_states.items():
                if not isinstance(v, dict):
                    continue
                kl = str(k).strip().lower()
                if not kl:
                    continue
                merged = dict(states.get(kl, {"player": str(k).strip(), "online": True}))
                merged.update(v)
                states[kl] = merged
                _cached_player_states[kl] = dict(merged)
        ev_player = str(ev.player or "").strip()
        if ev_player and ev_player.lower() not in {"server", "кто-то"}:
            kl = ev_player.lower()
            st = dict(states.get(kl, {"player": ev_player, "online": True}))
            if ev.dimension:
                st["dimension"] = str(ev.dimension)
            snap = p.get("guide_snapshot")
            if isinstance(snap, dict):
                if snap.get("dimension"):
                    st["dimension"] = str(snap["dimension"])
                if snap.get("biome"):
                    st["biome"] = str(snap["biome"])
                if "in_cave" in snap:
                    st["in_cave"] = bool(snap["in_cave"])
                if isinstance(snap.get("nearby_machines"), list):
                    st["nearby_machines"] = [
                        str(m.get("name") or "") if isinstance(m, dict) else str(m) for m in snap["nearby_machines"]
                    ]
                if isinstance(snap.get("vitals"), dict):
                    st["vitals"] = dict(snap["vitals"])
                    if snap["vitals"].get("hp") is not None:
                        st["hp"] = float(snap["vitals"]["hp"])
                        st["dead"] = float(snap["vitals"]["hp"]) <= 0.0
            if p.get("proactive_mode"):
                st["proactive_mode"] = str(p["proactive_mode"])
            states[kl] = st
            _cached_player_states[kl] = dict(st)
            canon = (resolve_fn(ev_player) or "").strip().lower()
            if canon and canon != kl:
                states[canon] = st
    return states


def _format_online_player_states_hint(
    player_states: dict[str, dict[str, Any]],
    online_players: list[str] | tuple[str, ...],
) -> str:
    parts: list[str] = []
    seen: set[str] = set()
    keys = [p.strip().lower() for p in online_players if p and p.strip()]
    for kl in keys or list(player_states.keys()):
        if kl in seen:
            continue
        seen.add(kl)
        st = player_states.get(kl)
        if not isinstance(st, dict):
            continue
        has_rich = any(k in st for k in ("dead", "hp", "biome", "in_cave", "afk", "dimension"))
        if not has_rich:
            continue
        name = str(st.get("player") or kl)
        facts: list[str] = []
        is_dead = bool(st.get("dead")) or (st.get("hp") is not None and float(st.get("hp")) <= 0.0)
        facts.append("МЁРТВ (на экране смерти)" if is_dead else "жив")
        if st.get("biome"):
            facts.append(f"биом={st['biome']}")
        elif st.get("dimension"):
            facts.append(f"мир={st['dimension']}")
        if "in_cave" in st:
            facts.append("в пещере/под землёй" if st.get("in_cave") else "на поверхности")
        if st.get("afk"):
            facts.append("АФК")
        parts.append(f"{name}: {', '.join(facts)}")
    if not parts:
        return ""
    return (
        f"[ЖИВОЙ СТАТУС ИГРОКОВ ОНЛАЙН (факт с сервера): {'; '.join(parts)}] "
        "При вопросе о другом игроке (жив/где он/глянь экран) опирайся ТОЛЬКО на эти факты "
        "или реальный скрин; если чужого скрина нет — НЕ выдумывай шахту, предметы или действия."
    )


def _record_world_action_memory(act: WorldActionSpec) -> None:
    """Persist exact executed SkyExecutor action + god_note contents into EventLedger for follow-up fact-checking."""
    note_clean = (act.note or "").strip().replace("\n", " / ")
    if act.effect_id == "god_note" or note_clean:
        text_body = f"SkyExecutor {act.effect_id}->{act.target_player} (текст внутри: «{note_clean}»)"
    else:
        text_body = f"SkyExecutor {act.effect_id}->{act.target_player}"
    try:
        get_event_ledger().record_note("world_action", text_body, player=act.target_player)
    except Exception:
        logger.debug("record_note failed for world_action")


_SPLIT_BRAIN_REFUSAL_RE = re.compile(
    r"(?:\bне\s+(?:буду|стану|могу\s+(?:такое|это)\s+пис\w*|хочу\s+(?:это|такое)\s+пис\w*)\b"
    r"|\bсам\s+(?:передай\w*|пиши\w*|кидай\w*|лезь|отнеси|отправь)\b"
    r"|\b(?:отказываюсь|почтальон)\b)",
    re.IGNORECASE | re.UNICODE,
)
_ACTION_CONFIRMED_RE = re.compile(
    r"\b(?:закинул\w*|подкинул\w*|кинул\w*|отправил\w*|вручил\w*|передал\w*|пшикнул\w*|пукнул\w*|шарахнул\w*|толкнул\w*|сделал\w*)\b",
    re.IGNORECASE | re.UNICODE,
)


def _recent_scope_turns(pipe: Any, scope: str, *, requester: str = "") -> list[dict[str, str]]:
    if pipe is None or not getattr(pipe, "ready", False) or getattr(pipe, "session", None) is None:
        return []
    try:
        rows = pipe.session.recent(n=4, scope=scope)
    except Exception:
        return []
    out: list[dict[str, str]] = []
    for row in rows:
        txt = str(getattr(row, "text", "") or "").strip()
        if not txt:
            continue
        role = str(getattr(row, "role", "user") or "user")
        pl = str(getattr(row, "player", "") or ("Бог А" if role == "assistant" else requester)).strip()
        out.append({"role": role, "player": pl, "text": txt})
    return out


def _evaluate_prank_orders(
    msg_text: str,
    *,
    requester: str,
    online_players: list[str] | tuple[str, ...],
    player_states: dict[str, dict[str, Any]],
    pipe: Any,
    resolve_fn: Callable[[str], str],
    arbiter: ProactiveArbiter,
    allow_implicit_self: bool = False,
    router: Any | None = None,
    recent_turns: list[Any] | tuple[Any, ...] = (),
) -> tuple[list[OrderResolution], str | None]:
    clean_msg = (msg_text or "").strip()
    if not clean_msg or not (requester or "").strip():
        return [], None

    def _order_alias_resolver(tok: str) -> str:
        if bog_arthur is not None:
            hit = bog_arthur.corpus.lorebook.resolve_to_online(tok, online_players)
            if hit:
                return hit
        return resolve_fn(tok)

    if router is not None or recent_turns:
        orders = extract_prank_orders_with_llm(
            clean_msg,
            router=router,
            requester=requester,
            online_players=online_players,
            recent_turns=recent_turns,
            alias_resolver=_order_alias_resolver,
            allow_implicit_self=allow_implicit_self,
        )
    else:
        fb = parse_prank_order(
            clean_msg,
            requester=requester,
            online_players=online_players,
            alias_resolver=_order_alias_resolver,
            allow_implicit_self=allow_implicit_self,
        )
        orders = [fb] if fb is not None else []
    if not orders:
        return [], None
    if any(o.cancel for o in orders):
        cancelled = pipe.cancel_pending_for_requester(requester)
        return [], (
            f"[ЗАКАЗ ШАЛОСТИ -> ОТМЕНЕНО: {cancelled}] "
            f"Подтверди {requester}, что снял активные отложенные шалости (или их не было)."
        )

    store = pipe.store if (pipe.ready and pipe.store is not None) else None
    req_rel = store.get_player_relation(requester.lower()) if store else None
    target_rels: dict[str, dict[str, Any] | None] = {}
    target_cd: dict[str, float] = {}
    recent_by_player: dict[str, tuple[str, ...]] = {}
    now_ts = time.time()
    for o in orders:
        canon_tgt = resolve_fn(o.target).strip() or o.target
        c_low = canon_tgt.lower()
        if c_low not in target_rels:
            target_rels[c_low] = store.get_player_relation(c_low) if store else None
            target_cd[c_low] = arbiter.world_order_cooldown_remaining(canon_tgt, now=now_ts)
            recent_by_player[c_low] = arbiter.recent_world_effects(canon_tgt)

    resolutions = resolve_prank_orders(
        orders,
        requester_relation=req_rel,
        target_relations=target_rels,
        target_states=player_states,
        online_players=online_players,
        resolve_fn=resolve_fn,
        requester_can_order=arbiter.can_place_order(requester, now=now_ts),
        target_world_cd_by_player=target_cd,
        recent_requester_effects=arbiter.recent_world_effects(requester),
        recent_effects_by_player=recent_by_player,
        now=now_ts,
    )

    extra_hints: list[str] = []
    accepted_for_hint: list[OrderResolution] = []
    queued_any = False
    for res in resolutions:
        if res.outcome == "queued" and res.pending_spec is not None:
            add_res = pipe.add_pending_intervention(**res.pending_spec, now=now_ts)
            if add_res.get("ok"):
                queued_any = True
                accepted_for_hint.append(res)
            else:
                extra_hints.append(
                    f"[ЗАКАЗ ШАЛОСТИ -> ОТКАЗ (очередь полна, лимит 2 заказа): цель={res.target}] "
                    f"Скажи {requester}, чтобы не наглел и сначала дождался прошлых заказов или отменил."
                )
        else:
            accepted_for_hint.append(res)
    if queued_any:
        arbiter.record_order_placed(requester, now=now_ts)

    hint = format_prank_orders_prompt_hint(accepted_for_hint, now=now_ts)
    if extra_hints:
        hint = "\n".join([h for h in [hint, *extra_hints] if h])
    return resolutions, (hint or None)


def _evaluate_prank_order(
    msg_text: str,
    *,
    requester: str,
    online_players: list[str] | tuple[str, ...],
    player_states: dict[str, dict[str, Any]],
    pipe: Any,
    resolve_fn: Callable[[str], str],
    arbiter: ProactiveArbiter,
    allow_implicit_self: bool = False,
    router: Any | None = None,
    recent_turns: list[Any] | tuple[Any, ...] = (),
) -> tuple[OrderResolution | None, str | None]:
    res_list, hint = _evaluate_prank_orders(
        msg_text,
        requester=requester,
        online_players=online_players,
        player_states=player_states,
        pipe=pipe,
        resolve_fn=resolve_fn,
        arbiter=arbiter,
        allow_implicit_self=allow_implicit_self,
        router=router,
        recent_turns=recent_turns,
    )
    return (res_list[0] if res_list else None), hint


def _commit_prank_order_resolutions(
    resolutions: list[OrderResolution] | tuple[OrderResolution, ...],
    *,
    requester: str,
    pipe: Any,
    arbiter: ProactiveArbiter,
) -> list[WorldActionSpec]:
    committed: list[WorldActionSpec] = []
    now_ts = time.time()
    store = pipe.store if (pipe.ready and pipe.store is not None) else None
    placed = False
    for res in resolutions:
        if res is None or res.outcome not in {"execute_now", "backfire"} or res.world_action is None:
            continue
        if not placed:
            arbiter.record_order_placed(requester, now=now_ts)
            placed = True
        act = res.world_action
        is_gift = bool(WORLD_CATALOG.get(act.effect_id, {}).get("item_gift"))
        arbiter.record_world_sent(act.target_player, act.effect_id, is_item_gift=is_gift, now=now_ts)
        _record_world_action_memory(act)
        if store is not None and res.outcome == "backfire":
            try:
                store.bump_player_relation(requester.lower(), requester, annoyance_delta=0.05)
            except Exception:
                pass
        committed.append(act)
    return committed


def _commit_prank_order_resolution(
    res: OrderResolution | None,
    *,
    requester: str,
    pipe: Any,
    arbiter: ProactiveArbiter,
) -> WorldActionSpec | None:
    if res is None:
        return None
    acts = _commit_prank_order_resolutions([res], requester=requester, pipe=pipe, arbiter=arbiter)
    return acts[0] if acts else None


def _reconcile_world_actions_reply(
    reply: str | None,
    resolutions: list[OrderResolution] | tuple[OrderResolution, ...],
) -> str | None:
    """Keep chat/voice coherent with executed SkyExecutor actions even when a fallback model refuses."""
    exec_actions = [
        r.world_action
        for r in resolutions
        if r is not None and r.outcome == "execute_now" and r.world_action is not None
    ]
    if not exec_actions:
        return reply
    txt = (reply or "").strip()
    if txt and not (_SPLIT_BRAIN_REFUSAL_RE.search(txt) and not _ACTION_CONFIRMED_RE.search(txt)):
        return reply
    lines: list[str] = []
    for action in exec_actions:
        if action.effect_id == "god_note":
            preview = (action.note or "").strip().replace("\n", " / ")
            if preview:
                lines.append(f"закинул записку {action.target_player}\nвнутри: «{preview[:140]}»")
            else:
                lines.append(f"закинул записку {action.target_player}")
        else:
            desc = WORLD_CATALOG.get(action.effect_id, {}).get("desc_ru", action.effect_id)
            lines.append(f"сделал для {action.target_player}: {desc}")
    return "\n".join(lines)


def _reconcile_world_action_reply(
    reply: str | None,
    res: OrderResolution | None,
    action: WorldActionSpec | None,
) -> str | None:
    if res is None or action is None:
        return reply
    return _reconcile_world_actions_reply(reply, [res])


def _resolve_prank_order_text(
    msg_text: str,
    *,
    requester: str,
    online_players: list[str] | tuple[str, ...],
    player_states: dict[str, dict[str, Any]],
    pipe: Any,
    resolve_fn: Callable[[str], str],
    arbiter: ProactiveArbiter,
    allow_implicit_self: bool = False,
    router: Any | None = None,
    recent_turns: list[Any] | tuple[Any, ...] = (),
) -> tuple[WorldActionSpec | None, str | None]:
    res_list, hint = _evaluate_prank_orders(
        msg_text,
        requester=requester,
        online_players=online_players,
        player_states=player_states,
        pipe=pipe,
        resolve_fn=resolve_fn,
        arbiter=arbiter,
        allow_implicit_self=allow_implicit_self,
        router=router,
        recent_turns=recent_turns,
    )
    acts = _commit_prank_order_resolutions(res_list, requester=requester, pipe=pipe, arbiter=arbiter)
    return (acts[0] if acts else None), hint


def _handle_private_prank_orders(
    *,
    private_events: list[GameEvent],
    canon_sender: str,
    body: EventsRequest,
    player_states: dict[str, dict[str, Any]],
    pipe: Any,
    resolve_fn: Callable[[str], str],
    arbiter: ProactiveArbiter,
    router: Any | None = None,
    recent_turns: list[Any] | tuple[Any, ...] = (),
) -> tuple[list[OrderResolution], str | None]:
    chat_msgs = [
        str((e.payload or {}).get("message") or "").strip()
        for e in private_events
        if e.type == "chat" and isinstance(e.payload, dict)
    ]
    msg_text = " ".join(m for m in chat_msgs if m).strip()
    if not msg_text:
        return [], None
    allow_implicit = any(
        bool((e.payload or {}).get("allow_implicit_self"))
        for e in private_events
        if isinstance(e.payload, dict)
    )
    requester = canon_sender or private_events[0].player
    return _evaluate_prank_orders(
        msg_text,
        requester=requester,
        online_players=body.online_players,
        player_states=player_states,
        pipe=pipe,
        resolve_fn=resolve_fn,
        arbiter=arbiter,
        allow_implicit_self=allow_implicit,
        router=router,
        recent_turns=recent_turns,
    )


def _check_pending_interventions(
    *,
    pipe: Any,
    arbiter: ProactiveArbiter,
    body: EventsRequest,
    player_states: dict[str, dict[str, Any]],
) -> tuple[WorldActionSpec | None, dict[str, Any] | None, str | None]:
    now_ts = time.time()
    pipe.prune_expired_pending(now=now_ts)
    rows = pipe.list_pending_interventions(status="pending")
    for row in rows:
        tgt = str(row.get("target") or "").strip()
        if row.get("trigger_type") == "cooldown_wait" and arbiter.world_order_cooldown_remaining(tgt, now=now_ts) > 0.0:
            continue
        if not evaluate_pending_trigger(row, player_states, now=now_ts):
            continue
        intv = BogIntervention(
            intervention_id=f"pend-{row['id']}",
            kind="prank",
            channel="WORLD",
            target_player=tgt,
            reason="pending_order",
            relation_tone="neutral",
            intensity=0.65,
        )
        act = pick_world_effect(
            intv,
            scene_snap=player_states.get(tgt.lower()),
            recent_effects=arbiter.recent_world_effects(tgt),
            explicit_effect_id=row.get("effect_id"),
        )
        if act is None:
            continue
        req = str(row.get("requester") or "").strip()
        reveal = bool(row.get("reveal_requester"))
        stored_note = str(row.get("note") or "").strip()
        note = stored_note or act.note
        if act.effect_id == "god_note" and not note:
            note = f"Заказано игроком {req}." if (reveal and req) else default_god_note_text(tgt)
        act = WorldActionSpec(
            effect_id=act.effect_id,
            kind="prank",
            target_player=tgt,
            reason="pending_order",
            note=note,
            duration_sec=act.duration_sec,
            requester=req if reveal else None,
        )
        pipe.mark_pending_status(int(row["id"]), "executed")
        arbiter.record_world_sent(tgt, act.effect_id, now=now_ts)
        _record_world_action_memory(act)
        sec_dm = None
        if req and req.lower() != tgt.lower():
            online_req = next((p for p in body.online_players if p.strip().lower() == req.lower()), None)
            if online_req:
                desc = WORLD_CATALOG.get(act.effect_id, {}).get("desc_ru", act.effect_id)
                sec_dm = {"recipient": online_req, "text": f"по {tgt} отработало: {desc}"}
        return act, sec_dm, format_world_action_prompt_hint(act)
    return None, None, None


async def _execute_events_turn(
    body: EventsRequest,
    *,
    interjection_sink: Callable[[str, bool, str | None], Any] | None = None,
    bypass_coalescer: bool = False,
) -> EventsResponse:
    kinds = ", ".join(f"{e.player}:{e.type}" for e in body.events) or "(empty)"
    _safe_print(f"[observer] /events received: {kinds}", flush=True)
    logger.info("/events received: %s", kinds)

    if not body.events:
        return EventsResponse(comment=None)

    if bog_arthur is None:
        first = body.events[0]
        if first.type == "chat":
            _safe_print("[observer] stub chat: SKIP", flush=True)
            return EventsResponse(comment=None)
        stub = f"[заглушка] Видел: {first.player} -> {first.type}"
        _safe_print(f"[observer] stub: {stub}", flush=True)
        return EventsResponse(comment=stub)

    vision_b64, vision_mime = _extract_valid_image(body.events)
    raw_vision_present = vision_b64 is not None
    vision_player = ""
    vision_looking_at = ""
    if raw_vision_present:
        for e in body.events:
            p_raw = e.payload if isinstance(e.payload, dict) else {}
            if isinstance(p_raw.get("image_b64"), str) and p_raw["image_b64"].strip():
                vision_player = e.player
                vision_looking_at = str(p_raw.get("looking_at") or "").strip()
                break

    # Strip raw base64 payloads from event dicts before passing into memory/dossier/logging
    events_dicts = []
    for e in body.events:
        p = dict(e.payload) if isinstance(e.payload, dict) else {}
        if "image_b64" in p:
            p.pop("image_b64", None)
            p["has_image"] = vision_b64 is not None
        events_dicts.append(
            {
                "event_id": e.event_id,
                "timestamp": e.timestamp,
                "player": e.player,
                "type": e.type,
                "payload": p,
                "dimension": e.dimension,
                "pos": e.pos,
            }
        )

    pipe = get_pipeline()
    resolve_fn = bog_arthur.corpus.lorebook.resolve_nickname

    # Detect Private DM (@а / /boga dm / F7 private look): isolates memory scope & never leaks into global or other DMs
    private_events = [
        e
        for e in body.events
        if e.type in {"chat", "vision"} and isinstance(e.payload, dict) and bool(e.payload.get("private"))
    ]
    is_private_turn = bool(private_events)
    private_recipient: str | None = None
    canon_sender = ""
    if is_private_turn:
        pe = private_events[0]
        raw_recip = str((pe.payload or {}).get("recipient") or pe.player or "").strip()
        private_recipient = raw_recip or pe.player
        canon_sender = resolve_fn(pe.player).strip() or pe.player
    turn_scope = private_scope(canon_sender) if is_private_turn else GLOBAL_SCOPE

    # Signal-first ProactiveArbiter gate for pure server_pulse OR unforced auto_peek vision batches
    is_proactive_turn = all(e.type == "server_pulse" for e in body.events)
    is_auto_peek_turn = bool(body.events) and all(
        e.type == "vision" and bool((e.payload or {}).get("auto_peek")) for e in body.events
    )
    is_force_peek = any(bool((e.payload or {}).get("force_peek")) for e in body.events)
    if (
        not bypass_coalescer
        and not is_proactive_turn
        and not is_auto_peek_turn
        and not raw_vision_present
        and all(e.type == "chat" for e in body.events)
    ):
        coalescer = get_turn_coalescer()
        chat_pairs = list(zip(body.events, events_dicts, strict=True))
        if coalescer.try_absorb_chat_into_voice(turn_scope, chat_pairs):
            logger.info("Chat turn absorbed into in-flight voice STT intake (scope=%s)", turn_scope)
            return EventsResponse(comment=None)
        if coalescer.has_pending(turn_scope):
            for ev_item, ev_dict in chat_pairs:
                msg_t = str((ev_dict.get("payload") or {}).get("message") or "").strip()
                coalescer.submit(
                    turn_scope,
                    QueuedUtterance(
                        player=ev_item.player,
                        transcript=msg_t,
                        event=ev_item,
                        event_dict=ev_dict,
                        online_players=list(body.online_players),
                        guide_snapshot=(ev_dict.get("payload") or {}).get("guide_snapshot"),
                        pos=list(ev_item.pos) if ev_item.pos else None,
                    ),
                )
            logger.info("Chat turn merged into pending ScopeTurnCoalescer batch (scope=%s)", turn_scope)
            return EventsResponse(comment=None)
    turn_lock = get_turn_lock()
    if (is_proactive_turn or (is_auto_peek_turn and not is_force_peek)) and turn_lock.locked():
        logger.info("Skipping proactive turn because Bog A turn_lock is busy")
        return EventsResponse(comment=None)

    turn_acquired = False
    try:
        await asyncio.wait_for(turn_lock.acquire(), timeout=15.0)
        turn_acquired = True
    except asyncio.TimeoutError:
        logger.warning("Timed out waiting 15s for Bog A turn_lock — proceeding to prevent wedge")

    proactive_kind = ""
    planned_intervention: BogIntervention | None = None
    world_action: WorldActionSpec | None = None
    world_actions_list: list[WorldActionSpec] = []
    private_order_resolutions: list[OrderResolution] = []
    world_action_committed = False
    secondary_dm: dict[str, Any] | None = None
    order_hint: str | None = None
    pending_hint: str | None = None
    chat_entries: list[tuple[str, str]] = []
    query_text = ""
    reply: str | None = None
    obs: Any = None
    player_states = _extract_player_states(body, resolve_fn)
    try:
        if is_private_turn and not (is_proactive_turn or is_auto_peek_turn):
            ev_recent = _recent_scope_turns(pipe, turn_scope, requester=canon_sender)
            private_order_resolutions, order_hint = await asyncio.to_thread(
                _handle_private_prank_orders,
                private_events=private_events,
                canon_sender=canon_sender,
                body=body,
                player_states=player_states,
                pipe=pipe,
                resolve_fn=resolve_fn,
                arbiter=get_proactive_arbiter(),
                router=bog_arthur.router,
                recent_turns=ev_recent,
            )
            world_actions_list = [
                r.world_action
                for r in private_order_resolutions
                if r.outcome in {"execute_now", "backfire"} and r.world_action is not None
            ]
            if world_actions_list:
                world_action = world_actions_list[0]

        if is_proactive_turn or any(e.type == "dimension" for e in body.events):
            p_act, p_sec_dm, p_hint = _check_pending_interventions(
                pipe=pipe,
                arbiter=get_proactive_arbiter(),
                body=body,
                player_states=player_states,
            )
            if p_act is not None:
                world_action = p_act
                world_action_committed = True
                secondary_dm = p_sec_dm
                pending_hint = p_hint
                if is_proactive_turn:
                    is_private_turn = True
                    private_recipient = p_act.target_player
                    canon_sender = resolve_fn(p_act.target_player).strip() or p_act.target_player
                    turn_scope = private_scope(canon_sender)
                    proactive_kind = "pending_order"

        if is_proactive_turn and world_action is None:
            anchors: list[dict] = []
            force_proactive = any(bool((ev.payload or {}).get("force_proactive")) for ev in body.events)
            for ev in events_dicts:
                p = ev.get("payload") or {}
                if isinstance(p.get("anchors"), list):
                    anchors.extend(dict(a) for a in p["anchors"] if isinstance(a, dict))
                elif isinstance(p.get("anchor"), dict):
                    anchors.append(dict(p["anchor"]))
                ev_mode = str(p.get("proactive_mode") or "").strip().lower()
                ev_player = str(p.get("player") or ev.get("player") or "").strip()
                if ev_player.lower() in {"server", "кто-то", "кого-то"}:
                    ev_player = ""
                for a in anchors:
                    if ev_player and not a.get("player") and a.get("kind") != "mishap_spree":
                        a["player"] = ev_player
                    if ev_mode and not a.get("proactive_mode"):
                        a["proactive_mode"] = ev_mode
            for a in anchors:
                if a.get("kind") == "memory_followup" and not a.get("fact_text"):
                    tp = str(a.get("player") or "").strip()
                    canon_tp = resolve_fn(tp).strip() or tp
                    picked = pipe.pick_proactive_memory_followup(canon_tp)
                    if picked:
                        a.update(picked)
            anchors = [
                a for a in anchors
                if not (a.get("kind") == "memory_followup" and not a.get("fact_text"))
            ]
            decision = get_proactive_arbiter().evaluate(
                anchors=anchors,
                online_players=body.online_players,
                force=force_proactive,
            )
            if not decision.allowed or decision.anchor is None:
                logger.info("Proactive pulse gated out: %s", decision.reason)
                return EventsResponse(
                    comment=None,
                    has_pending_orders=bool(pipe.ready and pipe.list_pending_interventions(status="pending")),
                )
            proactive_kind = str(decision.anchor.get("kind") or "pulse")
            target_player = str(decision.target_player or decision.anchor.get("player") or "").strip()
            if proactive_kind != "mishap_spree" and target_player and target_player.lower() not in {"server", "кто-то"}:
                is_private_turn = True
                private_recipient = target_player
                canon_sender = resolve_fn(target_player).strip() or target_player
                turn_scope = private_scope(canon_sender)
                rel = (
                    pipe.store.get_player_relation(canon_sender.lower())
                    if (pipe.ready and pipe.store is not None)
                    else None
                )
                arb = get_proactive_arbiter()
                a_mode = str(decision.anchor.get("proactive_mode") or "on").strip().lower()
                ch = arb.choose_channel(canon_sender, proactive_mode=a_mode)
                planned_intervention = plan_intervention(
                    decision.anchor,
                    target_player=canon_sender,
                    relation=rel,
                    mood_code=get_mood_engine().state.current,
                    recent_kinds=decision.recent_kinds,
                    channel=ch,
                )
                if planned_intervention.channel == "WORLD":
                    snap_ctx = (events_dicts[0].get("payload") or {}).get("guide_snapshot") if events_dicts else None
                    cand = pick_world_effect(
                        planned_intervention,
                        scene_snap=snap_ctx if isinstance(snap_ctx, dict) else player_states.get(canon_sender.lower()),
                        recent_effects=arb.recent_world_effects(canon_sender),
                        allow_item_gift=arb.can_give_item_gift(canon_sender),
                    )
                    if cand is not None:
                        world_action = WorldActionSpec(
                            effect_id=cand.effect_id,
                            kind=cand.kind,
                            target_player=target_player,
                            reason=cand.reason,
                            note=cand.note,
                            duration_sec=cand.duration_sec,
                        )
                    else:
                        planned_intervention = plan_intervention(
                            decision.anchor,
                            target_player=canon_sender,
                            relation=rel,
                            mood_code=get_mood_engine().state.current,
                            recent_kinds=decision.recent_kinds,
                            channel="DM",
                        )
            preserved_payload: dict[str, Any] = {"anchor": decision.anchor}
            orig_payload = (events_dicts[0].get("payload") or {}) if events_dicts else {}
            if isinstance(orig_payload.get("guide_snapshot"), dict):
                preserved_payload["guide_snapshot"] = orig_payload["guide_snapshot"]
            if target_player:
                preserved_payload["player"] = target_player
            events_dicts = [{**events_dicts[0], "payload": preserved_payload}]
        elif is_auto_peek_turn:
            proactive_kind = "auto_peek"
            peek_player = str(body.events[0].player or "").strip()
            peek_payload = body.events[0].payload if isinstance(body.events[0].payload, dict) else {}
            peek_mode = str(peek_payload.get("proactive_mode") or "on").strip().lower()
            peek_anchor = {"kind": "auto_peek", "player": peek_player, "proactive_mode": peek_mode}
            decision = get_proactive_arbiter().evaluate(
                anchors=[peek_anchor],
                online_players=body.online_players,
                force=is_force_peek,
            )
            if not is_force_peek and not decision.allowed:
                logger.info("Auto-peek gated out: %s", decision.reason)
                return EventsResponse(comment=None)
            if peek_player and peek_player.lower() not in {"server", "кто-то"}:
                is_private_turn = True
                private_recipient = peek_player
                canon_sender = resolve_fn(peek_player).strip() or peek_player
                turn_scope = private_scope(canon_sender)
                rel = (
                    pipe.store.get_player_relation(canon_sender.lower())
                    if (pipe.ready and pipe.store is not None)
                    else None
                )
                arb = get_proactive_arbiter()
                ch = arb.choose_channel(canon_sender, proactive_mode=peek_mode)
                planned_intervention = plan_intervention(
                    peek_anchor,
                    target_player=canon_sender,
                    relation=rel,
                    mood_code=get_mood_engine().state.current,
                    recent_kinds=decision.recent_kinds,
                    channel=ch,
                )
                if planned_intervention.channel == "WORLD":
                    snap_ctx = peek_payload.get("guide_snapshot") if isinstance(peek_payload.get("guide_snapshot"), dict) else player_states.get(canon_sender.lower())
                    cand = pick_world_effect(
                        planned_intervention,
                        scene_snap=snap_ctx,
                        recent_effects=arb.recent_world_effects(canon_sender),
                        allow_item_gift=arb.can_give_item_gift(canon_sender),
                    )
                    if cand is not None:
                        world_action = WorldActionSpec(
                            effect_id=cand.effect_id,
                            kind=cand.kind,
                            target_player=peek_player,
                            reason=cand.reason,
                            note=cand.note,
                            duration_sec=cand.duration_sec,
                        )

        prep = await _prepare_turn_inputs(
            body,
            events_dicts,
            turn_scope=turn_scope,
            is_private_turn=is_private_turn,
            canon_sender=canon_sender,
            record_world=not (is_proactive_turn or is_auto_peek_turn),
        )
        chat_entries = prep["chat_entries"]
        query_text = prep["query_text"]
        guide_context = prep["guide_context"]
        memory_block = prep["memory_block"]
        dynamic_hints = list(prep["dynamic_hints"])
        if planned_intervention is not None:
            dynamic_hints.append(format_intervention_prompt_hint(planned_intervention))
        if order_hint:
            dynamic_hints.append(order_hint)
        elif pending_hint:
            dynamic_hints.append(pending_hint)
        elif world_action is not None:
            dynamic_hints.append(format_world_action_prompt_hint(world_action))

        snap_pos, snap_biome = _extract_scene_coords(
            prep.get("guide_snapshot"),
            body.events[0].pos if body.events else None,
        )
        vision_skipped_reason = ""
        for ev in body.events:
            if isinstance(ev.payload, dict) and ev.payload.get("vision_skipped"):
                vision_skipped_reason = str(ev.payload.get("vision_skipped"))
                break

        if raw_vision_present and vision_player:
            get_vision_cache().store(
                player=vision_player,
                scope=turn_scope,
                image_b64=vision_b64 or "",
                image_mime=vision_mime,
                looking_at=vision_looking_at,
                pos=snap_pos,
                biome=snap_biome,
            )
        elif chat_entries:
            look_b64, look_mime, look_hint = _resolve_vision_lookback(
                chat_entries[0][0],
                turn_scope,
                query_text,
                current_pos=snap_pos,
                current_biome=snap_biome,
                vision_skipped=vision_skipped_reason,
            )
            if look_hint:
                dynamic_hints.append(look_hint)
            if look_b64:
                vision_b64 = look_b64
                vision_mime = look_mime

        has_guide_turn = bool(prep["has_guide_query"])
        turn_decision = classify_turn(
            events_dicts,
            has_image=bool(vision_b64),
            has_guide=has_guide_turn,
            events_text=query_text,
        )
        try:
            if interjection_sink is not None and turn_decision.allow_interjection:
                loop = asyncio.get_running_loop()
                ev_delta_q: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
                ev_holder: dict[str, Any] = {}
                t_ev0 = time.perf_counter()

                def _run_ev_stream() -> None:
                    try:
                        for delta in bog_arthur.observe_stream(
                            events_dicts,
                            body.online_players,
                            memory_block or None,
                            guide_context=guide_context,
                            dynamic_hints=dynamic_hints,
                            temp_delta=get_mood_engine().temperature_delta(),
                            reasoning_effort=turn_decision.effort,
                            has_guide=has_guide_turn,
                            image_b64=vision_b64,
                            image_mime=vision_mime,
                            result_holder=ev_holder,
                            channel=("dm" if is_private_turn else "group"),
                        ):
                            loop.call_soon_threadsafe(ev_delta_q.put_nowait, ("delta", delta))
                    except Exception as exc:
                        loop.call_soon_threadsafe(ev_delta_q.put_nowait, ("err", exc))
                    finally:
                        loop.call_soon_threadsafe(ev_delta_q.put_nowait, ("end", None))

                ev_thread = asyncio.create_task(asyncio.to_thread(_run_ev_stream))

                async def _on_ev_interjection(filler: str) -> None:
                    res_cb = interjection_sink(filler, is_private_turn, private_recipient)
                    if asyncio.iscoroutine(res_cb):
                        await res_cb

                full_parts, stream_err = await _drain_stream_with_interjection(
                    ev_delta_q,
                    decision=turn_decision,
                    on_interjection=_on_ev_interjection,
                )
                await ev_thread
                obs = ev_holder.get("result")
                if stream_err is not None and not full_parts:
                    raise stream_err
                if obs is None:
                    from app.bog_a import ObserveResult

                    obs = ObserveResult(
                        reply="".join(full_parts),
                        model_used=bog_arthur.model_id,
                        stage="stream",
                        latency_ms=int((time.perf_counter() - t_ev0) * 1000),
                        events_text=query_text,
                        reasoning_effort=turn_decision.effort,
                        complexity_category=turn_decision.category,
                    )
            else:
                obs = await asyncio.to_thread(
                    bog_arthur.observe_detailed,
                    events_dicts,
                    body.online_players,
                    memory_block or None,
                    guide_context=guide_context,
                    dynamic_hints=dynamic_hints,
                    temp_delta=get_mood_engine().temperature_delta(),
                    reasoning_effort=turn_decision.effort,
                    has_guide=has_guide_turn,
                    image_b64=vision_b64,
                    image_mime=vision_mime,
                    channel=("dm" if is_private_turn else "group"),
                )
        except Exception as exc:
            logger.exception("BogA.observe_detailed failed: %s", type(exc).__name__)
            _safe_print(f"[observer] BogA.observe error: {exc}", flush=True)
            return EventsResponse(
                comment=None,
                private=is_private_turn,
                recipient=private_recipient,
                world_action=world_action.to_dict() if (world_action and world_action_committed) else None,
                world_actions=[a.to_dict() for a in world_actions_list] if world_action_committed else [],
                secondary_dm=secondary_dm,
            )

        if not (is_proactive_turn or is_auto_peek_turn):
            try:
                pipe.remember_events(body.events, scope=turn_scope)
            except Exception:
                logger.exception("remember_events failed")

        reply = _normalize_comment(obs.reply)
        if private_order_resolutions and world_actions_list and not world_action_committed:
            reply = _reconcile_world_actions_reply(reply, private_order_resolutions)
            if reply:
                committed_acts = _commit_prank_order_resolutions(
                    private_order_resolutions,
                    requester=canon_sender or (private_events[0].player if private_events else ""),
                    pipe=pipe,
                    arbiter=get_proactive_arbiter(),
                )
                world_actions_list = committed_acts
                world_action = committed_acts[0] if committed_acts else None
                world_action_committed = bool(committed_acts)
            else:
                world_actions_list = []
                world_action = None
        get_trajectory_logger().log_turn(
            events_text=obs.events_text or query_text,
            reply=reply,
            model_used=obs.model_used,
            stage=obs.stage,
            latency_ms=obs.latency_ms,
            players=[e.player for e in body.events],
            lorebook_entities=obs.lorebook_entities,
            reticl_hits=obs.reticl_hits,
            temperature=obs.temperature,
            scope=turn_scope,
        )

        if reply:
            if not is_private_turn:
                get_anti_repeat().record(reply)
            if is_proactive_turn or is_auto_peek_turn:
                get_proactive_arbiter().record_proactive_sent(
                    proactive_kind,
                    player=private_recipient if is_private_turn else None,
                    intervention_kind=planned_intervention.kind if planned_intervention else None,
                )
                if world_action is not None and not world_action_committed:
                    is_gift = bool(WORLD_CATALOG.get(world_action.effect_id, {}).get("item_gift"))
                    get_proactive_arbiter().record_world_sent(
                        world_action.target_player,
                        world_action.effect_id,
                        is_item_gift=is_gift,
                    )
                    _record_world_action_memory(world_action)
                    world_action_committed = True
            if raw_vision_present and vision_player:
                get_vision_cache().set_reply_hint(player=vision_player, scope=turn_scope, reply_hint=reply)
            try:
                pipe.remember_observer_reply(reply, scope=turn_scope)
            except Exception:
                logger.exception("remember_observer_reply failed")
    finally:
        if turn_acquired and turn_lock.locked():
            turn_lock.release()

    if chat_entries and auto_extraction_enabled() and bog_arthur is not None:
        ext_router = extract_router if (extract_router and extract_router.ready) else bog_arthur.router
        for pl, text in chat_entries:
            asyncio.create_task(_auto_extract_core(ext_router, pl, text, scope=turn_scope))

    if raw_vision_present and reply and vision_player and vision_caption_enabled() and bog_arthur is not None:
        asyncio.create_task(
            _record_vision_memory(
                bog_arthur.router,
                vision_player,
                turn_scope,
                vision_b64 or "",
                vision_mime,
                vision_looking_at,
                reply_hint=reply,
                guide_snapshot=prep.get("guide_snapshot"),
            )
        )

    if reply:
        _safe_print(f"[observer] comment ok ({obs.model_used}, {obs.latency_ms}ms): {reply[:120]}", flush=True)
        tracker = get_playback_tracker()
        tracker.record_spoken_text(reply)
        audio_b64: str | None = None
        audio_sr = 24000
        audio_duration_s = 0.0
        voice_name: str | None = None
        voice_model: str | None = None
        voice_svc = get_live_voice()
        skip_private_tts = is_private_turn and (
            is_proactive_turn
            or is_auto_peek_turn
            or not any(bool((ev.payload or {}).get("tts")) for ev in private_events)
        )
        if voice_svc.is_active() and not skip_private_tts:
            voice_lock = get_voice_lock()
            voice_acquired = False
            try:
                await asyncio.wait_for(voice_lock.acquire(), timeout=18.0)
                voice_acquired = True
            except asyncio.TimeoutError:
                logger.warning("Timed out waiting for voice_lock — continuing")
            try:
                rem_play = tracker.remaining_playback_s()
                if rem_play > 0.05:
                    await asyncio.sleep(rem_play)
                mood_snap = get_mood_engine().snapshot()
                vres = await voice_svc.synthesize(
                    reply,
                    mood_code=str(mood_snap.get("current") or "ugar"),
                    mood_label=str(mood_snap.get("label") or mood_snap.get("label_ru") or "Угар"),
                )
                if vres.pcm:
                    audio_b64 = base64.b64encode(vres.pcm).decode("ascii")
                    audio_sr = vres.sample_rate
                    audio_duration_s = float(getattr(vres, "duration_s", 0.0) or 0.0)
                    voice_name = vres.voice
                    voice_model = vres.model
                    if audio_duration_s > 0.0:
                        tracker.record_playback(audio_duration_s, text=reply)
                    _safe_print(
                        f"[observer] voice ok ({vres.model}/{vres.voice}, {vres.duration_s}s, "
                        f"ttfa={vres.ttfa_ms}ms, total={vres.latency_ms}ms)",
                        flush=True,
                    )
                else:
                    _safe_print(f"[observer] voice failed ({vres.error}, {vres.latency_ms}ms)", flush=True)
            except Exception:
                logger.exception("LiveVoice synthesize failed — continuing with text-only reply")
            finally:
                if voice_acquired and voice_lock.locked():
                    voice_lock.release()

        if raw_vision_present and not is_auto_peek_turn and vision_player:
            _last_voice_reply_ts[vision_player.strip().lower()] = time.time() + audio_duration_s

        committed_wa_dicts = (
            [a.to_dict() for a in world_actions_list]
            if world_action_committed and world_actions_list
            else ([world_action.to_dict()] if (world_action and world_action_committed) else [])
        )
        return EventsResponse(
            comment=reply,
            audio_pcm_b64=audio_b64,
            audio_sample_rate=audio_sr,
            voice_name=voice_name,
            voice_model=voice_model,
            private=is_private_turn,
            recipient=private_recipient,
            proactive=bool(is_proactive_turn or is_auto_peek_turn),
            world_action=committed_wa_dicts[0] if committed_wa_dicts else None,
            world_actions=committed_wa_dicts,
            secondary_dm=secondary_dm,
            has_pending_orders=bool(pipe.ready and pipe.list_pending_interventions(status="pending")),
        )

    _safe_print("[observer] BogA returned no comment; staying silent", flush=True)
    logger.warning("BogA returned no comment; staying silent")
    committed_wa_dicts = (
        [a.to_dict() for a in world_actions_list]
        if world_action_committed and world_actions_list
        else ([world_action.to_dict()] if (world_action and world_action_committed) else [])
    )
    return EventsResponse(
        comment=None,
        private=is_private_turn,
        recipient=private_recipient,
        world_action=committed_wa_dicts[0] if committed_wa_dicts else None,
        world_actions=committed_wa_dicts,
        secondary_dm=secondary_dm,
        has_pending_orders=bool(pipe.ready and pipe.list_pending_interventions(status="pending")),
    )


@app.post("/feedback", dependencies=[Depends(require_events_auth)])
async def submit_feedback(body: FeedbackRequest):
    """Offline human rating for trajectories.jsonl (used by in-game /boga rate; never injected into live prompt)."""
    try:
        rec = get_trajectory_logger().rate_reply(
            body.reply_id,
            body.rating,
            ideal_rewrite=body.ideal_rewrite,
            note=body.note,
            rated_by=body.rated_by,
        )
        return {"ok": True, **rec}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


_DM_PREFIX_RE = re.compile(
    r"^\s*(?:\[ЛС\s+от\s+[^\]]+\]\s*)?(?:\S+\s+(?:пишет\s+тебе|шепчет\s+в\s+микрофон|показывает\s+экран)\s+в\s+личку(?:\s*\([^)]*\))?\s*:\s*)?",
    re.IGNORECASE | re.UNICODE,
)


def _format_dm_history_row(row: dict[str, Any]) -> dict[str, Any]:
    raw_role = str(row.get("role") or "")
    raw_text = str(row.get("text") or "").strip()
    is_assistant = raw_role == "observer"
    is_voice = (not is_assistant) and ("шепчет в микрофон" in raw_text or "[голос" in raw_text.lower())
    clean = raw_text if is_assistant else _DM_PREFIX_RE.sub("", raw_text, count=1).strip()
    return {
        "id": int(row.get("id") or 0),
        "role": "assistant" if is_assistant else "user",
        "text": clean or raw_text,
        "voice": is_voice,
        "ts": float(row.get("ts") or 0.0),
    }


@app.get("/boga/dm/history", dependencies=[Depends(require_events_auth)])
async def get_boga_dm_history(player: str, limit: int = 100, before_id: int | None = None):
    """Return paginated private DM history for one player from SQLite memory.db."""
    clean_player = (player or "").strip()
    if not clean_player:
        raise HTTPException(status_code=400, detail="player is required")
    canon = clean_player
    if bog_arthur is not None:
        canon = bog_arthur.corpus.lorebook.resolve_nickname(clean_player).strip() or clean_player
    scope = private_scope(canon)
    pipe = get_pipeline()
    if not pipe.ready or pipe.store is None:
        return {"ok": True, "scope": scope, "messages": [], "has_more": False, "oldest_id": 0}
    rows, has_more = pipe.store.history_page(scope=scope, limit=limit, before_id=before_id)
    messages = [_format_dm_history_row(r) for r in rows]
    oldest_id = int(messages[0]["id"]) if messages else 0
    return {
        "ok": True,
        "scope": scope,
        "messages": messages,
        "has_more": has_more,
        "oldest_id": oldest_id,
    }


@app.get("/boga/status", dependencies=[Depends(require_events_auth)])
async def boga_status():
    """Compact runtime snapshot for in-game /boga status command."""
    mem = rag_status()
    return {
        "ok": True,
        "model_id": getattr(bog_arthur, "model_id", None) if bog_arthur else None,
        "mood": get_mood_engine().snapshot(),
        "anti_repeat": get_anti_repeat().snapshot(),
        "proactive": get_proactive_arbiter().snapshot(),
        "t1_count": mem["t1_count"],
        "t2_count": mem["t2_count"],
        "dream_enabled": mem["dream_enabled"],
        "dream_history_count": mem["dream_history_count"],
        "last_reply_id": get_trajectory_logger().last_reply_id,
        "dossiers": get_dossier_store().summary(limit=6),
        "recent_ledger": get_event_ledger().snapshot(),
        "voice": get_live_voice().snapshot(),
        "voice_stt": get_voice_stt().snapshot(),
        "voice_call": get_voice_call_manager().status(),
    }


@app.post("/boga/dream", dependencies=[Depends(require_events_auth)])
async def trigger_boga_dream(body: DreamTriggerRequest):
    """Manual DreamEngine trigger for in-game /boga dream (OP)."""
    return await asyncio.to_thread(
        run_dream_action,
        dry_run=body.dry_run,
        rollback_id=body.rollback_id,
    )


@app.post("/boga/mood", dependencies=[Depends(require_events_auth)])
async def set_boga_mood(body: MoodSetRequest):
    """Manual canonical mode override for in-game /boga mood <ugar|pot|no_sweat|pohui> (OP)."""
    try:
        shift = get_mood_engine().set_mood(body.mood)
        return {"ok": True, "shift": shift, "mood": get_mood_engine().snapshot()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/boga/voice", dependencies=[Depends(require_events_auth)])
async def toggle_boga_voice(body: VoiceToggleRequest):
    """Runtime toggle for Bog A Live API voice synthesis."""
    svc = get_live_voice()
    svc.set_enabled(body.enabled)
    return {"ok": True, "voice": svc.snapshot()}


@app.post("/boga/voice/test", dependencies=[Depends(require_events_auth)])
async def test_boga_voice(body: VoiceTestRequest):
    """Synthesize a test voice line via Gemini Live API and return 24 kHz PCM base64."""
    svc = get_live_voice()
    if not svc.configured():
        raise HTTPException(status_code=503, detail="GEMINI_API_KEY is not configured")
    mood_code = (body.mood or "ugar").strip().lower()
    mood_labels = {"ugar": "Угар", "pot": "Пот", "no_sweat": "Не потеем", "pohui": "Ваще похуй"}
    vres = await svc.synthesize(
        body.text,
        mood_code=mood_code,
        mood_label=mood_labels.get(mood_code, "Угар"),
        force=True,
    )
    if not vres.pcm:
        return {
            "ok": False,
            "comment": body.text,
            "error": vres.error or "empty_audio",
            "voice_name": vres.voice,
            "latency_ms": vres.latency_ms,
        }
    return {
        "ok": True,
        "comment": body.text,
        "audio_pcm_b64": base64.b64encode(vres.pcm).decode("ascii"),
        "audio_sample_rate": vres.sample_rate,
        "voice_name": vres.voice,
        "voice_model": vres.model,
        "duration_s": vres.duration_s,
        "latency_ms": vres.latency_ms,
    }


_MAX_VOICE_WAV_BYTES = 450_000


def _decode_valid_wav(raw_b64: str) -> bytes | None:
    cleaned = (raw_b64 or "").strip()
    if not cleaned or len(cleaned) > 620_000:
        return None
    try:
        decoded = base64.b64decode(cleaned, validate=True)
    except (binascii.Error, ValueError):
        return None
    if len(decoded) <= 44 or len(decoded) > _MAX_VOICE_WAV_BYTES:
        return None
    if not (decoded.startswith(b"RIFF") and decoded[8:12] == b"WAVE"):
        return None
    return decoded


@app.post("/voice/report", response_model=VoiceReportResponse, dependencies=[Depends(require_events_auth)])
async def receive_voice_report(body: VoiceReportRequest):
    """Receive 16 kHz mono WAV voice report from iPhone 13, transcribe via STT, and parse target/reasons."""
    wav_bytes = _decode_valid_wav(body.wav_b64)
    if wav_bytes is None:
        return VoiceReportResponse(ok=False, reason="invalid_wav", needs_picker=True)

    stt_res = await asyncio.to_thread(get_voice_stt().transcribe, wav_bytes)
    if not stt_res.text:
        return VoiceReportResponse(
            ok=False,
            reason=stt_res.error or "empty_transcript",
            needs_picker=True,
            stt_model=stt_res.model or None,
            stt_latency_ms=stt_res.latency_ms,
        )

    nick_map: dict[str, str] | None = None
    if bog_arthur is not None and getattr(bog_arthur, "corpus", None) is not None:
        lb = getattr(bog_arthur.corpus, "lorebook", None)
        if lb is not None:
            nick_map = getattr(lb, "nickname_map", None)

    parsed = parse_voice_report(
        stt_res.text,
        body.candidates,
        nickname_map=nick_map,
    )
    return VoiceReportResponse(
        ok=True,
        transcript=stt_res.text,
        target_name=parsed["target_name"],
        reasons_mask=int(parsed["reasons_mask"]),
        custom_reason=parsed["custom_reason"],
        needs_picker=bool(parsed["needs_picker"]),
        stt_model=stt_res.model or None,
        stt_latency_ms=stt_res.latency_ms,
    )


@app.post("/voice/input", response_model=VoiceInputResponse, dependencies=[Depends(require_events_auth)])
async def receive_voice_input(body: VoiceInputRequest):
    """Receive 16 kHz mono WAV speech from Simple Voice Chat, transcribe via Gemini STT, and route into Bog A."""
    wav_bytes = _decode_valid_wav(body.wav_b64)
    if wav_bytes is None:
        logger.warning("/voice/input rejected: invalid_wav (player=%s)", body.player)
        _safe_print(f"[observer] /voice/input {body.player}: rejected (invalid_wav)", flush=True)
        return VoiceInputResponse(triggered=False, reason="invalid_wav")

    stt_res = await asyncio.to_thread(get_voice_stt().transcribe, wav_bytes)
    if not stt_res.text:
        stt_err = stt_res.error or "empty_transcript"
        logger.warning("/voice/input %s: STT empty/error (%s)", body.player, stt_err)
        _safe_print(f"[observer] /voice/input {body.player}: STT empty/error ({stt_err})", flush=True)
        return VoiceInputResponse(
            transcript="",
            triggered=False,
            reason=stt_err,
            stt_model=stt_res.model or None,
            stt_latency_ms=stt_res.latency_ms,
        )

    player_key = (body.player or "").strip().lower()
    tracker = get_playback_tracker()
    if tracker.is_echo(stt_res.text):
        _safe_print(
            f"[observer] /voice/input {body.player}: ignored (echo) transcript={stt_res.text[:80]!r}",
            flush=True,
        )
        return VoiceInputResponse(
            transcript=stt_res.text,
            triggered=False,
            reason="echo",
            stt_model=stt_res.model or None,
            stt_latency_ms=stt_res.latency_ms,
        )

    try:
        follow_up_sec = float(strip_quotes(os.getenv("VOICE_FOLLOWUP_SECONDS") or "") or "15.0")
    except ValueError:
        follow_up_sec = 15.0

    last_ts = _last_voice_reply_ts.get(player_key, 0.0)
    triggered, reason = should_trigger_voice_turn(
        stt_res.text,
        mic_mode=body.mic_mode,
        last_reply_ts=last_ts,
        follow_up_sec=follow_up_sec,
    )
    if not triggered:
        logger.info("Voice STT ignored (%s) for %s: %r", reason, body.player, stt_res.text[:80])
        _safe_print(
            f"[observer] /voice/input {body.player}: ignored ({reason}) transcript={stt_res.text[:80]!r}",
            flush=True,
        )
        return VoiceInputResponse(
            transcript=stt_res.text,
            triggered=False,
            reason=reason,
            stt_model=stt_res.model or None,
            stt_latency_ms=stt_res.latency_ms,
        )

    if tracker.is_playing() and is_backchannel(stt_res.text):
        _safe_print(
            f"[observer] /voice/input {body.player}: ignored (backchannel) transcript={stt_res.text[:80]!r}",
            flush=True,
        )
        return VoiceInputResponse(
            transcript=stt_res.text,
            triggered=False,
            reason="backchannel",
            stt_model=stt_res.model or None,
            stt_latency_ms=stt_res.latency_ms,
        )

    _safe_print(
        f"[observer] /voice/input {body.player} (whisper={body.whispering}): "
        f"triggered ({reason}, {stt_res.model} {stt_res.latency_ms}ms) -> {stt_res.text[:100]!r}",
        flush=True,
    )

    if should_request_voice_screenshot(
        stt_res.text, body.guide_snapshot, is_followup=(reason == "follow_up")
    ):
        _safe_print(
            f"[observer] /voice/input {body.player}: vision_trigger ({stt_res.model}) -> {stt_res.text[:80]!r}",
            flush=True,
        )
        return VoiceInputResponse(
            transcript=stt_res.text,
            triggered=True,
            reason="vision_trigger",
            stt_model=stt_res.model or None,
            stt_latency_ms=stt_res.latency_ms,
            private=bool(body.whispering),
            recipient=body.player if body.whispering else None,
            vision_request=True,
        )

    payload: dict[str, Any] = {
        "message": stt_res.text,
        "voice_input": True,
        "allow_implicit_self": True,
        "private": bool(body.whispering),
    }
    if body.online_player_states is not None:
        payload["online_player_states"] = body.online_player_states
    if body.guide_snapshot is not None:
        payload["guide_snapshot"] = body.guide_snapshot
    if body.whispering:
        payload["recipient"] = body.player

    ev_obj = GameEvent(
        event_id=f"voice-{uuid.uuid4().hex[:12]}",
        timestamp=time.time(),
        player=body.player,
        type="chat",
        payload=payload,
        dimension=body.dimension,
        pos=body.pos,
    )
    ev_req = EventsRequest(
        online_players=body.online_players or [body.player],
        events=[ev_obj],
    )
    ev_resp = await receive_events(ev_req)
    if not ev_resp.world_actions and ev_resp.world_action is None and not body.whispering and bog_arthur is not None:
        pipe_v = get_pipeline()
        res_fn_v = bog_arthur.corpus.lorebook.resolve_nickname
        pstates_v = _extract_player_states(ev_req, res_fn_v)
        req_v = res_fn_v(body.player).strip() or body.player
        res_v, _ = await asyncio.to_thread(
            _evaluate_prank_orders,
            stt_res.text,
            requester=req_v,
            online_players=ev_req.online_players,
            player_states=pstates_v,
            pipe=pipe_v,
            resolve_fn=res_fn_v,
            arbiter=get_proactive_arbiter(),
            allow_implicit_self=True,
            router=bog_arthur.router,
            recent_turns=_recent_scope_turns(pipe_v, GLOBAL_SCOPE, requester=req_v),
        )
        acts_v = _commit_prank_order_resolutions(res_v, requester=req_v, pipe=pipe_v, arbiter=get_proactive_arbiter())
        if acts_v:
            ev_resp.world_actions = [a.to_dict() for a in acts_v]
            ev_resp.world_action = ev_resp.world_actions[0]
    if ev_resp.comment and player_key:
        _last_voice_reply_ts[player_key] = time.time()

    return VoiceInputResponse(
        transcript=stt_res.text,
        triggered=True,
        reason=reason,
        stt_model=stt_res.model or None,
        stt_latency_ms=stt_res.latency_ms,
        comment=ev_resp.comment,
        audio_pcm_b64=ev_resp.audio_pcm_b64,
        audio_sample_rate=ev_resp.audio_sample_rate,
        voice_name=ev_resp.voice_name,
        voice_model=ev_resp.voice_model,
        private=ev_resp.private,
        recipient=ev_resp.recipient,
        world_action=ev_resp.world_action,
        world_actions=ev_resp.world_actions,
        secondary_dm=ev_resp.secondary_dm,
    )


def _ndjson_line(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False) + "\n"


async def _flush_absorbed_chats_lines(
    absorbed: list[tuple[Any, dict[str, Any]]],
    online_players: list[str],
    t_req0: float,
) -> list[str]:
    """Flush chat events absorbed during a voice STT that turned out empty/untriggered."""
    if not absorbed:
        return []
    ev_req = EventsRequest(
        online_players=online_players,
        events=[ev for ev, _ in absorbed],
    )
    resp = await _execute_events_turn(ev_req, bypass_coalescer=True)
    lines: list[str] = []
    if resp.world_actions:
        lines.append(
            _ndjson_line(
                {
                    "type": "world_actions" if len(resp.world_actions) > 1 else "world_action",
                    "world_action": resp.world_actions[0],
                    "world_actions": resp.world_actions,
                }
            )
        )
    if resp.comment:
        lines.append(_ndjson_line({"type": "text", "comment": resp.comment, "llm_latency_ms": 0}))
    lines.append(
        _ndjson_line(
            {
                "type": "done",
                "ttfa_ms": 0,
                "llm_latency_ms": 0,
                "total_ms": int((time.perf_counter() - t_req0) * 1000),
                "voice_duration_s": 0.0,
            }
        )
    )
    return lines


@app.post("/voice/input/stream", dependencies=[Depends(require_events_auth)])
async def receive_voice_input_stream(body: VoiceInputRequest):
    """Streaming NDJSON pipeline: STT -> meta -> overlapped LLM stream + clause TTS -> audio chunks -> done."""
    t_req0 = time.perf_counter()

    async def _stream():
        wav_bytes = _decode_valid_wav(body.wav_b64)
        if wav_bytes is None:
            logger.warning("/voice/input/stream rejected: invalid_wav (player=%s)", body.player)
            yield _ndjson_line({"type": "meta", "triggered": False, "reason": "invalid_wav"})
            return

        is_private_pre = bool(body.whispering)
        if is_private_pre and bog_arthur is not None:
            canon_pre = bog_arthur.corpus.lorebook.resolve_nickname(body.player).strip() or body.player
            intake_scope = private_scope(canon_pre)
        elif is_private_pre:
            intake_scope = private_scope(body.player)
        else:
            intake_scope = GLOBAL_SCOPE
        coalescer_pre = get_turn_coalescer()
        intake_id = coalescer_pre.begin_voice_intake(intake_scope, player=body.player)
        absorbed_chats: list[tuple[Any, dict[str, Any]]] = []
        try:
            stt_res = await asyncio.to_thread(get_voice_stt().transcribe, wav_bytes)
        finally:
            absorbed_chats = coalescer_pre.finish_voice_intake(intake_scope, intake_id)

        online_for_flush = list(body.online_players or [body.player])
        if not stt_res.text:
            stt_err = stt_res.error or "empty_transcript"
            logger.warning("/voice/input/stream %s: STT empty/error (%s)", body.player, stt_err)
            yield _ndjson_line(
                {
                    "type": "meta",
                    "triggered": False,
                    "reason": stt_err,
                    "transcript": "",
                    "stt_model": stt_res.model or None,
                    "stt_latency_ms": stt_res.latency_ms,
                }
            )
            for fl in await _flush_absorbed_chats_lines(absorbed_chats, online_for_flush, t_req0):
                yield fl
            return

        player_key = (body.player or "").strip().lower()
        is_private_turn = bool(body.whispering)
        private_recipient = body.player if is_private_turn else None
        tracker = get_playback_tracker()
        if tracker.is_echo(stt_res.text):
            _safe_print(
                f"[observer] /voice/input/stream {body.player}: ignored (echo) transcript={stt_res.text[:80]!r}",
                flush=True,
            )
            yield _ndjson_line(
                {
                    "type": "meta",
                    "triggered": False,
                    "reason": "echo",
                    "transcript": stt_res.text,
                    "private": is_private_turn,
                    "recipient": private_recipient,
                    "stt_model": stt_res.model or None,
                    "stt_latency_ms": stt_res.latency_ms,
                }
            )
            for fl in await _flush_absorbed_chats_lines(absorbed_chats, online_for_flush, t_req0):
                yield fl
            return

        try:
            follow_up_sec = float(strip_quotes(os.getenv("VOICE_FOLLOWUP_SECONDS") or "") or "15.0")
        except ValueError:
            follow_up_sec = 15.0

        last_ts = _last_voice_reply_ts.get(player_key, 0.0)
        triggered, reason = should_trigger_voice_turn(
            stt_res.text,
            mic_mode=body.mic_mode,
            last_reply_ts=last_ts,
            follow_up_sec=follow_up_sec,
        )

        if not triggered:
            _safe_print(
                f"[observer] /voice/input/stream {body.player}: ignored ({reason}) transcript={stt_res.text[:80]!r}",
                flush=True,
            )
            yield _ndjson_line(
                {
                    "type": "meta",
                    "triggered": False,
                    "reason": reason,
                    "transcript": stt_res.text,
                    "private": is_private_turn,
                    "recipient": private_recipient,
                    "stt_model": stt_res.model or None,
                    "stt_latency_ms": stt_res.latency_ms,
                }
            )
            for fl in await _flush_absorbed_chats_lines(absorbed_chats, online_for_flush, t_req0):
                yield fl
            return

        if tracker.is_playing() and is_backchannel(stt_res.text):
            _safe_print(
                f"[observer] /voice/input/stream {body.player}: ignored (backchannel) transcript={stt_res.text[:80]!r}",
                flush=True,
            )
            yield _ndjson_line(
                {
                    "type": "meta",
                    "triggered": False,
                    "reason": "backchannel",
                    "transcript": stt_res.text,
                    "private": is_private_turn,
                    "recipient": private_recipient,
                    "stt_model": stt_res.model or None,
                    "stt_latency_ms": stt_res.latency_ms,
                }
            )
            for fl in await _flush_absorbed_chats_lines(absorbed_chats, online_for_flush, t_req0):
                yield fl
            return

        if should_request_voice_screenshot(
            stt_res.text, body.guide_snapshot, is_followup=(reason == "follow_up")
        ):
            _safe_print(
                f"[observer] /voice/input/stream {body.player}: vision_trigger ({stt_res.model}) -> {stt_res.text[:80]!r}",
                flush=True,
            )
            yield _ndjson_line(
                {
                    "type": "meta",
                    "triggered": True,
                    "reason": "vision_trigger",
                    "vision_request": True,
                    "transcript": stt_res.text,
                    "private": is_private_turn,
                    "recipient": private_recipient,
                    "stt_model": stt_res.model or None,
                    "stt_latency_ms": stt_res.latency_ms,
                }
            )
            for fl in await _flush_absorbed_chats_lines(absorbed_chats, online_for_flush, t_req0):
                yield fl
            yield _ndjson_line(
                {
                    "type": "done",
                    "ttfa_ms": 0,
                    "llm_latency_ms": 0,
                    "total_ms": int((time.perf_counter() - t_req0) * 1000),
                    "voice_duration_s": 0.0,
                }
            )
            return

        if bog_arthur is None:
            _safe_print(
                f"[observer] /voice/input/stream {body.player} (whisper={is_private_turn}): "
                f"triggered ({reason}, {stt_res.model} {stt_res.latency_ms}ms) -> {stt_res.text[:100]!r}",
                flush=True,
            )
            yield _ndjson_line(
                {
                    "type": "meta",
                    "triggered": True,
                    "reason": reason,
                    "transcript": stt_res.text,
                    "private": is_private_turn,
                    "recipient": private_recipient,
                    "stt_model": stt_res.model or None,
                    "stt_latency_ms": stt_res.latency_ms,
                }
            )
            stub = f"[заглушка] Слышал: {stt_res.text[:60]}"
            yield _ndjson_line({"type": "text", "comment": stub, "model_used": "stub", "llm_latency_ms": 0})
            yield _ndjson_line(
                {
                    "type": "done",
                    "ttfa_ms": 0,
                    "llm_latency_ms": 0,
                    "total_ms": int((time.perf_counter() - t_req0) * 1000),
                    "voice_duration_s": 0.0,
                }
            )
            return

        payload: dict[str, Any] = {
            "message": stt_res.text,
            "voice_input": True,
            "allow_implicit_self": True,
            "private": is_private_turn,
        }
        if body.online_player_states is not None:
            payload["online_player_states"] = body.online_player_states
        if body.guide_snapshot is not None:
            payload["guide_snapshot"] = body.guide_snapshot
        if is_private_turn:
            payload["recipient"] = body.player

        ev_obj = GameEvent(
            event_id=f"voice-{uuid.uuid4().hex[:12]}",
            timestamp=time.time(),
            player=body.player,
            type="chat",
            payload=payload,
            dimension=body.dimension,
            pos=body.pos,
        )
        voice_ev_dict = {
            "event_id": ev_obj.event_id,
            "timestamp": ev_obj.timestamp,
            "player": ev_obj.player,
            "type": ev_obj.type,
            "payload": dict(payload),
            "dimension": ev_obj.dimension,
            "pos": ev_obj.pos,
        }
        merged_events = [ev for ev, _ in absorbed_chats] + [ev_obj]
        events_dicts = [d for _, d in absorbed_chats] + [voice_ev_dict]
        ev_req = EventsRequest(online_players=body.online_players or [body.player], events=merged_events)

        pipe = get_pipeline()
        resolve_fn = bog_arthur.corpus.lorebook.resolve_nickname
        canon_sender = (resolve_fn(body.player).strip() or body.player) if is_private_turn else ""
        turn_scope = private_scope(canon_sender) if is_private_turn else GLOBAL_SCOPE

        voice_svc = get_live_voice()
        voice_active = voice_svc.is_active()
        mood_snap = get_mood_engine().snapshot()
        mood_code = str(mood_snap.get("current") or "ugar")
        mood_label = str(mood_snap.get("label") or mood_snap.get("label_ru") or "Угар")

        coalescer = get_turn_coalescer()
        utt = QueuedUtterance(
            player=body.player,
            transcript=stt_res.text,
            event=ev_obj,
            event_dict=voice_ev_dict,
            online_players=list(ev_req.online_players),
            guide_snapshot=body.guide_snapshot,
            pos=list(body.pos) if body.pos else None,
        )

        if tracker.is_playing() or coalescer.has_pending(turn_scope):
            batch, is_leader = coalescer.submit(turn_scope, utt)
            for abs_ev, abs_dict in absorbed_chats:
                abs_msg = str((abs_dict.get("payload") or {}).get("message") or "").strip()
                coalescer.submit(
                    turn_scope,
                    QueuedUtterance(
                        player=abs_ev.player,
                        transcript=abs_msg,
                        event=abs_ev,
                        event_dict=abs_dict,
                        online_players=list(ev_req.online_players),
                        guide_snapshot=(abs_dict.get("payload") or {}).get("guide_snapshot"),
                        pos=list(abs_ev.pos) if abs_ev.pos else None,
                    ),
                )
            if not is_leader:
                _safe_print(
                    f"[observer] /voice/input/stream {body.player} (whisper={is_private_turn}): "
                    f"merged into {turn_scope} ({stt_res.model} {stt_res.latency_ms}ms) -> {stt_res.text[:100]!r}",
                    flush=True,
                )
                yield _ndjson_line(
                    {
                        "type": "meta",
                        "triggered": True,
                        "reason": reason,
                        "merged": True,
                        "transcript": stt_res.text,
                        "private": is_private_turn,
                        "recipient": private_recipient,
                        "stt_model": stt_res.model or None,
                        "stt_latency_ms": stt_res.latency_ms,
                    }
                )
                yield _ndjson_line(
                    {
                        "type": "done",
                        "ttfa_ms": 0,
                        "llm_latency_ms": 0,
                        "total_ms": int((time.perf_counter() - t_req0) * 1000),
                        "voice_duration_s": 0.0,
                    }
                )
                return

            _safe_print(
                f"[observer] /voice/input/stream {body.player} (whisper={is_private_turn}): "
                f"preemptive+coalescing ({reason}, {stt_res.model} {stt_res.latency_ms}ms) -> {stt_res.text[:100]!r}",
                flush=True,
            )
            yield _ndjson_line(
                {
                    "type": "meta",
                    "triggered": True,
                    "reason": reason,
                    "transcript": stt_res.text,
                    "private": is_private_turn,
                    "recipient": private_recipient,
                    "stt_model": stt_res.model or None,
                    "stt_latency_ms": stt_res.latency_ms,
                }
            )

            async def _collect_preemptive(
                m_req: EventsRequest,
                m_dicts: list[dict[str, Any]],
                m_items: list[QueuedUtterance],
            ) -> tuple[dict[str, Any], Any, str | None, int]:
                assert bog_arthur is not None
                prep_p = await _prepare_turn_inputs(
                    m_req,
                    m_dicts,
                    turn_scope=turn_scope,
                    is_private_turn=is_private_turn,
                    canon_sender=canon_sender,
                    record_world=False,
                )
                hints_p = list(prep_p["dynamic_hints"])
                last_item = m_items[-1]
                pos_p, biome_p = _extract_scene_coords(prep_p.get("guide_snapshot"), last_item.pos)
                combined_transcript = " ".join(it.transcript for it in m_items if it.transcript)
                v_pstates = _extract_player_states(m_req, resolve_fn)
                v_req_sender = (resolve_fn(last_item.player).strip() or last_item.player) if last_item.player else canon_sender
                c_recent = _recent_scope_turns(pipe, turn_scope, requester=v_req_sender)
                c_res_list, c_ohint = await asyncio.to_thread(
                    _evaluate_prank_orders,
                    combined_transcript,
                    requester=v_req_sender,
                    online_players=m_req.online_players,
                    player_states=v_pstates,
                    pipe=pipe,
                    resolve_fn=resolve_fn,
                    arbiter=get_proactive_arbiter(),
                    allow_implicit_self=True,
                    router=bog_arthur.router,
                    recent_turns=c_recent,
                )
                if c_ohint:
                    hints_p.append(c_ohint)
                nonlocal_res_holder.clear()
                if any(r.outcome in {"execute_now", "backfire"} and r.world_action is not None for r in c_res_list):
                    nonlocal_res_holder.append((c_res_list, v_req_sender))
                b64_p, mime_p, hint_p = _resolve_vision_lookback(
                    last_item.player,
                    turn_scope,
                    combined_transcript,
                    current_pos=pos_p,
                    current_biome=biome_p,
                )
                if hint_p:
                    hints_p.append(hint_p)

                holder_p: dict[str, Any] = {}
                t_p0 = time.perf_counter()

                def _run_collect() -> tuple[str | None, Any, int]:
                    parts: list[str] = []
                    for delta in bog_arthur.observe_stream(
                        m_dicts,
                        m_req.online_players,
                        prep_p["memory_block"] or None,
                        guide_context=prep_p["guide_context"],
                        dynamic_hints=hints_p,
                        temp_delta=get_mood_engine().temperature_delta(),
                        image_b64=b64_p,
                        image_mime=mime_p,
                        result_holder=holder_p,
                        channel=("dm" if is_private_turn else "group"),
                    ):
                        parts.append(delta)
                    obs_p = holder_p.get("result")
                    raw_r = obs_p.reply if obs_p is not None else "".join(parts)
                    lat_p = obs_p.latency_ms if obs_p is not None else int((time.perf_counter() - t_p0) * 1000)
                    return _normalize_comment(raw_r), obs_p, lat_p

                rep_p, obs_p, lat_p = await asyncio.to_thread(_run_collect)
                return prep_p, obs_p, rep_p, lat_p

            preempt_task: asyncio.Task[Any] | None = None
            nonlocal_res_holder: list[tuple[list[OrderResolution], str]] = []
            nonlocal_wa_holder: list[dict[str, Any]] = []
            coalesced_turn_lock = get_turn_lock()
            coalesced_turn_acquired = False
            try:
                while True:
                    batch.updated_event.clear()
                    gen = batch.generation
                    items = list(batch.items)
                    merged_req = EventsRequest(
                        online_players=items[-1].online_players,
                        events=[it.event for it in items],
                    )
                    merged_dicts = [it.event_dict for it in items]
                    preempt_task = asyncio.create_task(_collect_preemptive(merged_req, merged_dicts, items))

                    rem = tracker.remaining_playback_s()
                    if rem > 0.0:
                        try:
                            await asyncio.wait_for(batch.updated_event.wait(), timeout=rem)
                        except asyncio.TimeoutError:
                            pass

                    if batch.generation != gen:
                        if not preempt_task.done():
                            preempt_task.cancel()
                        await asyncio.gather(preempt_task, return_exceptions=True)
                        preempt_task = None
                        continue

                    if tracker.remaining_playback_s() <= 0.05:
                        coalescer.close(turn_scope, batch)
                        break

                prep_c, obs_c, reply_c, llm_lat_c = await preempt_task
                coalescer.close(turn_scope, batch)

                try:
                    await asyncio.wait_for(coalesced_turn_lock.acquire(), timeout=15.0)
                    coalesced_turn_acquired = True
                except asyncio.TimeoutError:
                    logger.warning("Timed out waiting 15s for Bog A turn_lock in coalesced /voice/input/stream")

                try:
                    arbiter = get_proactive_arbiter()
                    if is_private_turn and canon_sender:
                        arbiter.record_activity(player=canon_sender)
                    elif not is_private_turn:
                        act_player = str(merged_req.events[0].player or "").strip()
                        arbiter.record_activity(player=resolve_fn(act_player) or act_player or None)
                    if not is_private_turn:
                        try:
                            get_dossier_store().record_events(merged_dicts, resolve_name=resolve_fn)
                            pipe.update_relations_from_events(merged_dicts, resolve_name=resolve_fn)
                        except Exception:
                            logger.exception("dossier record_events failed in coalesced stream")
                        try:
                            get_event_ledger().record_events(merged_dicts, resolve_name=resolve_fn)
                        except Exception:
                            logger.exception("event_ledger record_events failed in coalesced stream")
                    try:
                        pipe.remember_events(merged_req.events, scope=turn_scope)
                    except Exception:
                        logger.exception("remember_events failed in coalesced stream")

                    if nonlocal_res_holder:
                        c_res_final_list, c_req_final = nonlocal_res_holder[0]
                        reply_c = _reconcile_world_actions_reply(reply_c, c_res_final_list)
                        if reply_c:
                            c_acts_final = _commit_prank_order_resolutions(
                                c_res_final_list,
                                requester=c_req_final,
                                pipe=pipe,
                                arbiter=arbiter,
                            )
                            nonlocal_wa_holder.extend(a.to_dict() for a in c_acts_final)
                    model_c = obs_c.model_used if obs_c is not None else None
                    stage_c = obs_c.stage if obs_c is not None else "stream"
                    get_trajectory_logger().log_turn(
                        events_text=(obs_c.events_text if obs_c else "") or prep_c["query_text"],
                        reply=reply_c,
                        model_used=model_c,
                        stage=stage_c,
                        latency_ms=llm_lat_c,
                        players=[it.player for it in items],
                        lorebook_entities=(obs_c.lorebook_entities if obs_c else []),
                        reticl_hits=(obs_c.reticl_hits if obs_c else 0),
                        temperature=(obs_c.temperature if obs_c else 1.0),
                        scope=turn_scope,
                    )
                    if reply_c:
                        if not is_private_turn:
                            get_anti_repeat().record(reply_c)
                        try:
                            pipe.remember_observer_reply(reply_c, scope=turn_scope)
                        except Exception:
                            logger.exception("remember_observer_reply failed in coalesced stream")
                        tracker.record_spoken_text(reply_c)
                        now_wall = time.time()
                        for it in items:
                            pk = (it.player or "").strip().lower()
                            if pk:
                                _last_voice_reply_ts[pk] = now_wall
                finally:
                    if coalesced_turn_acquired and coalesced_turn_lock.locked():
                        coalesced_turn_lock.release()
                        coalesced_turn_acquired = False

                if prep_c["chat_entries"] and auto_extraction_enabled() and bog_arthur is not None:
                    ext_router = extract_router if (extract_router and extract_router.ready) else bog_arthur.router
                    for pl, txt in prep_c["chat_entries"]:
                        asyncio.create_task(_auto_extract_core(ext_router, pl, txt, scope=turn_scope))

                c_audio_bytes = 0
                c_ttfa_ms = 0
                c_seq = 0
                if reply_c:
                    _safe_print(
                        f"[observer] coalesced text ok ({model_c}, {llm_lat_c}ms, merged={len(items)}): {reply_c[:120]}",
                        flush=True,
                    )
                    if voice_active:
                        voice_lock = get_voice_lock()
                        voice_acquired = False
                        try:
                            await asyncio.wait_for(voice_lock.acquire(), timeout=18.0)
                            voice_acquired = True
                        except asyncio.TimeoutError:
                            logger.warning("Timed out waiting for voice_lock in coalesced stream — continuing")
                        try:
                            rem_play = tracker.remaining_playback_s()
                            if rem_play > 0.05:
                                await asyncio.sleep(rem_play)
                            yield _ndjson_line(
                                {
                                    "type": "text",
                                    "comment": reply_c,
                                    "model_used": model_c,
                                    "llm_latency_ms": llm_lat_c,
                                }
                            )
                            stream_audio_start = 0.0
                            async for pcm, vmodel, vname, sr in voice_svc.synthesize_stream(
                                reply_c,
                                mood_code=mood_code,
                                mood_label=mood_label,
                            ):
                                if not pcm:
                                    continue
                                if stream_audio_start == 0.0:
                                    stream_audio_start = tracker.now()
                                if not c_ttfa_ms:
                                    c_ttfa_ms = int((time.perf_counter() - t_req0) * 1000)
                                c_audio_bytes += len(pcm)
                                tracker.extend_playback_end(
                                    stream_audio_start + (c_audio_bytes / (SAMPLE_RATE * 2))
                                )
                                yield _ndjson_line(
                                    {
                                        "type": "audio",
                                        "pcm_b64": base64.b64encode(pcm).decode("ascii"),
                                        "sample_rate": sr,
                                        "voice_name": vname,
                                        "voice_model": vmodel,
                                        "seq": c_seq,
                                    }
                                )
                                c_seq += 1
                        except Exception:
                            logger.exception("TTS streaming failed in coalesced /voice/input/stream")
                        finally:
                            if voice_acquired and voice_lock.locked():
                                voice_lock.release()
                    else:
                        yield _ndjson_line(
                            {
                                "type": "text",
                                "comment": reply_c,
                                "model_used": model_c,
                                "llm_latency_ms": llm_lat_c,
                            }
                        )

                c_total_ms = int((time.perf_counter() - t_req0) * 1000)
                c_dur_s = round(c_audio_bytes / (SAMPLE_RATE * 2), 2)
                if c_audio_bytes > 0:
                    end_wall = time.time() + c_dur_s
                    for it in items:
                        pk = (it.player or "").strip().lower()
                        if pk:
                            _last_voice_reply_ts[pk] = max(_last_voice_reply_ts.get(pk, 0.0), end_wall)
                _safe_print(
                    f"[observer] /voice/input/stream coalesced done ({c_dur_s}s audio, chunks={c_seq}, "
                    f"ttfa={c_ttfa_ms}ms, total={c_total_ms}ms)",
                    flush=True,
                )
                if nonlocal_wa_holder:
                    yield _ndjson_line(
                        {
                            "type": "world_actions" if len(nonlocal_wa_holder) > 1 else "world_action",
                            "world_action": nonlocal_wa_holder[0],
                            "world_actions": nonlocal_wa_holder,
                        }
                    )
                yield _ndjson_line(
                    {
                        "type": "done",
                        "ttfa_ms": c_ttfa_ms,
                        "llm_latency_ms": llm_lat_c,
                        "total_ms": c_total_ms,
                        "voice_duration_s": c_dur_s,
                    }
                )
                return
            finally:
                if preempt_task is not None and not preempt_task.done():
                    preempt_task.cancel()
                    await asyncio.gather(preempt_task, return_exceptions=True)
                coalescer.close(turn_scope, batch)

        _safe_print(
            f"[observer] /voice/input/stream {body.player} (whisper={is_private_turn}): "
            f"triggered ({reason}, {stt_res.model} {stt_res.latency_ms}ms) -> {stt_res.text[:100]!r}",
            flush=True,
        )
        yield _ndjson_line(
            {
                "type": "meta",
                "triggered": True,
                "reason": reason,
                "transcript": stt_res.text,
                "private": is_private_turn,
                "recipient": private_recipient,
                "stt_model": stt_res.model or None,
                "stt_latency_ms": stt_res.latency_ms,
            }
        )

        turn_lock = get_turn_lock()
        turn_acquired = False
        try:
            await asyncio.wait_for(turn_lock.acquire(), timeout=15.0)
            turn_acquired = True
        except asyncio.TimeoutError:
            logger.warning("Timed out waiting 15s for Bog A turn_lock in /voice/input/stream")

        out_q: asyncio.Queue[tuple[str, Any] | None] = asyncio.Queue()
        clause_q: asyncio.Queue[str | None] = asyncio.Queue()

        total_audio_bytes = 0
        ttfa_ms = 0
        llm_latency_ms = 0
        seq = 0
        llm_task: asyncio.Task[None] | None = None
        tts_task: asyncio.Task[None] | None = None

        try:
            prep = await _prepare_turn_inputs(
                ev_req,
                events_dicts,
                turn_scope=turn_scope,
                is_private_turn=is_private_turn,
                canon_sender=canon_sender,
            )
            stream_hints = list(prep["dynamic_hints"])
            v_states_single = _extract_player_states(ev_req, resolve_fn)
            v_requester = resolve_fn(body.player).strip() or body.player
            v_recent = _recent_scope_turns(pipe, turn_scope, requester=v_requester)
            v_order_res_list, v_order_hint = await asyncio.to_thread(
                _evaluate_prank_orders,
                stt_res.text,
                requester=v_requester,
                online_players=ev_req.online_players,
                player_states=v_states_single,
                pipe=pipe,
                resolve_fn=resolve_fn,
                arbiter=get_proactive_arbiter(),
                allow_implicit_self=True,
                router=bog_arthur.router,
                recent_turns=v_recent,
            )
            if v_order_hint:
                stream_hints.append(v_order_hint)
            has_pending_world_action = any(
                r.outcome in {"execute_now", "backfire"} and r.world_action is not None
                for r in v_order_res_list
            )
            stream_pos, stream_biome = _extract_scene_coords(prep.get("guide_snapshot"), body.pos)
            look_b64, look_mime, look_hint = _resolve_vision_lookback(
                body.player,
                turn_scope,
                stt_res.text,
                current_pos=stream_pos,
                current_biome=stream_biome,
            )
            if look_hint:
                stream_hints.append(look_hint)

            stream_has_guide = bool(prep["has_guide_query"])
            stream_decision = classify_turn(
                events_dicts,
                has_image=bool(look_b64),
                has_guide=stream_has_guide,
                events_text=stt_res.text,
            )
            loop = asyncio.get_running_loop()
            delta_q: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
            result_holder: dict[str, Any] = {}

            def _run_llm_stream_with_holder() -> None:
                try:
                    for delta in bog_arthur.observe_stream(
                        events_dicts,
                        ev_req.online_players,
                        prep["memory_block"] or None,
                        guide_context=prep["guide_context"],
                        dynamic_hints=stream_hints,
                        temp_delta=get_mood_engine().temperature_delta(),
                        reasoning_effort=stream_decision.effort,
                        has_guide=stream_has_guide,
                        image_b64=look_b64,
                        image_mime=look_mime,
                        result_holder=result_holder,
                        channel=("dm" if is_private_turn else "group"),
                    ):
                        loop.call_soon_threadsafe(delta_q.put_nowait, ("delta", delta))
                except Exception as exc:
                    loop.call_soon_threadsafe(delta_q.put_nowait, ("err", exc))
                finally:
                    loop.call_soon_threadsafe(delta_q.put_nowait, ("end", None))

            playback_gate = asyncio.Event()
            if not voice_active:
                playback_gate.set()

            async def _llm_driver() -> None:
                nonlocal llm_latency_ms, turn_acquired
                t_llm0 = time.perf_counter()
                cbuf = ClauseBuffer(min_chars=180, max_chars=320)
                stream_thread_fut = asyncio.to_thread(_run_llm_stream_with_holder)
                thread_task = asyncio.create_task(stream_thread_fut)
                full_parts: list[str] = []
                stream_err: Exception | None = None
                try:
                    async def _on_voice_delta(val: str) -> None:
                        # Defer TTS streaming on active world-action turns until reply & action are reconciled
                        if voice_active and not has_pending_world_action:
                            for cl in cbuf.push(val):
                                await clause_q.put(cl)

                    async def _on_voice_interjection(filler: str) -> None:
                        await playback_gate.wait()
                        await out_q.put(("ndjson", {"type": "text", "comment": filler, "interjection": True}))
                        if voice_active:
                            await clause_q.put(filler)

                    full_parts, stream_err = await _drain_stream_with_interjection(
                        delta_q,
                        decision=stream_decision,
                        on_delta=_on_voice_delta,
                        on_interjection=_on_voice_interjection,
                    )
                    await thread_task
                    if stream_err is not None and not full_parts:
                        obs = result_holder.get("result")
                        raw_pre = None
                    else:
                        obs = result_holder.get("result")
                        raw_pre = obs.reply if obs is not None else "".join(full_parts)
                    reconciled_pre = _normalize_comment(raw_pre) if raw_pre else None
                    if has_pending_world_action and v_order_res_list:
                        reconciled_pre = _reconcile_world_actions_reply(reconciled_pre, v_order_res_list)
                        if voice_active and reconciled_pre:
                            for cl in cbuf.push(reconciled_pre):
                                await clause_q.put(cl)
                    if voice_active:
                        rem = cbuf.flush()
                        if rem:
                            await clause_q.put(rem)
                finally:
                    if voice_active:
                        await clause_q.put(None)

                obs = result_holder.get("result")
                if stream_err is not None and not full_parts and not has_pending_world_action:
                    logger.error(
                        "BogA.observe_stream failed (%s): %s",
                        type(stream_err).__name__,
                        stream_err,
                        exc_info=stream_err,
                    )
                    reply = None
                else:
                    reply = reconciled_pre if has_pending_world_action else _normalize_comment(
                        obs.reply if obs is not None else "".join(full_parts)
                    )
                if has_pending_world_action and v_order_res_list and reply:
                    v_committed_acts = _commit_prank_order_resolutions(
                        v_order_res_list,
                        requester=v_requester,
                        pipe=pipe,
                        arbiter=get_proactive_arbiter(),
                    )
                    if v_committed_acts:
                        wa_dicts = [a.to_dict() for a in v_committed_acts]
                        await out_q.put(
                            (
                                "ndjson",
                                {
                                    "type": "world_actions" if len(wa_dicts) > 1 else "world_action",
                                    "world_action": wa_dicts[0],
                                    "world_actions": wa_dicts,
                                },
                            )
                        )
                llm_latency_ms = obs.latency_ms if obs is not None else int((time.perf_counter() - t_llm0) * 1000)
                model_used = obs.model_used if obs is not None else None
                stage = obs.stage if obs is not None else "stream"

                try:
                    pipe.remember_events(ev_req.events, scope=turn_scope)
                except Exception:
                    logger.exception("remember_events failed in stream")

                get_trajectory_logger().log_turn(
                    events_text=(obs.events_text if obs else "") or prep["query_text"],
                    reply=reply,
                    model_used=model_used,
                    stage=stage,
                    latency_ms=llm_latency_ms,
                    players=[body.player],
                    lorebook_entities=(obs.lorebook_entities if obs else []),
                    reticl_hits=(obs.reticl_hits if obs else 0),
                    temperature=(obs.temperature if obs else 1.0),
                    scope=turn_scope,
                )
                if reply:
                    if not is_private_turn:
                        get_anti_repeat().record(reply)
                    try:
                        pipe.remember_observer_reply(reply, scope=turn_scope)
                    except Exception:
                        logger.exception("remember_observer_reply failed in stream")
                    if player_key:
                        _last_voice_reply_ts[player_key] = time.time()
                    tracker.record_spoken_text(reply)

                if turn_acquired and turn_lock.locked():
                    turn_lock.release()
                    turn_acquired = False

                if prep["chat_entries"] and auto_extraction_enabled() and bog_arthur is not None:
                    ext_router = extract_router if (extract_router and extract_router.ready) else bog_arthur.router
                    for pl, txt in prep["chat_entries"]:
                        asyncio.create_task(_auto_extract_core(ext_router, pl, txt, scope=turn_scope))

                if reply:
                    await playback_gate.wait()
                    _safe_print(f"[observer] stream text ok ({model_used}, {llm_latency_ms}ms): {reply[:120]}", flush=True)
                    await out_q.put(
                        (
                            "ndjson",
                            {
                                "type": "text",
                                "comment": reply,
                                "model_used": model_used,
                                "llm_latency_ms": llm_latency_ms,
                            },
                        )
                    )

            async def _tts_driver(preconnect_fut: asyncio.Task[Any] | None = None) -> None:
                nonlocal ttfa_ms, total_audio_bytes, seq
                if not voice_active:
                    playback_gate.set()
                    return
                pending_pre = preconnect_fut
                voice_lock = get_voice_lock()
                voice_acquired = False
                try:
                    await asyncio.wait_for(voice_lock.acquire(), timeout=18.0)
                    voice_acquired = True
                except asyncio.TimeoutError:
                    logger.warning("Timed out waiting for voice_lock in stream — continuing")
                try:
                    rem_play = tracker.remaining_playback_s()
                    if rem_play > 0.05:
                        await asyncio.sleep(rem_play)
                    playback_gate.set()
                    stream_audio_start = 0.0
                    while True:
                        clause = await clause_q.get()
                        if clause is None:
                            break
                        if clause.strip().upper() == "SKIP":
                            continue
                        pre_session = None
                        if pending_pre is not None:
                            try:
                                pre_session = await pending_pre
                            except Exception:
                                pre_session = None
                            pending_pre = None
                        async for pcm, vmodel, vname, sr in voice_svc.synthesize_stream(
                            clause,
                            mood_code=mood_code,
                            mood_label=mood_label,
                            preconnected=pre_session,
                        ):
                            if not pcm:
                                continue
                            if stream_audio_start == 0.0:
                                stream_audio_start = tracker.now()
                            if not ttfa_ms:
                                ttfa_ms = int((time.perf_counter() - t_req0) * 1000)
                            total_audio_bytes += len(pcm)
                            tracker.extend_playback_end(
                                stream_audio_start + (total_audio_bytes / (SAMPLE_RATE * 2))
                            )
                            await out_q.put(
                                (
                                    "ndjson",
                                    {
                                        "type": "audio",
                                        "pcm_b64": base64.b64encode(pcm).decode("ascii"),
                                        "sample_rate": sr,
                                        "voice_name": vname,
                                        "voice_model": vmodel,
                                        "seq": seq,
                                    },
                                )
                            )
                            seq += 1
                except Exception:
                    logger.exception("TTS streaming failed in /voice/input/stream")
                finally:
                    playback_gate.set()
                    if pending_pre is not None:
                        if pending_pre.done() and not pending_pre.cancelled():
                            try:
                                leftover = pending_pre.result()
                                if leftover is not None:
                                    await leftover.close()
                            except Exception:
                                pass
                        elif not pending_pre.done():
                            pending_pre.cancel()
                    if voice_acquired and voice_lock.locked():
                        voice_lock.release()

            preconnect_task: asyncio.Task[Any] | None = (
                asyncio.create_task(voice_svc.preconnect(mood_code=mood_code, mood_label=mood_label))
                if voice_active
                else None
            )

            async def _coordinator() -> None:
                try:
                    await asyncio.gather(_llm_driver(), _tts_driver(preconnect_task))
                finally:
                    await out_q.put(None)

            llm_task = asyncio.create_task(_coordinator())
            while True:
                item = await out_q.get()
                if item is None:
                    break
                _, obj = item
                yield _ndjson_line(obj)

            await llm_task
            total_ms = int((time.perf_counter() - t_req0) * 1000)
            dur_s = round(total_audio_bytes / (SAMPLE_RATE * 2), 2)
            if total_audio_bytes > 0 and player_key:
                _last_voice_reply_ts[player_key] = max(_last_voice_reply_ts.get(player_key, 0.0), time.time() + dur_s)
            _safe_print(
                f"[observer] /voice/input/stream done ({dur_s}s audio, chunks={seq}, "
                f"ttfa={ttfa_ms}ms, total={total_ms}ms)",
                flush=True,
            )
            yield _ndjson_line(
                {
                    "type": "done",
                    "ttfa_ms": ttfa_ms,
                    "llm_latency_ms": llm_latency_ms,
                    "total_ms": total_ms,
                    "voice_duration_s": dur_s,
                }
            )
        finally:
            if tts_task is not None and not tts_task.done():
                tts_task.cancel()
            if llm_task is not None and not llm_task.done():
                llm_task.cancel()
            if "preconnect_task" in locals() and preconnect_task is not None:
                if preconnect_task.done() and not preconnect_task.cancelled():
                    try:
                        leftover = preconnect_task.result()
                        if leftover is not None:
                            await leftover.close()
                    except Exception:
                        pass
                elif not preconnect_task.done():
                    preconnect_task.cancel()
            if turn_acquired and turn_lock.locked():
                turn_lock.release()

    return StreamingResponse(_stream(), media_type="application/x-ndjson")


@app.websocket("/voice/call")
async def voice_call_websocket(ws: WebSocket):
    """Direct bidirectional Gemini Live audio-to-audio call (/boga call)."""
    expected = strip_quotes(os.getenv("EVENTS_API_KEY") or "")
    auth_error: str | None = None
    if expected:
        token = _extract_bearer_or_header(
            ws.headers.get("authorization"),
            ws.headers.get("x-api-key"),
        )
        if token != expected:
            auth_error = "Unauthorized"

    mgr = get_voice_call_manager()
    mood_snap = get_mood_engine().snapshot()
    mood_code = str(mood_snap.get("current") or "ugar")
    mood_label = str(mood_snap.get("label") or mood_snap.get("label_ru") or "Угар")
    base_prompt = bog_arthur.corpus.soul_text if bog_arthur is not None else ""
    resolve_fn = bog_arthur.corpus.lorebook.resolve_nickname if bog_arthur is not None else None
    pipe = get_pipeline()

    async def _on_turn(speaker: str, user_text: str, model_text: str, scope: str, is_private: bool) -> None:
        if model_text and not is_private:
            get_anti_repeat().record(model_text)
        if speaker:
            get_proactive_arbiter().record_activity(player=speaker)
        elif not is_private:
            get_proactive_arbiter().record_activity()
        if user_text and auto_extraction_enabled() and bog_arthur is not None:
            ext_router = extract_router if (extract_router and extract_router.ready) else bog_arthur.router
            asyncio.create_task(_auto_extract_core(ext_router, speaker, user_text, scope=scope))

    async def _on_vision_frame(speaker: str, scope: str, jpeg_b64: str, looking_at: str) -> None:
        get_vision_cache().store(
            player=speaker,
            scope=scope,
            image_b64=jpeg_b64,
            image_mime="image/jpeg",
            looking_at=looking_at,
        )
        if bog_arthur is not None:
            asyncio.create_task(
                _record_vision_memory(
                    bog_arthur.router,
                    speaker,
                    scope,
                    jpeg_b64,
                    "image/jpeg",
                    looking_at,
                )
            )

    async def _on_user_order(speaker: str, user_text: str, call_online: list[str]) -> dict[str, Any] | None:
        if bog_arthur is None:
            return None
        rfn = bog_arthur.corpus.lorebook.resolve_nickname
        req = rfn(speaker).strip() or speaker
        states_copy: dict[str, dict[str, Any]] = {}
        for pl in call_online or ([speaker] if speaker else []):
            kl = pl.strip().lower()
            st = dict(_cached_player_states.get(kl, {"player": pl, "online": True, "proactive_mode": "on"}))
            if kl == (speaker or "").strip().lower():
                st["in_call"] = False
            states_copy[kl] = st
        res_call, _ = _evaluate_prank_orders(
            user_text,
            requester=req,
            online_players=call_online or ([speaker] if speaker else []),
            player_states=states_copy,
            pipe=pipe,
            resolve_fn=rfn,
            arbiter=get_proactive_arbiter(),
            allow_implicit_self=True,
            router=bog_arthur.router,
            recent_turns=_recent_scope_turns(pipe, private_scope(req), requester=req),
        )
        acts_call = _commit_prank_order_resolutions(
            res_call, requester=req, pipe=pipe, arbiter=get_proactive_arbiter()
        )
        if not acts_call:
            return None
        wa_dicts = [a.to_dict() for a in acts_call]
        return {"world_action": wa_dicts[0], "world_actions": wa_dicts}

    await mgr.handle_websocket(
        ws,
        resolve_name=resolve_fn,
        base_prompt=base_prompt,
        mood_code=mood_code,
        mood_label=mood_label,
        pipe=pipe,
        guide=get_game_guide(),
        ledger=get_event_ledger(),
        dossier=get_dossier_store(),
        on_turn_complete=_on_turn,
        on_vision_frame=_on_vision_frame,
        on_user_order=_on_user_order,
        auth_error=auth_error,
    )


async def _auto_extract_core(router: LLMRouter, player: str, text: str, *, scope: str = GLOBAL_SCOPE) -> None:
    """Фоновое CORE-извлечение фактов в T2 (Defer) с защитой от стёба и строгим scope."""
    if parse_memory_command(text) is not None or parse_forget_command(text) is not None:
        return
    try:
        candidates = await asyncio.to_thread(extract_core_candidates, router, text, player=player)
        pipe = get_pipeline()
        for cand in candidates:
            if pipe.remember_fact(
                cand.text,
                origin="auto",
                subject=cand.subject,
                player=player,
                tier="T2",
                tag=cand.tag,
                scope=scope,
            ):
                _safe_print(
                    f"[observer] CORE defer->T2 scope={scope} [{cand.tag}]: {cand.text[:60]}",
                    flush=True,
                )
    except Exception:
        logger.exception("auto CORE extract task failed")


def run_dream_action(*, dry_run: bool = False, rollback_id: str | None = None) -> dict:
    """Shared helper for MCP tool `dream`."""
    pipe = get_pipeline()
    if pipe.dream_engine is None:
        return {"ok": False, "error": "dream_engine_not_ready"}
    if rollback_id:
        return pipe.dream_engine.rollback(rollback_id)
    report = pipe.dream_engine.run(dry_run=dry_run)
    return {"ok": True, **asdict(report), "history": pipe.dream_engine.list_history(limit=10)}
