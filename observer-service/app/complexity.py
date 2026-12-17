"""Deterministic 0ms turn complexity router and Arthur-style interjection picker."""

from __future__ import annotations

import os
import random
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

_VALID_EFFORTS = {"minimal", "low", "medium", "high"}

_GT_TECH_RE = re.compile(
    r"(?:\b(?:скрафт|крафт|рецепт|схем|подключ|провод|кабел|буфер|генератор|турбин|тигл|домн|станок|станка|чпу|энерг|напряжен|ампер|жидкост|пар|тильт|машин|механизм|мультиблок|не\s+работа|не\s+пашет|почему\s+не|из\s+чего|куда\s+тык|jei)\b)",
    re.IGNORECASE,
)

_QUESTION_RE = re.compile(
    r"(?:\?|\b(?:почему|зачем|как\s+(?:мне|тут|это|сделать|собрать|открыть|включить|найти)|что\s+(?:такое|делать|значить|происходит|рядом|вокруг)|где\s+(?:мой|найти|взять|сундук|схрон)|сколько\s+|кто\s+так|помнишь|расскажи|объясни|помоги)\b)",
    re.IGNORECASE,
)


def _env_effort(name: str, default: str) -> str:
    val = (os.getenv(name) or default).strip().lower()
    return val if val in _VALID_EFFORTS else default


@dataclass(frozen=True)
class ComplexityDecision:
    effort: str
    category: str
    allow_interjection: bool
    reason: str


def classify_turn(
    events: list[dict[str, Any]],
    *,
    has_image: bool = False,
    has_guide: bool = False,
    events_text: str = "",
) -> ComplexityDecision:
    """Classify turn reasoning_effort and interjection category in 0ms without LLM calls."""
    vision_effort = _env_effort("VISION_REASONING_EFFORT", "medium")
    high_effort = _env_effort("HIGH_REASONING_EFFORT", "high")
    banter_effort = _env_effort("BANTER_REASONING_EFFORT", "minimal")

    if has_image:
        return ComplexityDecision(
            effort=vision_effort,
            category="vision",
            allow_interjection=True,
            reason="image_attached",
        )

    event_types = {str(ev.get("type") or "").strip().lower() for ev in events if isinstance(ev, dict)}
    if has_guide:
        return ComplexityDecision(
            effort=high_effort,
            category="gt_guide",
            allow_interjection=True,
            reason="guide_context",
        )

    raw_texts: list[str] = []
    for ev in events:
        if not isinstance(ev, dict):
            continue
        payload = ev.get("payload")
        if isinstance(payload, dict):
            for key in ("message", "caption", "reason", "reasons"):
                val = payload.get(key)
                if isinstance(val, str) and val.strip():
                    raw_texts.append(val.strip())
    combined = " ".join(raw_texts) or (events_text or "")

    if _GT_TECH_RE.search(combined):
        return ComplexityDecision(
            effort=high_effort,
            category="gt_guide",
            allow_interjection=True,
            reason="gt_diagnostic_or_craft",
        )

    if _QUESTION_RE.search(combined) or len(combined.split()) >= 12:
        return ComplexityDecision(
            effort=high_effort,
            category="complex",
            allow_interjection=True,
            reason="question_or_long",
        )

    if "player_report" in event_types or "tilt_discharge" in event_types:
        return ComplexityDecision(
            effort="medium",
            category="complex",
            allow_interjection=False,
            reason="reactive_incident",
        )

    return ComplexityDecision(
        effort=banter_effort,
        category="common",
        allow_interjection=False,
        reason="banter_or_routine",
    )


INTERJECTION_POOLS: dict[str, tuple[str, ...]] = {
    "vision": (
        "ща гляну",
        "че за хуйня ща",
        "ща посмотрим",
    ),
    "gt_guide": (
        "ебаные заводы твои снова",
        "бля опять киберпанк ебаный",
        "я разраб дахуя чтоли?",
    ),
    "complex": (
        "ща погоди",
        "бляяя ща",
    ),
    "common": (
        "ща",
        "ща погоди",
        "бляяя ща",
        "ща гляну",
    ),
}

_HARSH_PHRASES = frozenset(
    {
        "че за хуйня ща",
        "ебаные заводы твои снова",
        "бля опять киберпанк ебаный",
        "я разраб дахуя чтоли?",
        "бляяя ща",
    }
)


class InterjectionPicker:
    """Thread-safe Arthur interjection rotator mixing 60% thematic + 40% common pools."""

    def __init__(
        self,
        *,
        cooldown_sec: float = 18.0,
        recent_window: int = 4,
        time_fn: Callable[[], float] | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self.cooldown_sec = max(0.0, float(cooldown_sec))
        self._recent: deque[str] = deque(maxlen=max(1, int(recent_window)))
        self._time_fn = time_fn or time.monotonic
        self._rng = rng or random.Random()
        self._lock = threading.Lock()
        self._last_ts: float = -1e9

    def pick(self, category: str, *, mood_code: str = "ugar") -> str | None:
        """Select a non-repeating Arthur interjection if global cooldown has elapsed."""
        now = float(self._time_fn())
        with self._lock:
            if (now - self._last_ts) < self.cooldown_sec:
                return None

            thematic = INTERJECTION_POOLS.get(category, ())
            common = INTERJECTION_POOLS["common"]
            use_thematic = bool(thematic) and self._rng.random() < 0.60
            pool = list(thematic if use_thematic else common)
            fresh = [p for p in pool if p not in self._recent]
            if not fresh:
                alt = list(common if use_thematic else thematic)
                fresh = [p for p in (pool + alt) if p not in self._recent]
            if not fresh:
                fresh = [p for p in (pool + list(common)) if p != (self._recent[-1] if self._recent else None)]
            if not fresh:
                fresh = pool or list(common)

            harsh_mood = (mood_code or "").strip().lower() in {"pot", "pohui", "no_sweat"}
            weights = [
                (2.2 if harsh_mood else 0.7) if phrase in _HARSH_PHRASES else (0.8 if harsh_mood else 1.8)
                for phrase in fresh
            ]
            chosen = self._rng.choices(fresh, weights=weights, k=1)[0]
            self._recent.append(chosen)
            self._last_ts = now
            return chosen
