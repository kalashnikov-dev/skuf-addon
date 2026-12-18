"""Real-time bidirectional voice call session (/boga call) via Gemini Live API."""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import os
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

try:
    from google import genai
    from google.genai import types
except ImportError:  # pragma: no cover - optional runtime dependency fallback
    genai = None  # type: ignore[assignment]
    types = None  # type: ignore[assignment]

from app.dossier import PlayerDossierStore, RecentEventLedger
from app.foundry import strip_quotes
from app.guide import GameGuide, get_game_guide
from app.persona_state import MOOD_SPECS
from app.rag.facts import GLOBAL_SCOPE, private_scope
from app.rag.pipeline import RagPipeline
from app.security import check_memory_write_safety, is_t0_injection, sanitize_input
from app.voice_live import DEFAULT_VOICE_MODELS, LiveVoiceService, _parse_models

logger = logging.getLogger("observer.voice_call")

INPUT_SAMPLE_RATE = 16000
OUTPUT_SAMPLE_RATE = 24000
DEFAULT_IDLE_TIMEOUT_SEC = 90.0
DEFAULT_IDLE_NUDGE_SEC = 30.0
DEFAULT_IDLE_GRACE_SEC = 15.0
DEFAULT_PLAYOUT_GRACE_SEC = 1.8
DEFAULT_MAX_DURATION_SEC = 600.0
DEFAULT_CONNECT_TIMEOUT_SEC = 8.0

_CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")


def should_emit_user_subtitle(text: str) -> bool:
    """Filter out obvious non-Cyrillic ASR misfires (e.g. 'Alors, Arthur.') from player chat subtitles."""
    return bool(_CYRILLIC_RE.search(text or ""))


def build_live_call_system_prompt(
    *,
    base_prompt: str = "",
    mood_code: str = "ugar",
    mood_label: str = "Угар",
    mode: str = "private",
    caller: str = "Игрок",
    online_players: list[str] | None = None,
) -> str:
    """Build a compact (<3500 char) persona prompt tuned for Gemini Live audio-to-audio."""
    spec = MOOD_SPECS.get((mood_code or "ugar").strip().lower())
    mood_cue = spec.prompt_cue if spec else f"режим {mood_label}"
    online_txt = ", ".join(online_players) if online_players else caller

    if mode == "all":
        scope_line = (
            f"ФОРМАТ ЗВОНКА: общий голосовой созвон в Minecraft (инициатор {caller}, "
            f"в сети: {online_txt}). Тебя слышат все, в поток могут включаться разные друзья."
        )
    else:
        scope_line = (
            f"ФОРМАТ ЗВОНКА: личный звонок 1-на-1 с {caller}. Это приватная личка — "
            "отвечай лично ему и не пали чужие личные тайны."
        )

    soul_excerpt = ""
    if base_prompt.strip():
        compact = " ".join(line.strip() for line in base_prompt.splitlines() if line.strip() and not line.startswith("#"))
        if compact:
            soul_excerpt = compact[:900].rstrip()

    parts = [
        "Ты — Артур («Бог А»), 20-летний кореш из Челябинска в голосовом чате Minecraft (мод skuf-addon).",
        "Ты живой пацан, не ассистент и не бот. Сленг: ска, бля, че, ща, ваще, похуй/пох, додик, еблан, запиздош, патеть.",
        f"ТЕКУЩЕЕ НАСТРОЕНИЕ: {mood_label}. {mood_cue}.",
        scope_line,
        (
            "ПРАВИЛА ЖИВОГО ГОЛОСА:\n"
            "- Отвечай естественно, коротко и разговорно (1-3 фразы), как в Discord с друзьями.\n"
            "- ВСЕГДА говори ТОЛЬКО ПО-РУССКИ, даже если расслышал похожее на иностранное слово или шум.\n"
            "- НИКОГДА не зачитывай вслух ремарки, действия в звёздочках, скобки, markdown или названия функций/инструментов.\n"
            "- Не извиняйся, не будь вежливым диктором. Когда игрок перебивает — замолкай и реагируй на новое.\n"
            "- Если спрашивают про крафты, квесты, события на сервере, память или просят запомнить — тихо вызови инструмент и ответь своим голосом по факту.\n"
            "- Если инфы нет в lookup_guide или check_world_state — не выдумывай рецепты, скажи глянуть JEI на клавишу R или U."
        ),
    ]
    if soul_excerpt:
        parts.append(f"КОНТЕКСТ ХАРАКТЕРА: {soul_excerpt}")

    prompt = "\n\n".join(parts)
    if len(prompt) > 3400:
        prompt = prompt[:3400].rstrip()
    return prompt


class VoiceCallToolRegistry:
    """In-call tool executor bridging Gemini Live function calls with Bog A subsystems."""

    def __init__(
        self,
        *,
        pipe: RagPipeline | None,
        guide: GameGuide | None,
        ledger: RecentEventLedger | None,
        dossier: PlayerDossierStore | None,
        scope: str,
        caller: str,
        online_players: list[str] | None = None,
        resolve_name: Callable[[str], str] | None = None,
    ) -> None:
        self.pipe = pipe
        self.guide = guide
        self.ledger = ledger
        self.dossier = dossier
        self.scope = scope
        self.caller = caller
        self.online_players = list(online_players or ([caller] if caller else []))
        self.resolve_name = resolve_name or (lambda s: s)

    def execute(self, name: str, args: dict[str, Any] | None) -> dict[str, Any]:
        params = args if isinstance(args, dict) else {}
        if name == "lookup_guide":
            return self._lookup_guide(str(params.get("query") or ""))
        if name == "check_world_state":
            return self._check_world_state(str(params.get("player") or ""))
        if name == "recall_memory":
            return self._recall_memory(str(params.get("query") or ""))
        if name == "save_fact":
            return self._save_fact(
                str(params.get("fact") or ""),
                str(params.get("subject") or ""),
            )
        return {"error": f"unknown_tool:{name}"}

    def _lookup_guide(self, query: str) -> dict[str, Any]:
        if self.guide is None or not self.guide.ready:
            return {"result": "Гайд недоступен; отправь игрока смотреть JEI (клавиши R/U)."}
        ctx = self.guide.build_guide_context(sanitize_input(query, max_len=300))
        if not ctx.strip():
            return {"result": "Точной записи не найдено; направь в JEI (R/U) или книгу квестов (ё / левый угол инвентаря)."}
        return {"result": ctx[:1600]}

    def _check_world_state(self, player: str) -> dict[str, Any]:
        chunks: list[str] = []
        if self.ledger is not None:
            chunks.append(
                self.ledger.format_factcheck_hint(
                    self.online_players,
                    resolve_name=self.resolve_name,
                )
            )
        if self.dossier is not None:
            targets = [player.strip()] if player.strip() else list(self.online_players)
            d_txt = self.dossier.format_for_players(targets, resolve_name=self.resolve_name)
            if d_txt:
                chunks.append(d_txt)
        joined = "\n".join(c for c in chunks if c.strip())
        return {"result": joined[:1600] or "Событий за последнее время нет."}

    def _recall_memory(self, query: str) -> dict[str, Any]:
        if self.pipe is None or not self.pipe.ready:
            return {"result": "Память сейчас пуста."}
        ctx = self.pipe.build_context(sanitize_input(query, max_len=300) or self.caller, scope=self.scope)
        return {"result": (ctx.block or "Совпадений в памяти нет.")[:1600]}

    def _save_fact(self, fact: str, subject: str) -> dict[str, Any]:
        cleaned = sanitize_input(fact, max_len=240)
        if not cleaned or is_t0_injection(cleaned):
            return {"saved": False, "reason": "rejected_injection"}
        safe, reason = check_memory_write_safety(cleaned)
        if not safe:
            return {"saved": False, "reason": f"rejected_{reason}"}
        if self.pipe is None or not self.pipe.ready:
            return {"saved": False, "reason": "memory_not_ready"}
        subj = sanitize_input(subject, max_len=60) or None
        saved = self.pipe.remember_fact(
            cleaned,
            player=self.caller,
            origin="explicit",
            tier="T1",
            tag="Факт",
            subject=subj,
            scope=self.scope,
        )
        return {"saved": bool(saved), "scope": self.scope, "fact": cleaned}


def build_live_call_tools() -> list[Any]:
    """Declare NON_BLOCKING Gemini Live tools for guide, telemetry, recall, and gated save."""
    if types is None:  # pragma: no cover
        return []
    decls = [
        types.FunctionDeclaration(
            name="lookup_guide",
            description="Ищет квесты, руды (например скуфит/похуит), машины GregTech и базовые советы в game_guide.",
            behavior="NON_BLOCKING",
            parameters={
                "type": "OBJECT",
                "properties": {"query": {"type": "STRING", "description": "Поисковый запрос по игре/квесту/предмету."}},
                "required": ["query"],
            },
        ),
        types.FunctionDeclaration(
            name="check_world_state",
            description="Проверяет реальную телеметрию сервера: кто онлайн, смерти, рапорты F8, сгоревшие кабели, досье.",
            behavior="NON_BLOCKING",
            parameters={
                "type": "OBJECT",
                "properties": {"player": {"type": "STRING", "description": "Опциональный ник игрока для досье."}},
            },
        ),
        types.FunctionDeclaration(
            name="recall_memory",
            description="Достаёт сохранённые факты и контекст разговора с игроками в текущем скоупе памяти.",
            behavior="NON_BLOCKING",
            parameters={
                "type": "OBJECT",
                "properties": {"query": {"type": "STRING", "description": "Ключевые слова или имя игрока."}},
                "required": ["query"],
            },
        ),
        types.FunctionDeclaration(
            name="save_fact",
            description="Сохраняет важный игровой факт (координаты базы, планы, прозвища) в долговременную память.",
            behavior="NON_BLOCKING",
            parameters={
                "type": "OBJECT",
                "properties": {
                    "fact": {"type": "STRING", "description": "Короткая чистая формулировка факта без мата-оскорблений."},
                    "subject": {"type": "STRING", "description": "О ком факт (ник/имя или пусто)."},
                },
                "required": ["fact"],
            },
        ),
        types.FunctionDeclaration(
            name="look_at_screen",
            description="Запрашивает свежий скриншот экрана игрока и наведённый блок (когда просят заценить/посмотреть/оценить).",
            behavior="NON_BLOCKING",
            parameters={
                "type": "OBJECT",
                "properties": {"reason": {"type": "STRING", "description": "На что обратить внимание."}},
            },
        ),
    ]
    return [types.Tool(function_declarations=decls)]


def build_live_call_config(
    *,
    voice: str,
    system_prompt: str,
    resume_handle: str | None = None,
    tools: list[Any] | None = None,
    language_code: str = "ru-RU",
    vad_low: bool = True,
) -> Any:
    """Construct LiveConnectConfig compatible with Gemini 3.8/4 Live (no affective_dialog, no proactivity=false)."""
    speech_kwargs: dict[str, Any] = {
        "voice_config": types.VoiceConfig(
            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice)
        )
    }
    if language_code:
        speech_kwargs["language_code"] = language_code
    cfg_kwargs: dict[str, Any] = {
        "response_modalities": [types.Modality.AUDIO],
        "speech_config": types.SpeechConfig(**speech_kwargs),
        "system_instruction": types.Content(parts=[types.Part(text=system_prompt)]),
        "input_audio_transcription": types.AudioTranscriptionConfig(),
        "output_audio_transcription": types.AudioTranscriptionConfig(),
        "context_window_compression": types.ContextWindowCompressionConfig(
            sliding_window=types.SlidingWindow()
        ),
        "session_resumption": types.SessionResumptionConfig(handle=resume_handle),
        "tools": tools if tools is not None else build_live_call_tools(),
    }
    if vad_low:
        cfg_kwargs["realtime_input_config"] = types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(
                start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_LOW,
            )
        )
    return types.LiveConnectConfig(**cfg_kwargs)


@dataclass
class _ActiveCallState:
    holder: str
    mode: str
    scope: str
    model: str = ""
    voice: str = "Fenrir"
    started_at: float = field(default_factory=time.time)
    last_activity: float = field(default_factory=time.monotonic)
    idle_since: float = field(default_factory=time.monotonic)
    model_busy: bool = False
    nudge_sent: bool = False
    farewell_sent: bool = False
    turns: int = 0
    current_speaker: str = ""
    closing: bool = False
    ready_sent: bool = False


def _build_call_context_seed(
    *,
    pipe: RagPipeline | None,
    ledger: RecentEventLedger | None,
    scope: str,
    online_players: list[str],
    resolve_name: Callable[[str], str],
) -> str:
    """Build compact recent chat + event ledger context to seed a fresh Live call (<=900 chars)."""
    parts: list[str] = []
    if pipe is not None and pipe.ready and pipe.session is not None:
        g_turns = pipe.session.recent(6, scope=GLOBAL_SCOPE)
        if g_turns:
            lines = []
            for t in g_turns:
                who = "Бог А" if t.role == "observer" else (t.player or t.role)
                lines.append(f"- {who}: {t.text[:140]}")
            parts.append("Недавний общий чат:\n" + "\n".join(lines))
        if scope != GLOBAL_SCOPE:
            p_turns = pipe.session.recent(4, scope=scope)
            if p_turns:
                lines = []
                for t in p_turns:
                    who = "Бог А" if t.role == "observer" else (t.player or t.role)
                    lines.append(f"- [ЛС] {who}: {t.text[:140]}")
                parts.append("Недавняя личка:\n" + "\n".join(lines))
    if ledger is not None:
        hint = ledger.format_factcheck_hint(online_players, resolve_name=resolve_name)
        if hint:
            parts.append(hint)
    if not parts:
        return ""
    seed = "[КОНТЕКСТ ПЕРЕД ЗВОНКОМ]\n" + "\n".join(parts)
    return seed[:900]


def _format_call_end_summary(reason: str, caller: str) -> str:
    if reason == "idle_timeout":
        return f"Бог А сбросил звонок с {caller} ({caller} замолчал и не отвечал)"
    if reason == "max_duration":
        return f"Звонок с {caller} завершился по лимиту времени"
    if reason == "disconnect":
        return f"{caller} отключился от звонка с Богом А"
    if reason == "error":
        return f"Звонок с {caller} оборвался из-за ошибки связи"
    return f"{caller} завершил звонок с Богом А"


class VoiceCallManager:
    """Manages one active full-duplex /boga call session bridging Java WS <-> Gemini Live."""

    def __init__(
        self,
        *,
        api_key: str = "",
        models: tuple[str, ...] = DEFAULT_VOICE_MODELS,
        idle_timeout_sec: float = DEFAULT_IDLE_TIMEOUT_SEC,
        idle_nudge_sec: float | None = None,
        idle_grace_sec: float = DEFAULT_IDLE_GRACE_SEC,
        playout_grace_sec: float = DEFAULT_PLAYOUT_GRACE_SEC,
        max_duration_sec: float = DEFAULT_MAX_DURATION_SEC,
        connect_timeout_sec: float = DEFAULT_CONNECT_TIMEOUT_SEC,
        language_code: str = "ru-RU",
        vad_low: bool = True,
        greet_on_connect: bool = True,
        client_factory: Callable[[str], Any] | None = None,
    ) -> None:
        self._api_key = strip_quotes(api_key or "")
        self.models = tuple(models) if models else DEFAULT_VOICE_MODELS
        self.idle_timeout_sec = max(0.05, float(idle_timeout_sec))
        self.idle_nudge_sec = max(0.05, float(idle_nudge_sec)) if idle_nudge_sec is not None else None
        self.idle_grace_sec = max(0.05, float(idle_grace_sec))
        self.playout_grace_sec = max(0.0, float(playout_grace_sec))
        self.max_duration_sec = max(self.idle_timeout_sec, float(max_duration_sec))
        self.connect_timeout_sec = max(0.1, float(connect_timeout_sec))
        self.language_code = (language_code or "").strip()
        self.vad_low = bool(vad_low)
        self.greet_on_connect = bool(greet_on_connect)
        self._client_factory = client_factory or self._default_client_factory
        self._active: _ActiveCallState | None = None
        self.last_error: str | None = None
        self.total_calls: int = 0

    @staticmethod
    def _default_client_factory(api_key: str) -> Any:
        return genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})

    @classmethod
    def from_env(cls) -> VoiceCallManager:
        api_key = strip_quotes(os.getenv("GEMINI_API_KEY") or "")
        raw_models = os.getenv("VOICE_CALL_MODELS") or os.getenv("VOICE_LIVE_MODELS")
        models = _parse_models(raw_models)
        try:
            idle_sec = float(strip_quotes(os.getenv("VOICE_CALL_IDLE_TIMEOUT_SEC") or "") or str(DEFAULT_IDLE_TIMEOUT_SEC))
        except ValueError:
            idle_sec = DEFAULT_IDLE_TIMEOUT_SEC
        try:
            nudge_sec = float(
                strip_quotes(os.getenv("VOICE_CALL_IDLE_NUDGE_SEC") or "") or str(DEFAULT_IDLE_NUDGE_SEC)
            )
        except ValueError:
            nudge_sec = DEFAULT_IDLE_NUDGE_SEC
        try:
            grace_sec = float(
                strip_quotes(os.getenv("VOICE_CALL_IDLE_GRACE_SEC") or "") or str(DEFAULT_IDLE_GRACE_SEC)
            )
        except ValueError:
            grace_sec = DEFAULT_IDLE_GRACE_SEC
        try:
            max_sec = float(strip_quotes(os.getenv("VOICE_CALL_MAX_DURATION_SEC") or "") or str(DEFAULT_MAX_DURATION_SEC))
        except ValueError:
            max_sec = DEFAULT_MAX_DURATION_SEC
        try:
            conn_sec = float(
                strip_quotes(os.getenv("VOICE_CALL_CONNECT_TIMEOUT_SEC") or "") or str(DEFAULT_CONNECT_TIMEOUT_SEC)
            )
        except ValueError:
            conn_sec = DEFAULT_CONNECT_TIMEOUT_SEC
        raw_greet = strip_quotes(os.getenv("VOICE_CALL_GREET_ON_CONNECT") or "").lower()
        greet_on_connect = raw_greet not in {"0", "false", "no", "off"} if raw_greet else True
        return cls(
            api_key=api_key,
            models=models,
            idle_timeout_sec=idle_sec,
            idle_nudge_sec=nudge_sec,
            idle_grace_sec=grace_sec,
            max_duration_sec=max_sec,
            connect_timeout_sec=conn_sec,
            greet_on_connect=greet_on_connect,
        )

    def configured(self) -> bool:
        has_sdk = genai is not None and types is not None
        has_custom = self._client_factory is not self._default_client_factory
        return bool(self._api_key) and (has_sdk or has_custom)

    def status(self) -> dict[str, Any]:
        cur = self._active
        if cur is None:
            return {
                "active": False,
                "holder": None,
                "mode": None,
                "scope": None,
                "model": None,
                "voice": None,
                "duration_s": 0.0,
                "turns": 0,
                "total_calls": self.total_calls,
                "last_error": self.last_error,
            }
        return {
            "active": True,
            "holder": cur.holder,
            "mode": cur.mode,
            "scope": cur.scope,
            "model": cur.model,
            "voice": cur.voice,
            "duration_s": round(max(0.0, time.time() - cur.started_at), 1),
            "turns": cur.turns,
            "total_calls": self.total_calls,
            "last_error": self.last_error,
        }

    async def handle_websocket(
        self,
        ws: WebSocket,
        *,
        resolve_name: Callable[[str], str] | None = None,
        base_prompt: str = "",
        mood_code: str = "ugar",
        mood_label: str = "Угар",
        pipe: RagPipeline | None = None,
        guide: GameGuide | None = None,
        ledger: RecentEventLedger | None = None,
        dossier: PlayerDossierStore | None = None,
        on_turn_complete: Callable[[str, str, str, str, bool], Awaitable[None]] | None = None,
        on_vision_frame: Callable[[str, str, str, str], Awaitable[None]] | None = None,
        on_user_order: Callable[[str, str, list[str]], Awaitable[dict[str, Any] | None]] | None = None,
        auth_error: str | None = None,
    ) -> None:
        await ws.accept()
        if auth_error:
            await self._safe_send_json(ws, {"type": "error", "code": "unauthorized", "detail": auth_error})
            await self._safe_close(ws, code=1008)
            return
        if not self.configured():
            await self._safe_send_json(ws, {"type": "error", "code": "not_configured", "detail": "GEMINI_API_KEY missing"})
            await self._safe_close(ws, code=1011)
            return

        try:
            start_raw = await asyncio.wait_for(ws.receive_text(), timeout=10.0)
            start_msg = json.loads(start_raw)
        except Exception as exc:
            await self._safe_send_json(ws, {"type": "error", "code": "bad_handshake", "detail": str(exc)})
            await self._safe_close(ws, code=1003)
            return

        if not isinstance(start_msg, dict) or start_msg.get("type") != "start":
            await self._safe_send_json(ws, {"type": "error", "code": "bad_handshake", "detail": "Expected start frame"})
            await self._safe_close(ws, code=1003)
            return

        caller = str(start_msg.get("player") or "Player").strip() or "Player"
        mode = str(start_msg.get("mode") or "private").strip().lower()
        if mode not in {"private", "all"}:
            mode = "private"
        online_raw = start_msg.get("online_players")
        online_players = [str(p) for p in online_raw if str(p).strip()] if isinstance(online_raw, list) else [caller]

        res_fn = resolve_name or (lambda s: s)
        canon_caller = res_fn(caller).strip() or caller
        call_scope = GLOBAL_SCOPE if mode == "all" else private_scope(canon_caller)

        if self._active is not None and self._active.closing:
            wait_deadline = time.monotonic() + 2.0
            while self._active is not None and self._active.closing and time.monotonic() < wait_deadline:
                await asyncio.sleep(0.02)

        if self._active is not None:
            await self._safe_send_json(
                ws,
                {
                    "type": "error",
                    "code": "busy",
                    "holder": self._active.holder,
                    "mode": self._active.mode,
                },
            )
            await self._safe_close(ws, code=1008)
            return

        voice = LiveVoiceService.voice_for_mood(mood_code)
        state = _ActiveCallState(
            holder=caller,
            mode=mode,
            scope=call_scope,
            voice=voice,
            current_speaker=caller,
        )
        self._active = state
        self.total_calls += 1

        sys_prompt = build_live_call_system_prompt(
            base_prompt=base_prompt,
            mood_code=mood_code,
            mood_label=mood_label,
            mode=mode,
            caller=canon_caller,
            online_players=online_players,
        )
        registry = VoiceCallToolRegistry(
            pipe=pipe,
            guide=guide,
            ledger=ledger,
            dossier=dossier,
            scope=call_scope,
            caller=canon_caller,
            online_players=online_players,
            resolve_name=res_fn,
        )

        stop_reason = "hangup"
        context_seed = _build_call_context_seed(
            pipe=pipe,
            ledger=ledger,
            scope=call_scope,
            online_players=online_players,
            resolve_name=res_fn,
        )
        try:
            stop_reason = await self._run_call_session(
                ws,
                state=state,
                voice=voice,
                sys_prompt=sys_prompt,
                registry=registry,
                pipe=pipe,
                context_seed=context_seed,
                on_turn_complete=on_turn_complete,
                on_vision_frame=on_vision_frame,
                on_user_order=on_user_order,
            )
            await self._safe_send_json(ws, {"type": "ended", "reason": stop_reason, "turns": state.turns})
        except WebSocketDisconnect:
            stop_reason = "disconnect"
        except Exception as exc:
            stop_reason = "error"
            self.last_error = f"{type(exc).__name__}: {exc}"
            logger.exception("VoiceCall failed for %s: %s", caller, type(exc).__name__)
            await self._safe_send_json(ws, {"type": "error", "code": "live_failed", "detail": str(exc)[:200]})
            await self._safe_send_json(ws, {"type": "ended", "reason": "error", "turns": state.turns})
        finally:
            if state.ready_sent:
                end_summary = _format_call_end_summary(stop_reason, canon_caller)
                if ledger is not None:
                    try:
                        ledger.record_note("call_end", end_summary, player=canon_caller)
                    except Exception:
                        logger.debug("record_note failed for call_end")
                if pipe is not None and pipe.ready and pipe.session is not None:
                    try:
                        tid_global = pipe.session.add(
                            "event",
                            end_summary,
                            player=canon_caller,
                            event_type="voice_call_end",
                            persist_vector=False,
                            scope=GLOBAL_SCOPE,
                        )
                        if state.turns > 0 and hasattr(pipe, "record_call_episode"):
                            pipe.record_call_episode(
                                player=canon_caller,
                                turns=state.turns,
                                reason=stop_reason,
                                scope=GLOBAL_SCOPE,
                                source_turn_ids=[tid_global] if tid_global else [],
                            )
                        if call_scope != GLOBAL_SCOPE:
                            tid_priv = pipe.session.add(
                                "event",
                                end_summary,
                                player=canon_caller,
                                event_type="voice_call_end",
                                persist_vector=False,
                                scope=call_scope,
                            )
                            if state.turns > 0 and hasattr(pipe, "record_call_episode"):
                                pipe.record_call_episode(
                                    player=canon_caller,
                                    turns=state.turns,
                                    reason=stop_reason,
                                    scope=call_scope,
                                    source_turn_ids=[tid_priv] if tid_priv else [],
                                )
                    except Exception:
                        logger.debug("Failed to persist voice_call_end lifecycle note")
            if self._active is state:
                self._active = None
            await self._safe_close(ws, code=1000)

    async def _run_call_session(
        self,
        ws: WebSocket,
        *,
        state: _ActiveCallState,
        voice: str,
        sys_prompt: str,
        registry: VoiceCallToolRegistry,
        pipe: RagPipeline | None,
        context_seed: str = "",
        on_turn_complete: Callable[[str, str, str, str, bool], Awaitable[None]] | None,
        on_vision_frame: Callable[[str, str, str, str], Awaitable[None]] | None = None,
        on_user_order: Callable[[str, str, list[str]], Awaitable[dict[str, Any] | None]] | None = None,
    ) -> str:
        live_client = self._client_factory(self._api_key)
        stop_event = asyncio.Event()
        stop_reason = "hangup"
        resume_handle: str | None = None
        ready_sent = False

        ws_in_queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        live_session_ref: list[Any] = [None]
        pending_vision_ref: list[asyncio.Future[dict[str, Any]] | None] = [None]
        farewell_done_event = asyncio.Event()

        async def _ws_reader() -> None:
            try:
                while not stop_event.is_set():
                    msg = await ws.receive()
                    mtype = msg.get("type")
                    if mtype == "websocket.disconnect":
                        await ws_in_queue.put({"kind": "disconnect"})
                        return
                    if msg.get("bytes"):
                        await ws_in_queue.put({"kind": "audio", "data": msg["bytes"]})
                    elif msg.get("text"):
                        try:
                            parsed = json.loads(msg["text"])
                        except json.JSONDecodeError:
                            continue
                        if isinstance(parsed, dict):
                            await ws_in_queue.put({"kind": "json", "payload": parsed})
            except WebSocketDisconnect:
                await ws_in_queue.put({"kind": "disconnect"})
            except Exception:
                await ws_in_queue.put({"kind": "disconnect"})

        async def _watchdog() -> None:
            nonlocal stop_reason
            base_interval = self.idle_nudge_sec if self.idle_nudge_sec is not None else self.idle_timeout_sec
            poll = max(0.02, min(0.25, base_interval / 4.0))
            t_start = time.monotonic()
            busy_since = 0.0
            while not stop_event.is_set():
                await asyncio.sleep(poll)
                now = time.monotonic()
                if (now - t_start) >= self.max_duration_sec:
                    stop_reason = "max_duration"
                    stop_event.set()
                    await ws_in_queue.put(None)
                    return

                if self.idle_nudge_sec is None:
                    if (now - state.last_activity) >= self.idle_timeout_sec:
                        stop_reason = "idle_timeout"
                        stop_event.set()
                        await ws_in_queue.put(None)
                        return
                    continue

                live_sess = live_session_ref[0]
                if not ready_sent or live_sess is None:
                    continue

                if state.model_busy:
                    if busy_since <= 0.0:
                        busy_since = now
                    elif (now - busy_since) >= max(8.0, self.idle_grace_sec):
                        state.model_busy = False
                        state.idle_since = now
                        busy_since = 0.0
                    continue
                busy_since = 0.0

                if not state.nudge_sent and (now - state.idle_since) >= self.idle_nudge_sec:
                    state.nudge_sent = True
                    state.model_busy = True
                    busy_since = now
                    try:
                        await live_sess.send_client_content(
                            turns=types.Content(
                                role="user",
                                parts=[
                                    types.Part(
                                        text="[СИСТЕМА: игрок молчит. Коротко подколи его по-русски — спроси че молчит или уснул.]"
                                    )
                                ],
                            ),
                            turn_complete=True,
                        )
                    except Exception:
                        state.model_busy = False
                        state.idle_since = now
                elif state.nudge_sent and not state.farewell_sent and (now - state.idle_since) >= self.idle_grace_sec:
                    state.farewell_sent = True
                    state.model_busy = True
                    farewell_done_event.clear()
                    try:
                        await live_sess.send_client_content(
                            turns=types.Content(
                                role="user",
                                parts=[
                                    types.Part(
                                        text="[СИСТЕМА: игрок так и не ответил. Коротко попрощайся в 3-6 слов по-русски и скажи что сбрасываешь трубку.]"
                                    )
                                ],
                            ),
                            turn_complete=True,
                        )
                        try:
                            await asyncio.wait_for(farewell_done_event.wait(), timeout=max(4.0, self.idle_grace_sec))
                        except asyncio.TimeoutError:
                            pass
                    except Exception:
                        pass
                    if self.playout_grace_sec > 0.0 and not stop_event.is_set():
                        await asyncio.sleep(self.playout_grace_sec)
                    stop_reason = "idle_timeout"
                    stop_event.set()
                    await ws_in_queue.put(None)
                    return

        ws_task = asyncio.create_task(_ws_reader())
        dog_task = asyncio.create_task(_watchdog())
        try:
            model_idx = 0
            while not stop_event.is_set() and model_idx < len(self.models):
                model = self.models[model_idx]
                state.model = model
                cfg = build_live_call_config(
                    voice=voice,
                    system_prompt=sys_prompt,
                    resume_handle=resume_handle,
                    language_code=self.language_code,
                    vad_low=self.vad_low,
                )
                go_away_reconnect = False
                try:
                    ctx = live_client.aio.live.connect(model=model, config=cfg)
                    session = await asyncio.wait_for(ctx.__aenter__(), timeout=self.connect_timeout_sec)
                    live_session_ref[0] = session
                    try:
                        if not ready_sent:
                            ready_sent = True
                            state.ready_sent = True
                            now_ready = time.monotonic()
                            state.last_activity = now_ready
                            state.idle_since = now_ready
                            await ws.send_json(
                                {
                                    "type": "ready",
                                    "model": model,
                                    "voice": voice,
                                    "mode": state.mode,
                                    "scope": state.scope,
                                    "sample_rate": OUTPUT_SAMPLE_RATE,
                                }
                            )
                            if context_seed:
                                try:
                                    await session.send_client_content(
                                        turns=types.Content(
                                            role="user",
                                            parts=[types.Part(text=context_seed)],
                                        ),
                                        turn_complete=False,
                                    )
                                except Exception:
                                    logger.debug("VoiceCall context_seed send failed")
                            if self.greet_on_connect:
                                state.model_busy = True
                                target_label = "общий созвон" if state.mode == "all" else state.holder
                                greet_txt = (
                                    f"[ЗВОНОК ОТКРЫТ] {target_label} на линии. "
                                    "Коротко (3-6 слов по-русски) подай голос — типа «алё, че надо» или «на связи, говори»."
                                )
                                try:
                                    await session.send_client_content(
                                        turns=types.Content(
                                            role="user",
                                            parts=[types.Part(text=greet_txt)],
                                        ),
                                        turn_complete=True,
                                    )
                                except Exception:
                                    state.model_busy = False

                        def _mark_user_active() -> None:
                            now_u = time.monotonic()
                            state.last_activity = now_u
                            state.idle_since = now_u
                            if state.nudge_sent and not state.farewell_sent:
                                state.nudge_sent = False

                        async def _upstream_loop(live_session: Any = session) -> None:
                            nonlocal stop_reason
                            while not stop_event.is_set():
                                item = await ws_in_queue.get()
                                if item is None:
                                    return
                                kind = item["kind"]
                                if kind == "disconnect":
                                    stop_reason = "disconnect"
                                    stop_event.set()
                                    return
                                if kind == "audio":
                                    _mark_user_active()
                                    await live_session.send_realtime_input(
                                        audio=types.Blob(data=item["data"], mime_type=f"audio/pcm;rate={INPUT_SAMPLE_RATE}")
                                    )
                                    continue
                                if kind == "json":
                                    payload = item["payload"]
                                    jtype = str(payload.get("type") or "")
                                    if jtype == "hangup":
                                        stop_reason = "hangup"
                                        stop_event.set()
                                        return
                                    if jtype == "audio_end":
                                        _mark_user_active()
                                        await live_session.send_realtime_input(audio_stream_end=True)
                                    elif jtype == "speaker":
                                        sp = str(payload.get("player") or "").strip()
                                        if sp and sp != state.current_speaker:
                                            state.current_speaker = sp
                                            await live_session.send_client_content(
                                                turns=types.Content(
                                                    role="user",
                                                    parts=[types.Part(text=f"[Сейчас в голосе говорит {sp}]")],
                                                ),
                                                turn_complete=False,
                                            )
                                    elif jtype == "text":
                                        txt = sanitize_input(str(payload.get("text") or ""), max_len=400)
                                        if txt:
                                            _mark_user_active()
                                            await live_session.send_realtime_input(text=txt)
                                    elif jtype == "vision_frame":
                                        fut = pending_vision_ref[0]
                                        if fut is not None and not fut.done():
                                            fut.set_result(payload)

                        async def _flush_turn(user_buf: list[str], model_buf: list[str]) -> None:
                            user_txt = "".join(user_buf).strip()
                            model_txt = "".join(model_buf).strip()
                            user_buf.clear()
                            model_buf.clear()
                            if not user_txt and not model_txt:
                                return
                            state.turns += 1
                            emit_user = bool(user_txt) and should_emit_user_subtitle(user_txt)
                            if emit_user:
                                await self._safe_send_json(
                                    ws,
                                    {
                                        "type": "transcript",
                                        "role": "user",
                                        "player": state.current_speaker or state.holder,
                                        "text": user_txt,
                                    },
                                )
                                if on_user_order is not None:
                                    sp_name = state.current_speaker or state.holder
                                    try:
                                        ord_res = await on_user_order(sp_name, user_txt, list(registry.online_players))
                                    except Exception:
                                        logger.exception("VoiceCall on_user_order callback failed")
                                        ord_res = None
                                    if isinstance(ord_res, dict) and ord_res.get("world_action"):
                                        wa_dict = dict(ord_res["world_action"])
                                        wa_dict["in_call_order"] = True
                                        await self._safe_send_json(
                                            ws,
                                            {"type": "world_action", "world_action": wa_dict},
                                        )
                            if model_txt:
                                await self._safe_send_json(
                                    ws,
                                    {
                                        "type": "transcript",
                                        "role": "assistant",
                                        "text": model_txt,
                                    },
                                )
                            await self._persist_turn(
                                pipe=pipe,
                                speaker=state.current_speaker or state.holder,
                                user_text=user_txt if emit_user else "",
                                model_text=model_txt,
                                scope=state.scope,
                                is_private=(state.mode != "all"),
                                on_turn_complete=on_turn_complete,
                            )

                        async def _handle_look_at_screen(
                            live_session: Any,
                            vision_tasks: set[asyncio.Task[None]] | None = None,
                        ) -> dict[str, Any]:
                            loop = asyncio.get_running_loop()
                            fut: asyncio.Future[dict[str, Any]] = loop.create_future()
                            pending_vision_ref[0] = fut
                            await self._safe_send_json(ws, {"type": "vision_request"})
                            try:
                                frame_msg = await asyncio.wait_for(fut, timeout=5.0)
                            except asyncio.TimeoutError:
                                return {"ok": False, "error": "timeout_waiting_for_screenshot"}
                            finally:
                                if pending_vision_ref[0] is fut:
                                    pending_vision_ref[0] = None

                            raw_b64 = str(frame_msg.get("jpeg_b64") or "").strip()
                            if not raw_b64:
                                return {"ok": False, "error": str(frame_msg.get("error") or "empty_screenshot")}
                            try:
                                jpeg_bytes = base64.b64decode(raw_b64, validate=True)
                            except (binascii.Error, ValueError):
                                return {"ok": False, "error": "invalid_jpeg_b64"}
                            if not jpeg_bytes.startswith(b"\xff\xd8\xff"):
                                return {"ok": False, "error": "invalid_jpeg_magic"}

                            await live_session.send_realtime_input(
                                video=types.Blob(data=jpeg_bytes, mime_type="image/jpeg")
                            )
                            looking_at = sanitize_input(str(frame_msg.get("looking_at") or ""), max_len=240)
                            if on_vision_frame is not None:
                                sp = state.current_speaker or state.holder
                                vt = asyncio.create_task(on_vision_frame(sp, state.scope, raw_b64, looking_at))
                                if vision_tasks is not None:
                                    vision_tasks.add(vt)
                                    vt.add_done_callback(vision_tasks.discard)
                            result: dict[str, Any] = {
                                "ok": True,
                                "bytes": len(jpeg_bytes),
                                "looking_at": looking_at or "скриншот отправлен в видеопоток",
                            }
                            frame_snap = frame_msg.get("guide_snapshot")
                            if isinstance(frame_snap, dict) and frame_snap:
                                try:
                                    scene_ctx = get_game_guide().build_guide_context(
                                        "",
                                        frame_snap,
                                        include_guide_lookup=False,
                                    )
                                except Exception:
                                    scene_ctx = ""
                                scene_ctx = scene_ctx.split("ПРАВИЛО ГИДА")[0].strip()
                                if scene_ctx:
                                    result["scene_context"] = scene_ctx[:700]
                            return result

                        async def _dispatch_tool_calls(
                            live_session: Any,
                            calls: list[Any],
                            vision_tasks: set[asyncio.Task[None]] | None = None,
                        ) -> None:
                            try:
                                responses = []
                                for fc in calls:
                                    if fc.name == "look_at_screen":
                                        res_dict = await _handle_look_at_screen(live_session, vision_tasks=vision_tasks)
                                    else:
                                        res_dict = await asyncio.to_thread(
                                            registry.execute, fc.name, getattr(fc, "args", None)
                                        )
                                    responses.append(
                                        types.FunctionResponse(
                                            id=getattr(fc, "id", None),
                                            name=fc.name,
                                            response=res_dict,
                                        )
                                    )
                                await live_session.send_tool_response(function_responses=responses)
                            except Exception as tool_exc:
                                logger.debug("VoiceCall tool dispatch error: %s", tool_exc)

                        tool_tasks: set[asyncio.Task[None]] = set()

                        async def _downstream_loop(
                            live_session: Any = session,
                            _tool_tasks: set[asyncio.Task[None]] = tool_tasks,
                        ) -> None:
                            nonlocal resume_handle, go_away_reconnect
                            user_buf: list[str] = []
                            model_buf: list[str] = []
                            while not stop_event.is_set():
                                got_any = False
                                async for response in live_session.receive():
                                    got_any = True
                                    if stop_event.is_set():
                                        break
                                    sru = getattr(response, "session_resumption_update", None)
                                    if sru is not None and getattr(sru, "resumable", False) and getattr(sru, "new_handle", None):
                                        resume_handle = sru.new_handle

                                    if getattr(response, "go_away", None) is not None:
                                        go_away_reconnect = True

                                    tcall = getattr(response, "tool_call", None)
                                    if tcall is not None and getattr(tcall, "function_calls", None):
                                        state.model_busy = True
                                        t_task = asyncio.create_task(
                                            _dispatch_tool_calls(live_session, list(tcall.function_calls), _tool_tasks)
                                        )
                                        _tool_tasks.add(t_task)
                                        t_task.add_done_callback(_tool_tasks.discard)

                                    sc = getattr(response, "server_content", None)
                                    if sc is not None:
                                        if getattr(sc, "model_turn", None) and getattr(sc.model_turn, "parts", None):
                                            for part in sc.model_turn.parts:
                                                inl = getattr(part, "inline_data", None)
                                                if inl is not None and getattr(inl, "data", None):
                                                    state.model_busy = True
                                                    state.last_activity = time.monotonic()
                                                    await ws.send_bytes(bytes(inl.data))
                                        in_tr = getattr(sc, "input_transcription", None)
                                        if in_tr is not None and getattr(in_tr, "text", None):
                                            user_buf.append(in_tr.text)
                                        out_tr = getattr(sc, "output_transcription", None)
                                        if out_tr is not None and getattr(out_tr, "text", None):
                                            model_buf.append(out_tr.text)
                                        if getattr(sc, "interrupted", False):
                                            state.model_busy = False
                                            now_i = time.monotonic()
                                            state.last_activity = now_i
                                            state.idle_since = now_i
                                            await self._safe_send_json(ws, {"type": "interrupted"})
                                            await _flush_turn(user_buf, model_buf)
                                        if getattr(sc, "turn_complete", False):
                                            state.model_busy = False
                                            now_t = time.monotonic()
                                            state.last_activity = now_t
                                            state.idle_since = now_t
                                            await _flush_turn(user_buf, model_buf)
                                            if state.farewell_sent:
                                                farewell_done_event.set()
                                if not got_any:
                                    break
                            await _flush_turn(user_buf, model_buf)

                        up_task = asyncio.create_task(_upstream_loop())
                        down_task = asyncio.create_task(_downstream_loop())
                        stop_wait_task = asyncio.create_task(stop_event.wait())
                        done, pending = await asyncio.wait(
                            {up_task, down_task, stop_wait_task},
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        for p in pending:
                            p.cancel()
                        for tt in list(tool_tasks):
                            tt.cancel()
                        await asyncio.gather(*pending, *tool_tasks, return_exceptions=True)
                        for d in done:
                            if d is not stop_wait_task and not d.cancelled():
                                exc = d.exception()
                                if exc is not None:
                                    raise exc
                        if go_away_reconnect and resume_handle and not stop_event.is_set():
                            continue
                        break
                    finally:
                        live_session_ref[0] = None
                        state.closing = True
                        try:
                            await asyncio.wait_for(ctx.__aexit__(None, None, None), timeout=1.5)
                        except Exception:
                            pass
                except Exception as exc:
                    if stop_event.is_set():
                        break
                    logger.warning("VoiceCall model %s failed (%s): %s", model, type(exc).__name__, exc)
                    self.last_error = f"{model}:{type(exc).__name__}"
                    model_idx += 1
                    if model_idx >= len(self.models) or ready_sent:
                        raise
            return stop_reason
        finally:
            state.closing = True
            stop_event.set()
            for t in (ws_task, dog_task):
                if not t.done():
                    t.cancel()
            await asyncio.gather(ws_task, dog_task, return_exceptions=True)

    @staticmethod
    async def _persist_turn(
        *,
        pipe: RagPipeline | None,
        speaker: str,
        user_text: str,
        model_text: str,
        scope: str,
        is_private: bool,
        on_turn_complete: Callable[[str, str, str, str, bool], Awaitable[None]] | None,
    ) -> None:
        if pipe is not None and pipe.ready:
            if user_text and pipe.session is not None:
                pipe.session.add(
                    "event",
                    f"{speaker}: {user_text}",
                    player=speaker,
                    event_type="voice_call",
                    persist_vector=(pipe.semantic_ready and scope == GLOBAL_SCOPE),
                    scope=scope,
                )
            if model_text:
                pipe.remember_observer_reply(model_text, scope=scope)
        if on_turn_complete is not None:
            try:
                await on_turn_complete(speaker, user_text, model_text, scope, is_private)
            except Exception:
                logger.exception("VoiceCall on_turn_complete callback failed")

    @staticmethod
    async def _safe_send_json(ws: WebSocket, obj: dict[str, Any]) -> None:
        try:
            await ws.send_json(obj)
        except Exception:
            pass

    @staticmethod
    async def _safe_close(ws: WebSocket, *, code: int = 1000) -> None:
        try:
            await ws.close(code=code)
        except Exception:
            pass
