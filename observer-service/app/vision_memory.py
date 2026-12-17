"""Short-term episodic visual memory cache (3-frame ring buffer, 180s TTL + factual captioning)."""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
import math
from typing import Any

from app.rag.facts import GLOBAL_SCOPE, normalize_scope
from app.security import strip_think_and_html

logger = logging.getLogger("observer.vision_memory")

DEFAULT_VISION_LOOKBACK_TTL_SEC = 180.0
DEFAULT_VISION_MAX_FRAMES = 3

_QUERY_TOKEN_RE = re.compile(r"[а-яёa-z0-9]{3,}", re.IGNORECASE | re.UNICODE)
_QUERY_STOP_WORDS = frozenset(
    {
        "артур",
        "артура",
        "бог",
        "видел",
        "видеть",
        "увидел",
        "последний",
        "раз",
        "какого",
        "какой",
        "каким",
        "какая",
        "какое",
        "цвета",
        "цветом",
        "было",
        "была",
        "были",
        "если",
        "экран",
        "экране",
        "скрин",
        "скрине",
        "картинке",
        "помнишь",
        "скажи",
        "только",
        "что",
        "когда",
        "справа",
        "слева",
        "сзади",
        "впереди",
        "этого",
        "это",
        "этот",
        "меня",
        "тебя",
        "она",
        "они",
        "оно",
        "него",
        "неё",
        "нее",
        "конкретно",
        "блок",
        "моба",
        "мопа",
    }
)


def _query_stems(text: str) -> list[str]:
    stems: list[str] = []
    for tok in _QUERY_TOKEN_RE.findall((text or "").lower().replace("ё", "е")):
        if tok in _QUERY_STOP_WORDS:
            continue
        stem = tok[:3] if len(tok) <= 4 else tok[:4]
        if stem not in stems:
            stems.append(stem)
    return stems


def select_frame_for_query(frames: list[VisionSnapshot], query_text: str) -> VisionSnapshot | None:
    """Pick the buffered frame matching entity keywords in query_text, or newest frame on tie/none."""
    if not frames:
        return None
    stems = _query_stems(query_text)
    if not stems:
        return frames[-1]
    best_snap = frames[-1]
    best_score = 0
    for snap in frames:
        hay = f"{snap.caption or ''} {snap.reply_hint} {snap.looking_at}".lower().replace("ё", "е")
        score = sum(1 for st in stems if st in hay)
        if score >= best_score and score > 0:
            best_score = score
            best_snap = snap
    return best_snap

_FOLLOWUP_RE = re.compile(
    r"(?:\bчто\s+(?:ты\s+)?(?:у?видел[аи]?|это\s+было)\b"
    r"|\bког[оу]\s+(?:ты\s+)?у?видел[аи]?\b"
    r"|\b(?:какого|какой|каким)(?:\s+\w+){0,2}\s+цвета?\b|\bцветом\b"
    r"|\bв\s+последний\s+раз\b"
    r"|\bтолько\s+что\b"
    r"|\bу?видел[аи]?\b"
    r"|\b(?:справа|слева|сзади|впереди)\b"
    r"|\bконкретно\b"
    r"|\bна\s+(?:экране|скрине|картинке)\s+был[оаи]?\b"
    r"|\bна\s+(?:том|прошлом)\s+(?:скрине|экране|кадре)\b"
    r"|\bдо\s+этого\b"
    r"|\b(?:что|кто)\s+(?:там|тут|это)\s+был[оаи]?\b"
    r"|\b(?:зацени|посмотри|глянь)\s+ещ[её]\b"
    r"|\b(?:перспектив\w*|от\s+(?:первого|третьего)\s+лица|с\s+(?:первого|третьего)(?:\s+лица)?)\b)",
    re.IGNORECASE,
)


def is_vision_followup_query(text: str) -> bool:
    """Detect whether a player's chat/voice follow-up asks about what Bog A saw."""
    return bool(_FOLLOWUP_RE.search(text or ""))


@dataclass
class VisionSnapshot:
    ts: float
    player: str
    scope: str
    image_b64: str
    image_mime: str
    looking_at: str = ""
    caption: str | None = None
    reply_hint: str = ""
    wall_time: str = ""
    pos: list[float] | None = None
    biome: str = ""


def is_snapshot_spatially_stale(
    snap: VisionSnapshot,
    *,
    current_pos: Sequence[float] | None = None,
    current_biome: str = "",
    max_dist_blocks: float = 10.0,
) -> bool:
    """Return True if player changed biome or moved far enough that snap no longer reflects live view."""
    cb = (current_biome or "").strip().lower()
    sb = (snap.biome or "").strip().lower()
    if cb and sb and cb != sb:
        return True
    if (
        snap.pos is not None
        and current_pos is not None
        and len(snap.pos) >= 3
        and len(current_pos) >= 3
    ):
        dx = float(snap.pos[0]) - float(current_pos[0])
        dy = float(snap.pos[1]) - float(current_pos[1])
        dz = float(snap.pos[2]) - float(current_pos[2])
        if math.sqrt(dx * dx + dy * dy + dz * dz) > max_dist_blocks:
            return True
    return False


class VisionMemoryCache:
    """Thread-safe per-player ring buffer of recent screenshots + captions / fallback hints."""

    def __init__(
        self,
        ttl_sec: float | None = None,
        clock: Callable[[], float] | None = None,
        max_frames: int = DEFAULT_VISION_MAX_FRAMES,
    ) -> None:
        if ttl_sec is None:
            raw = (os.getenv("VISION_LOOKBACK_TTL_SEC") or "").strip().strip('"').strip("'")
            try:
                ttl_sec = float(raw) if raw else DEFAULT_VISION_LOOKBACK_TTL_SEC
            except ValueError:
                ttl_sec = DEFAULT_VISION_LOOKBACK_TTL_SEC
        self.ttl_sec = max(5.0, float(ttl_sec))
        self.max_frames = max(1, int(max_frames))
        self._clock = clock or time.time
        self._lock = threading.Lock()
        self._by_player: dict[str, deque[VisionSnapshot]] = {}

    def _prune_locked(self, key: str, now: float) -> deque[VisionSnapshot] | None:
        dq = self._by_player.get(key)
        if dq is None:
            return None
        while dq and (now - dq[0].ts) > self.ttl_sec:
            dq.popleft()
        if not dq:
            self._by_player.pop(key, None)
            return None
        return dq

    def store(
        self,
        *,
        player: str,
        scope: str,
        image_b64: str,
        image_mime: str = "image/jpeg",
        looking_at: str = "",
        caption: str | None = None,
        pos: Sequence[float] | None = None,
        biome: str = "",
    ) -> VisionSnapshot | None:
        key = (player or "").strip().lower()
        if not key or not image_b64:
            return None
        ts = self._clock()
        clean_pos = [float(x) for x in pos[:3]] if pos is not None and len(pos) >= 3 else None
        snap = VisionSnapshot(
            ts=ts,
            player=(player or "").strip(),
            scope=normalize_scope(scope),
            image_b64=image_b64,
            image_mime=image_mime or "image/jpeg",
            looking_at=(looking_at or "").strip(),
            caption=(caption or "").strip() or None,
            wall_time=datetime.fromtimestamp(ts).strftime("%H:%M:%S"),
            pos=clean_pos,
            biome=(biome or "").strip(),
        )
        with self._lock:
            dq = self._prune_locked(key, ts)
            if dq is None:
                dq = deque(maxlen=self.max_frames)
                self._by_player[key] = dq
            dq.append(snap)
        return snap

    def set_caption(self, *, player: str, scope: str, caption: str) -> bool:
        key = (player or "").strip().lower()
        cleaned = " ".join((caption or "").split()).strip()[:200]
        if not key or not cleaned:
            return False
        norm_scope = normalize_scope(scope)
        with self._lock:
            dq = self._by_player.get(key)
            if not dq:
                return False
            for snap in reversed(dq):
                if snap.scope == norm_scope:
                    snap.caption = cleaned
                    return True
            return False

    def set_reply_hint(self, *, player: str, scope: str, reply_hint: str) -> bool:
        """Record Bog A's immediate vision reply as zero-latency fallback before async caption completes."""
        key = (player or "").strip().lower()
        cleaned = " ".join((reply_hint or "").split()).strip()[:160]
        if not key or not cleaned:
            return False
        norm_scope = normalize_scope(scope)
        with self._lock:
            dq = self._by_player.get(key)
            if not dq:
                return False
            for snap in reversed(dq):
                if snap.scope == norm_scope:
                    snap.reply_hint = cleaned
                    return True
            return False

    def recent(self, *, player: str, scope: str, limit: int = DEFAULT_VISION_MAX_FRAMES) -> list[VisionSnapshot]:
        key = (player or "").strip().lower()
        if not key:
            return []
        req_scope = normalize_scope(scope)
        now = self._clock()
        with self._lock:
            dq = self._prune_locked(key, now)
            if not dq:
                return []
            matched = [s for s in dq if s.scope == req_scope or s.scope == GLOBAL_SCOPE]
            return matched[-max(1, limit) :]

    def get(self, *, player: str, scope: str) -> VisionSnapshot | None:
        items = self.recent(player=player, scope=scope, limit=1)
        return items[-1] if items else None

    def select_for_query(self, *, player: str, scope: str, query_text: str) -> VisionSnapshot | None:
        frames = self.recent(player=player, scope=scope)
        return select_frame_for_query(frames, query_text)

    def age_sec(self, snap: VisionSnapshot) -> int:
        return max(0, int(self._clock() - snap.ts))


_CAPTION_SYSTEM = (
    "Ты описываешь скриншот из Minecraft для кратковременной памяти.\n"
    "Дай 1 короткую фактологическую фразу на русском (до 20 слов): кто/что прямо на экране "
    "(мобы с цветом, например белая овца/крипер; постройки, машины, биом, блок под прицелом, что слева/справа).\n"
    "Без шуток, без оценок, без мата. Только факты."
)


def summarize_vision_frame(
    router: Any,
    image_b64: str,
    *,
    image_mime: str = "image/jpeg",
    looking_at: str = "",
) -> str:
    """Generate a concise 1-line factual Russian description of a screenshot."""
    if router is None or not getattr(router, "ready", False) or not image_b64:
        return ""
    hint = f" Блок под прицелом: {looking_at}." if looking_at else ""
    messages = [
        {"role": "system", "content": _CAPTION_SYSTEM},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": f"Что видно на этом скриншоте Minecraft?{hint}"},
                {"type": "image_url", "image_url": {"url": f"data:{image_mime};base64,{image_b64}"}},
            ],
        },
    ]
    res = router.complete(
        messages,
        temperature=0.0,
        max_tokens=90,
        reasoning_effort="low",
    )
    cleaned = strip_think_and_html(getattr(res, "content", "") or "")
    one_line = " ".join(cleaned.split()).strip()
    return one_line[:200]
