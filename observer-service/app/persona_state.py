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
import math
import os
import random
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
    target_player: str | None = None
    urgent: bool = False
    recent_kinds: tuple[str, ...] = ()


_ANCHOR_PRIORITY: dict[str, int] = {
    "mishap_spree": 0,
    "low_vitals": 1,
    "single_mishap": 2,
    "player_afk": 3,
    "insomnia": 4,
    "memory_followup": 5,
    "auto_peek": 6,
    "chat_silence": 7,
}
_URGENT_ANCHORS = frozenset({"low_vitals", "single_mishap", "mishap_spree"})
_QUIET_ALLOWED_ANCHORS = frozenset({"mishap_spree", "low_vitals", "single_mishap", "memory_followup"})


class ProactiveArbiter:
    """RimWorld + Poisson per-player autonomy gate with urgent bypass, anti-flood, and On/Off pacing."""

    def __init__(
        self,
        *,
        min_silence_sec: float = 900.0,
        min_proactive_interval_sec: float = 1080.0,
        reason_dedup_sec: float = 2700.0,
        global_min_spacing_sec: float = 180.0,
        urgent_min_silence_sec: float = 120.0,
        urgent_min_interval_sec: float = 300.0,
        max_ceiling_sec: float = 1500.0,
        poisson_window: bool = False,
        world_min_interval_sec: float = 1500.0,
        world_order_interval_sec: float | None = None,
        world_probability: float = 0.25,
        order_cooldown_sec: float = 900.0,
        max_gifts_per_hour: int = 2,
        rng: random.Random | None = None,
    ) -> None:
        self.min_silence_sec = max(0.0, float(min_silence_sec))
        self.min_proactive_interval_sec = max(0.0, float(min_proactive_interval_sec))
        self.reason_dedup_sec = max(0.0, float(reason_dedup_sec))
        self.global_min_spacing_sec = max(0.0, float(global_min_spacing_sec))
        self.urgent_min_silence_sec = max(0.0, float(urgent_min_silence_sec))
        self.urgent_min_interval_sec = max(0.0, float(urgent_min_interval_sec))
        self.max_ceiling_sec = max(self.min_proactive_interval_sec, float(max_ceiling_sec))
        self.poisson_window = bool(poisson_window)
        self.world_min_interval_sec = max(0.0, float(world_min_interval_sec))
        self.world_order_interval_sec = (
            max(0.0, float(world_order_interval_sec))
            if world_order_interval_sec is not None
            else min(self.world_min_interval_sec, 180.0)
        )
        self.world_probability = max(0.0, min(1.0, float(world_probability)))
        self.order_cooldown_sec = max(0.0, float(order_cooldown_sec))
        self.max_gifts_per_hour = max(0, int(max_gifts_per_hour))
        self._rng = rng if rng is not None else random.Random()

        self._lock = threading.Lock()
        self.last_activity_ts: float = 0.0
        self._global_unscoped_activity_ts: float = 0.0
        self._player_activity_ts: dict[str, float] = {}

        self.last_proactive_ts: float = 0.0
        self._player_proactive_ts: dict[str, float] = {}

        self.last_kind_ts: dict[str, float] = {}
        self._player_kind_ts: dict[tuple[str, str], float] = {}

        self._player_missed_rolls: dict[str, int] = {}
        self._player_recent_kinds: dict[str, deque[str]] = {}
        self._player_world_ts: dict[str, float] = {}
        self._player_recent_effects: dict[str, deque[str]] = {}
        self._requester_order_ts: dict[str, float] = {}
        self._player_gift_ts: dict[str, deque[float]] = {}

        self.total_sent: int = 0
        self.total_blocked: int = 0

    @classmethod
    def from_env(cls) -> ProactiveArbiter:
        def _fenv(name: str, default: str) -> float:
            raw = (os.getenv(name) or "").strip().strip('"').strip("'")
            try:
                return float(raw) if raw else float(default)
            except ValueError:
                return float(default)

        return cls(
            min_silence_sec=_fenv("PROACTIVE_MIN_SILENCE_SEC", "360"),
            min_proactive_interval_sec=_fenv("PROACTIVE_MIN_INTERVAL_SEC", "600"),
            reason_dedup_sec=_fenv("PROACTIVE_REASON_DEDUP_SEC", "2700"),
            global_min_spacing_sec=_fenv("PROACTIVE_GLOBAL_SPACING_SEC", "180"),
            urgent_min_silence_sec=_fenv("PROACTIVE_URGENT_SILENCE_SEC", "120"),
            urgent_min_interval_sec=_fenv("PROACTIVE_URGENT_INTERVAL_SEC", "300"),
            max_ceiling_sec=_fenv("PROACTIVE_MAX_CEILING_SEC", "1500"),
            world_min_interval_sec=_fenv("PROACTIVE_WORLD_INTERVAL_SEC", "1500"),
            world_order_interval_sec=_fenv("PROACTIVE_WORLD_ORDER_INTERVAL_SEC", "180"),
            world_probability=_fenv("PROACTIVE_WORLD_PROB", "0.25"),
            order_cooldown_sec=_fenv("PROACTIVE_ORDER_COOLDOWN_SEC", "900"),
            poisson_window=True,
        )

    @staticmethod
    def _pkey(player: str | None) -> str:
        return (player or "").strip().lower()

    def record_activity(self, ts: float | None = None, *, player: str | None = None) -> None:
        val = ts if ts is not None else time.time()
        pkey = self._pkey(player)
        with self._lock:
            self.last_activity_ts = max(self.last_activity_ts, val) if self.last_activity_ts else val
            if pkey:
                prev = self._player_activity_ts.get(pkey, 0.0)
                self._player_activity_ts[pkey] = max(prev, val) if prev else val
            else:
                self._global_unscoped_activity_ts = (
                    max(self._global_unscoped_activity_ts, val) if self._global_unscoped_activity_ts else val
                )

    def record_proactive_sent(
        self,
        kind: str,
        now: float | None = None,
        *,
        player: str | None = None,
        intervention_kind: str | None = None,
    ) -> None:
        ts = now if now is not None else time.time()
        pkey = self._pkey(player)
        with self._lock:
            self.last_proactive_ts = ts
            self.last_activity_ts = max(self.last_activity_ts, ts)
            if pkey:
                self._player_proactive_ts[pkey] = ts
                self._player_activity_ts[pkey] = max(self._player_activity_ts.get(pkey, 0.0), ts)
                self._player_missed_rolls[pkey] = 0
                if kind:
                    self._player_kind_ts[(pkey, kind)] = ts
                if intervention_kind:
                    dq = self._player_recent_kinds.setdefault(pkey, deque(maxlen=4))
                    dq.append(intervention_kind)
            else:
                self._global_unscoped_activity_ts = max(self._global_unscoped_activity_ts, ts)
            if kind:
                self.last_kind_ts[kind] = ts
            self.total_sent += 1

    def _target_world_cd(self, player: str | None, interval_sec: float, *, now: float | None = None) -> float:
        t = time.time() if now is None else float(now)
        pkey = self._pkey(player)
        if not pkey or interval_sec <= 0.0:
            return 0.0
        with self._lock:
            last_w = self._player_world_ts.get(pkey, 0.0)
            if last_w <= 0.0:
                return 0.0
            return max(0.0, interval_sec - (t - last_w))

    def world_cooldown_remaining(self, player: str | None, *, now: float | None = None) -> float:
        return self._target_world_cd(player, self.world_min_interval_sec, now=now)

    def world_order_cooldown_remaining(self, player: str | None, *, now: float | None = None) -> float:
        return self._target_world_cd(player, self.world_order_interval_sec, now=now)

    def recent_world_effects(self, player: str | None) -> tuple[str, ...]:
        pkey = self._pkey(player)
        if not pkey:
            return ()
        with self._lock:
            return tuple(self._player_recent_effects.get(pkey, ()))

    def can_give_item_gift(self, player: str | None, *, now: float | None = None) -> bool:
        t = time.time() if now is None else float(now)
        pkey = self._pkey(player)
        if not pkey or self.max_gifts_per_hour <= 0:
            return False
        with self._lock:
            dq = self._player_gift_ts.get(pkey)
            if not dq:
                return True
            while dq and (t - dq[0]) >= 3600.0:
                dq.popleft()
            return len(dq) < self.max_gifts_per_hour

    def choose_channel(self, player: str | None, *, proactive_mode: str = "on", now: float | None = None) -> str:
        mode = (proactive_mode or "on").strip().lower()
        if mode != "on" or self.world_probability <= 0.0:
            return "DM"
        if self.world_cooldown_remaining(player, now=now) > 0.0:
            return "DM"
        return "WORLD" if self._rng.random() <= self.world_probability else "DM"

    def record_world_sent(
        self,
        player: str | None,
        effect_id: str,
        *,
        is_item_gift: bool = False,
        now: float | None = None,
    ) -> None:
        ts = time.time() if now is None else float(now)
        pkey = self._pkey(player)
        if not pkey:
            return
        with self._lock:
            self._player_world_ts[pkey] = ts
            if effect_id:
                dq = self._player_recent_effects.setdefault(pkey, deque(maxlen=4))
                dq.append(effect_id)
            if is_item_gift:
                gdq = self._player_gift_ts.setdefault(pkey, deque(maxlen=8))
                while gdq and (ts - gdq[0]) >= 3600.0:
                    gdq.popleft()
                gdq.append(ts)

    def can_place_order(self, requester: str | None, *, now: float | None = None) -> bool:
        t = time.time() if now is None else float(now)
        pkey = self._pkey(requester)
        if not pkey or self.order_cooldown_sec <= 0.0:
            return True
        with self._lock:
            last_o = self._requester_order_ts.get(pkey, 0.0)
            return last_o <= 0.0 or (t - last_o) >= self.order_cooldown_sec

    def record_order_placed(self, requester: str | None, *, now: float | None = None) -> None:
        ts = time.time() if now is None else float(now)
        pkey = self._pkey(requester)
        if not pkey:
            return
        with self._lock:
            self._requester_order_ts[pkey] = ts

    def _poisson_passes(self, pkey: str, *, anchor_ts: float, now: float) -> bool:
        if anchor_ts <= 0.0 or (now - anchor_ts) >= self.max_ceiling_sec:
            return True
        elapsed_over = max(0.0, (now - anchor_ts) - self.min_proactive_interval_sec)
        horizon = max(60.0, self.max_ceiling_sec - self.min_proactive_interval_sec)
        lam = 1.6 / horizon
        missed = self._player_missed_rolls.get(pkey, 0)
        prob = min(0.98, (1.0 - math.exp(-lam * elapsed_over)) + min(0.25, 0.06 * missed) + 0.15)
        if self._rng.random() <= prob:
            return True
        self._player_missed_rolls[pkey] = missed + 1
        return False

    def evaluate(
        self,
        *,
        anchors: list[dict[str, Any]],
        online_players: list[str],
        now: float | None = None,
        force: bool = False,
    ) -> ProactiveDecision:
        t = now if now is not None else time.time()
        with self._lock:
            if not online_players:
                self.total_blocked += 1
                return ProactiveDecision(False, "no_online_players")
            if not anchors:
                self.total_blocked += 1
                return ProactiveDecision(False, "no_anchors")

            ordered = sorted(anchors, key=lambda a: _ANCHOR_PRIORITY.get(str(a.get("kind") or ""), 9))
            if force:
                chosen = ordered[0]
                target = str(chosen.get("player") or "").strip() or None
                pkey = self._pkey(target)
                recent = tuple(self._player_recent_kinds.get(pkey, ())) if pkey else ()
                return ProactiveDecision(
                    True,
                    "forced",
                    anchor=chosen,
                    target_player=target,
                    urgent=str(chosen.get("kind") or "") in _URGENT_ANCHORS,
                    recent_kinds=recent,
                )

            has_player_specific = any(self._pkey(a.get("player")) for a in ordered)
            if (
                has_player_specific
                and self.last_proactive_ts > 0
                and (t - self.last_proactive_ts) < self.global_min_spacing_sec
                and not self._all_legacy_unscoped(ordered, t)
            ):
                pass  # checked per-anchor below

            block_reason = "all_anchors_deduped"
            for anchor in ordered:
                kind = str(anchor.get("kind") or "pulse")
                urgent = kind in _URGENT_ANCHORS
                target = str(anchor.get("player") or "").strip() or None
                pkey = self._pkey(target)

                mode = str(anchor.get("proactive_mode") or "on").strip().lower()
                if mode == "off":
                    block_reason = "proactive_off"
                    continue
                if mode == "quiet" and kind not in _QUIET_ALLOWED_ANCHORS:
                    block_reason = "quiet_mode"
                    continue

                player_pro_ts = self._player_proactive_ts.get(pkey, 0.0) if pkey else self.last_proactive_ts
                if player_pro_ts <= 0 and pkey and pkey not in self._player_activity_ts and self.last_proactive_ts > 0:
                    # Legacy caller never scoped by player -> use global interval
                    player_pro_ts = self.last_proactive_ts
                eff_interval = self.urgent_min_interval_sec if urgent else self.min_proactive_interval_sec
                if player_pro_ts > 0 and (t - player_pro_ts) < eff_interval:
                    block_reason = "proactive_cooldown"
                    continue

                if (
                    pkey
                    and self.last_proactive_ts > 0
                    and (t - self.last_proactive_ts) < self.global_min_spacing_sec
                ):
                    block_reason = "global_spacing"
                    continue

                if not pkey:
                    act_ts = self.last_activity_ts
                elif self._global_unscoped_activity_ts > 0 and pkey not in self._player_activity_ts:
                    act_ts = self._global_unscoped_activity_ts
                else:
                    act_ts = self._player_activity_ts.get(pkey, self._global_unscoped_activity_ts)

                eff_silence = self.urgent_min_silence_sec if urgent else self.min_silence_sec
                if act_ts > 0 and (t - act_ts) < eff_silence:
                    block_reason = "recent_activity"
                    continue

                last_k = (
                    self._player_kind_ts.get((pkey, kind), 0.0)
                    if (pkey and (pkey, kind) in self._player_kind_ts)
                    else self.last_kind_ts.get(kind, 0.0)
                )
                if last_k > 0 and (t - last_k) < self.reason_dedup_sec:
                    block_reason = "all_anchors_deduped"
                    continue

                if self.poisson_window and not urgent:
                    ref_ts = max(player_pro_ts, act_ts)
                    if not self._poisson_passes(pkey, anchor_ts=ref_ts, now=t):
                        block_reason = "poisson_wait"
                        continue

                recent = tuple(self._player_recent_kinds.get(pkey, ())) if pkey else ()
                return ProactiveDecision(
                    True,
                    "ok",
                    anchor=anchor,
                    target_player=target,
                    urgent=urgent,
                    recent_kinds=recent,
                )

            self.total_blocked += 1
            return ProactiveDecision(False, block_reason)

    @staticmethod
    def _all_legacy_unscoped(anchors: list[dict[str, Any]], _t: float) -> bool:
        return all(not str(a.get("player") or "").strip() for a in anchors)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "total_sent": self.total_sent,
                "total_blocked": self.total_blocked,
                "min_silence_sec": self.min_silence_sec,
                "min_proactive_interval_sec": self.min_proactive_interval_sec,
                "global_min_spacing_sec": self.global_min_spacing_sec,
                "max_ceiling_sec": self.max_ceiling_sec,
                "poisson_window": self.poisson_window,
                "tracked_players": len(self._player_activity_ts),
            }
