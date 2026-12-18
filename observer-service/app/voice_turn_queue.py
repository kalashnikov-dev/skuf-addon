"""Playback window tracking, echo/backchannel filtering, and per-scope utterance coalescing."""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.voice_stt import WAKE_WORD_RE

_TOKEN_RE = re.compile(r"[a-zа-я0-9]{2,}")
_WORD_RE = re.compile(r"[a-zа-я0-9]+")

_BACKCHANNEL_WORDS: frozenset[str] = frozenset(
    {
        "да",
        "ага",
        "угу",
        "ок",
        "окей",
        "понял",
        "понятно",
        "ясно",
        "ладно",
        "ну",
        "мгм",
        "хорошо",
        "точно",
        "верно",
        "хаха",
        "ахах",
        "лол",
        "кек",
        "блин",
        "давай",
        "норм",
    }
)


def _tokenize(text: str) -> list[str]:
    norm = (text or "").lower().replace("ё", "е")
    return _TOKEN_RE.findall(norm)


def is_backchannel(transcript: str) -> bool:
    """Return True for short conversational acknowledgements without addressing Bog A."""
    clean = (transcript or "").strip()
    if not clean or WAKE_WORD_RE.search(clean):
        return False
    words = _WORD_RE.findall(clean.lower().replace("ё", "е"))
    if not words or len(words) > 2:
        return False
    return all(word in _BACKCHANNEL_WORDS for word in words)


class VoicePlaybackTracker:
    """Tracks active Bog A audio playback window and recent spoken texts for echo suppression."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        echo_ttl_s: float = 15.0,
        echo_threshold: float = 0.65,
        max_wait_s: float = 12.0,
    ) -> None:
        self._clock = clock
        self._echo_ttl_s = max(1.0, float(echo_ttl_s))
        self._echo_threshold = float(echo_threshold)
        self._max_wait_s = max(1.0, float(max_wait_s))
        self._playback_until: float = 0.0
        self._recent_replies: list[tuple[float, str, frozenset[str]]] = []

    def now(self) -> float:
        return float(self._clock())

    def _prune_replies(self, now: float) -> None:
        cutoff = now - self._echo_ttl_s
        self._recent_replies = [entry for entry in self._recent_replies if entry[0] >= cutoff]

    def record_spoken_text(self, text: str) -> None:
        clean = (text or "").strip()
        if not clean:
            return
        now = self.now()
        self._prune_replies(now)
        tokens = frozenset(_tokenize(clean))
        if not tokens:
            return
        self._recent_replies.append((now, clean, tokens))
        if len(self._recent_replies) > 4:
            self._recent_replies = self._recent_replies[-4:]

    def record_playback(self, duration_s: float, text: str = "") -> float:
        if text:
            self.record_spoken_text(text)
        now = self.now()
        if duration_s > 0.0:
            bounded = min(float(duration_s), self._max_wait_s)
            self._playback_until = max(self._playback_until, now) + bounded
            self._playback_until = min(self._playback_until, now + self._max_wait_s)
        return self._playback_until

    def extend_playback_end(self, end_ts: float) -> float:
        now = self.now()
        clamped = min(float(end_ts), now + self._max_wait_s)
        self._playback_until = max(self._playback_until, clamped)
        return self._playback_until

    def remaining_playback_s(self) -> float:
        return max(0.0, self._playback_until - self.now())

    def is_playing(self) -> bool:
        return self.remaining_playback_s() > 0.05

    def is_echo(self, transcript: str) -> bool:
        clean = (transcript or "").strip()
        if not clean or WAKE_WORD_RE.search(clean):
            return False
        now = self.now()
        self._prune_replies(now)
        tokens = _tokenize(clean)
        if len(tokens) < 2:
            return False
        t_set = frozenset(tokens)
        for _ts, _raw, reply_tokens in self._recent_replies:
            overlap = len(t_set & reply_tokens) / len(t_set)
            if overlap >= self._echo_threshold:
                return True
        return False

    def reset(self) -> None:
        self._playback_until = 0.0
        self._recent_replies.clear()


@dataclass(slots=True)
class QueuedUtterance:
    """Single queued voice utterance awaiting deferred/coalesced turn execution."""

    player: str
    transcript: str
    event: Any
    event_dict: dict[str, Any]
    online_players: list[str]
    guide_snapshot: dict | None = None
    pos: list[int] | None = None


@dataclass(slots=True)
class PendingScopeBatch:
    """Mutable batch of utterances accumulated for one scope while Bog A speaks."""

    scope: str
    items: list[QueuedUtterance] = field(default_factory=list)
    generation: int = 1
    updated_event: asyncio.Event = field(default_factory=asyncio.Event)


@dataclass(slots=True)
class _VoiceIntakeSlot:
    """Tracks in-flight STT requests per scope so concurrent chat merges instead of double-replying."""

    ids: set[str] = field(default_factory=set)
    absorbed: list[tuple[Any, dict[str, Any]]] = field(default_factory=list)


class ScopeTurnCoalescer:
    """Merges concurrent voice/chat utterances queued during STT or playback independently per scope."""

    def __init__(self) -> None:
        self._pending: dict[str, PendingScopeBatch] = {}
        self._intakes: dict[str, _VoiceIntakeSlot] = {}

    def begin_voice_intake(self, scope: str, *, player: str = "") -> str:
        _ = player
        token = uuid.uuid4().hex
        slot = self._intakes.get(scope)
        if slot is None:
            slot = _VoiceIntakeSlot()
            self._intakes[scope] = slot
        slot.ids.add(token)
        return token

    def try_absorb_chat_into_voice(self, scope: str, items: list[tuple[Any, dict[str, Any]]]) -> bool:
        slot = self._intakes.get(scope)
        if slot is None or not slot.ids or not items:
            return False
        slot.absorbed.extend(items)
        return True

    def finish_voice_intake(self, scope: str, intake_id: str) -> list[tuple[Any, dict[str, Any]]]:
        slot = self._intakes.get(scope)
        if slot is None:
            return []
        slot.ids.discard(intake_id)
        drained = list(slot.absorbed)
        slot.absorbed.clear()
        if not slot.ids:
            self._intakes.pop(scope, None)
        return drained

    def has_pending(self, scope: str) -> bool:
        return scope in self._pending

    def submit(self, scope: str, item: QueuedUtterance) -> tuple[PendingScopeBatch, bool]:
        existing = self._pending.get(scope)
        if existing is not None:
            existing.items.append(item)
            existing.generation += 1
            existing.updated_event.set()
            return existing, False
        batch = PendingScopeBatch(scope=scope, items=[item])
        self._pending[scope] = batch
        return batch, True

    def close(self, scope: str, batch: PendingScopeBatch) -> None:
        current = self._pending.get(scope)
        if current is batch:
            self._pending.pop(scope, None)

    def reset(self) -> None:
        self._pending.clear()
        self._intakes.clear()
