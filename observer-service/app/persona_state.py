"""Runtime persona dynamics for Bog A (Live Arthur v2.5):
- AntiRepeatTracker: sliding-window cliché/opening guard (prevents 'ахах ...' monotony).
- MoodEngine: stateful mood with time-of-day baseline, event triggers, shift markers & JSON persistence.
- ProactiveArbiter: Signal-first autonomy gate (silence + anchor + per-reason dedup + cooldown).

All outputs are compact Russian lines injected into the dynamic user tail so the static
system prompt prefix remains byte-identical for provider prompt caching.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger("observer.persona_state")

_TOKEN_RE = re.compile(r"[a-zA-Zа-яА-ЯёЁ0-9]+")

# Canonical opening families so 'ахах', 'ахаха', 'ахахах', 'хаха' collapse to one bucket.
_OPENING_FAMILIES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^(?:а?(?:ха)+х?|хах+а*|ах+а+х*|лол)$"), "ахах/хаха"),
    (re.compile(r"^(?:кароч|короч|короче)$"), "кароч/короче"),
    (re.compile(r"^(?:бля|блять|блядь|мля)$"), "бля"),
    (re.compile(r"^(?:ну|нуу+)$"), "ну"),
    (re.compile(r"^(?:хз|хуй)$"), "хз"),
    (re.compile(r"^(?:че|чё|шо)$"), "че"),
]


def _normalize_opener(word: str) -> str:
    w = (word or "").strip().lower().replace("ё", "е")
    for pat, label in _OPENING_FAMILIES:
        if pat.match(w):
            return label
    return w


class AntiRepeatTracker:
    """Tracks recent Bog A replies to detect overused openings and inject a tail anti-repeat cue."""

    def __init__(self, maxlen: int = 8) -> None:
        self._lock = threading.Lock()
        self._replies: deque[str] = deque(maxlen=max(3, maxlen))
        self._openers: deque[str] = deque(maxlen=max(3, maxlen))

    def record(self, reply: str | None) -> None:
        text = (reply or "").strip()
        if not text:
            return
        m = _TOKEN_RE.search(text)
        opener = _normalize_opener(m.group(0)) if m else ""
        with self._lock:
            self._replies.append(text)
            if opener:
                self._openers.append(opener)

    def build_hint(self) -> str:
        with self._lock:
            return self._build_hint_locked()

    def _build_hint_locked(self) -> str:
        if len(self._openers) < 2:
            return ""
        recent_4 = list(self._openers)[-4:]
        counts = Counter(recent_4)
        overused = [tok for tok, cnt in counts.most_common(3) if cnt >= 2]
        last_opener = recent_4[-1]
        if not overused and len(self._openers) >= 3 and len(set(recent_4[-2:])) == 1:
            overused = [last_opener]
        if not overused:
            return ""
        banned = ", ".join(f"«{tok}»" for tok in overused)
        return (
            f"[АНТИ-ПОВТОР] в последних репликах ты слишком часто начинал с {banned}. "
            "начни эту реплику иначе — сразу к сути, короткой реакцией или вопросом, без этих зачинов."
        )

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "window": len(self._replies),
                "recent_openers": list(self._openers)[-5:],
                "active_hint": bool(self._build_hint_locked()),
            }


@dataclass
class MoodSpec:
    code: str
    label_ru: str
    prompt_cue: str
    temp_delta: float = 0.0


MOOD_SPECS: dict[str, MoodSpec] = {
    "ugar": MoodSpec(
        code="ugar",
        label_ru="Угар",
        prompt_cue="режим Угар — игроки горят и косячат, а тебе смешно, подъёбываешь на расслабоне (1-4 короткие строки строчными)",
        temp_delta=0.08,
    ),
    "pot": MoodSpec(
        code="pot",
        label_ru="Пот",
        prompt_cue="режим Пот — игроки чиллят или тупят, ты заведённый, придираешься и подгоняешь по делу (строчными без сплошного капса, 1-4 короткие строки)",
        temp_delta=-0.04,
    ),
    "no_sweat": MoodSpec(
        code="no_sweat",
        label_ru="Не потеем",
        prompt_cue="режим Не потеем — тебя явно цепляет, язвишь, но упорно отнекиваешься в духе «да мне ваще похуй / реально» (не копируй фразу дословно, привяжи к событию, 1-4 строки)",
        temp_delta=0.02,
    ),
    "pohui": MoodSpec(
        code="pohui",
        label_ru="Ваще похуй",
        prompt_cue="режим Ваще похуй (гарь) — максимально сухо и жёстко, строго 1-2 коротких обрубка в духе «ваще пох / сгорело нахуй» (не копируй пример дословно, привяжи к тому что реально случилось)",
        temp_delta=-0.08,
    ),
}

_RAGE_CHAT_RE = re.compile(
    r"(?:бля|сука|пиздец|нахуй|заебал|сгорел|ебаный|хуйн|горю|тильт|какого хуя|!!!)",
    re.IGNORECASE,
)


@dataclass
class MoodState:
    current: str = "ugar"
    previous: str = "ugar"
    intensity: float = 0.5
    turns_in_mood: int = 0
    last_shift: str | None = None
    updated_at: float = field(default_factory=time.time)


class MoodEngine:
    """Canonical SkufAddon counter-phase mood engine with atomic JSON persistence.

    Counter-phase rule:
    - Players rage/die/melt cables (Pot/Gar) -> Bog A goes Ugar (or Vashe Pohui on spree/overload).
    - Players chill/progress/AFK (Ugar)      -> Bog A goes Pot (nags/rushes them).
    - F8 reports / disputes                  -> Bog A goes Ne Poteem (denial).
    """

    def __init__(self, persist_path: Path | None = None) -> None:
        self.persist_path = Path(persist_path) if persist_path else None
        self._lock = threading.Lock()
        self.state = self._load_or_init()

    def _baseline_for_hour(self, hour: int | None = None) -> str:
        h = datetime.now().hour if hour is None else hour
        if 1 <= h < 7:
            return "pohui"
        return "ugar"

    def _load_or_init(self) -> MoodState:
        if self.persist_path and self.persist_path.exists():
            try:
                raw = json.loads(self.persist_path.read_text(encoding="utf-8"))
                cur = str(raw.get("current") or "ugar")
                if cur in MOOD_SPECS:
                    return MoodState(
                        current=cur,
                        previous=str(raw.get("previous") or cur),
                        intensity=float(raw.get("intensity", 0.5)),
                        turns_in_mood=int(raw.get("turns_in_mood", 0)),
                        last_shift=raw.get("last_shift"),
                        updated_at=float(raw.get("updated_at", time.time())),
                    )
            except Exception:
                logger.exception("Failed to load mood state from %s", self.persist_path)
        return MoodState(current=self._baseline_for_hour(), intensity=0.5)

    def _save(self) -> None:
        if not self.persist_path:
            return
        try:
            self.persist_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.persist_path.with_suffix(".tmp")
            payload = {
                "current": self.state.current,
                "previous": self.state.previous,
                "intensity": round(self.state.intensity, 3),
                "turns_in_mood": self.state.turns_in_mood,
                "last_shift": self.state.last_shift,
                "updated_at": self.state.updated_at,
            }
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.persist_path)
        except Exception:
            logger.exception("Failed to save mood state to %s", self.persist_path)

    def set_mood(self, mood: str, *, intensity: float = 0.65) -> str | None:
        code = (mood or "").strip().lower()
        if code not in MOOD_SPECS:
            raise ValueError(f"Unknown mood '{mood}'. Valid: {', '.join(MOOD_SPECS)}")
        with self._lock:
            prev = self.state.current
            shift = f"{prev}->{code}" if prev != code else None
            self.state.previous = prev
            self.state.current = code
            self.state.intensity = max(0.1, min(1.0, intensity))
            self.state.turns_in_mood = 0 if shift else self.state.turns_in_mood + 1
            self.state.last_shift = shift
            self.state.updated_at = time.time()
            self._save()
            return shift

    def on_events(self, events: list[dict[str, Any]]) -> str | None:
        """Update mood via counter-phase rules from incoming game events."""
        if not events:
            return None
        types = [str(e.get("type") or "") for e in events]
        target: str | None = None
        bump = 0.15

        # Detect mishap_spree inside server_pulse or multi-explosion batch
        has_mishap_spree = False
        has_afk_or_silence = False
        for ev in events:
            if ev.get("type") == "server_pulse":
                p = ev.get("payload") or {}
                anchor = p.get("anchor") if isinstance(p.get("anchor"), dict) else {}
                kind = str(anchor.get("kind") or "")
                if kind == "mishap_spree":
                    has_mishap_spree = True
                elif kind in {"player_afk", "chat_silence"}:
                    has_afk_or_silence = True

        tilt_count = sum(1 for t in types if t == "tilt_discharge")
        if has_mishap_spree or tilt_count >= 2:
            # Peak chaos -> icy 'Ваще похуй'
            target = "pohui"
            bump = 0.25
        elif "tilt_discharge" in types or "death" in types:
            # Player burning/dying -> counter-phase 'Угар' (or escalates to 'pohui' if already maxed in ugar)
            target = "pohui" if (self.state.current == "ugar" and self.state.intensity >= 0.85) else "ugar"
            bump = 0.22
        elif "player_report" in types:
            # F8 report / blaming -> 'Не потеем'; self-report hits harder & escalates into 'Пот'
            has_self_report = any(
                ev.get("type") == "player_report"
                and (
                    bool((ev.get("payload") or {}).get("self_report"))
                    or str((ev.get("payload") or {}).get("target") or "").strip().lower()
                    in {"бог а", "bog a", "boga", "артур"}
                )
                for ev in events
            )
            if has_self_report:
                if self.state.current == "no_sweat" and self.state.intensity >= 0.80:
                    target = "pot"
                    bump = 0.30
                else:
                    target = "no_sweat"
                    bump = 0.32
            else:
                target = "no_sweat"
                bump = 0.20
        elif "quest_milestone" in types or has_afk_or_silence:
            # Players chilling / smoothly progressing / AFK -> counter-phase 'Пот'
            target = "pot"
            bump = 0.18
        else:
            # Chat tone counter-phase: player raging -> 'Угар'; player super chill -> drift gently
            for ev in events:
                if ev.get("type") == "chat":
                    msg = str((ev.get("payload") or {}).get("message") or "")
                    if _RAGE_CHAT_RE.search(msg):
                        target = "ugar"
                        bump = 0.15
                        break

        with self._lock:
            prev = self.state.current
            if target is not None:
                shift = f"{prev}->{target}" if prev != target else None
                self.state.previous = prev
                self.state.current = target
                self.state.intensity = min(1.0, self.state.intensity + bump)
                self.state.turns_in_mood = 0 if shift else self.state.turns_in_mood + 1
                self.state.last_shift = shift
            else:
                self.state.turns_in_mood += 1
                self.state.intensity = max(0.25, self.state.intensity - 0.05)
                self.state.last_shift = None
                if self.state.turns_in_mood >= 6:
                    base = self._baseline_for_hour()
                    shift = f"{prev}->{base}" if prev != base else None
                    self.state.previous = prev
                    self.state.current = base
                    self.state.turns_in_mood = 0
                    self.state.last_shift = shift
                else:
                    shift = None
            self.state.updated_at = time.time()
            self._save()
            return shift

    def temperature_delta(self) -> float:
        with self._lock:
            spec = MOOD_SPECS.get(self.state.current, MOOD_SPECS["ugar"])
            return spec.temp_delta

    def prompt_hint(self) -> str:
        with self._lock:
            spec = MOOD_SPECS.get(self.state.current, MOOD_SPECS["ugar"])
            shift_note = ""
            if self.state.last_shift:
                shift_note = " (режим только что переключился)"
            return f"[РЕЖИМ БОГА А: {spec.label_ru}] {spec.prompt_cue}{shift_note}."

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            spec = MOOD_SPECS.get(self.state.current, MOOD_SPECS["ugar"])
            return {
                "code": spec.code,
                "label": spec.label_ru,
                "intensity": round(self.state.intensity, 2),
                "turns_in_mood": self.state.turns_in_mood,
                "last_shift": self.state.last_shift,
            }


@dataclass(frozen=True)
class ProactiveDecision:
    allowed: bool
    reason: str
    anchor: dict[str, Any] | None = None


class ProactiveArbiter:
    """Signal-first autonomy gate: prevents proactive spam by requiring silence, anchor, dedup, and budget."""

    def __init__(
        self,
        *,
        min_silence_sec: float = 900.0,
        min_proactive_interval_sec: float = 1080.0,
        reason_dedup_sec: float = 2700.0,
    ) -> None:
        self.min_silence_sec = max(0.0, min_silence_sec)
        self.min_proactive_interval_sec = max(0.0, min_proactive_interval_sec)
        self.reason_dedup_sec = max(0.0, reason_dedup_sec)
        self._lock = threading.Lock()
        self.last_activity_ts: float = 0.0
        self.last_proactive_ts: float = 0.0
        self.last_kind_ts: dict[str, float] = {}
        self.total_sent: int = 0
        self.total_blocked: int = 0

    def record_activity(self, ts: float | None = None) -> None:
        with self._lock:
            self.last_activity_ts = ts if ts is not None else time.time()

    def record_proactive_sent(self, kind: str, now: float | None = None) -> None:
        ts = now if now is not None else time.time()
        with self._lock:
            self.last_proactive_ts = ts
            self.last_activity_ts = ts
            if kind:
                self.last_kind_ts[kind] = ts
            self.total_sent += 1

    def evaluate(
        self,
        *,
        anchors: list[dict[str, Any]],
        online_players: list[str],
        now: float | None = None,
    ) -> ProactiveDecision:
        t = now if now is not None else time.time()
        with self._lock:
            if not online_players:
                self.total_blocked += 1
                return ProactiveDecision(False, "no_online_players")
            if not anchors:
                self.total_blocked += 1
                return ProactiveDecision(False, "no_anchors")
            if self.last_proactive_ts > 0 and (t - self.last_proactive_ts) < self.min_proactive_interval_sec:
                self.total_blocked += 1
                return ProactiveDecision(False, "proactive_cooldown")
            if self.last_activity_ts > 0 and (t - self.last_activity_ts) < self.min_silence_sec:
                self.total_blocked += 1
                return ProactiveDecision(False, "recent_activity")

            # Priority order: mishap_spree > player_afk > chat_silence > other
            prio = {"mishap_spree": 0, "player_afk": 1, "chat_silence": 2}
            ordered = sorted(anchors, key=lambda a: prio.get(str(a.get("kind") or ""), 9))
            for anchor in ordered:
                kind = str(anchor.get("kind") or "pulse")
                last_k = self.last_kind_ts.get(kind, 0.0)
                if last_k > 0 and (t - last_k) < self.reason_dedup_sec:
                    continue
                return ProactiveDecision(True, "ok", anchor=anchor)

            self.total_blocked += 1
            return ProactiveDecision(False, "all_anchors_deduped")

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "total_sent": self.total_sent,
                "total_blocked": self.total_blocked,
                "min_silence_sec": self.min_silence_sec,
                "min_proactive_interval_sec": self.min_proactive_interval_sec,
            }
