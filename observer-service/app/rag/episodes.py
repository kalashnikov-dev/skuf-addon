"""Surprise/emotion peak gate for episodic memory (`episodes`) with 0 routine LLM calls."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

PROTECTED_INCIDENT_TAGS = frozenset({"tilt", "death", "drama", "lie", "conflict"})

_PROMISE_RE = re.compile(
    r"(?:\bобеща\w*\b|\bклянусь\b|\bзаруби\s+на\s+носу\b|\bдо\s+завтра\b|\bспорим\b)",
    re.IGNORECASE | re.UNICODE,
)
_LIE_OR_CONFLICT_RE = re.compile(
    r"(?:\bврёшь\b|\bврешь\b|\bнаврал\w*\b|\bспиздел\w*\b|\bпиздиш\w*\b|\bобманул\w*\b|\bподставил\w*\b)",
    re.IGNORECASE | re.UNICODE,
)


@dataclass
class EpisodeCandidate:
    summary: str
    emotion_tag: str
    importance: float = 0.75
    participants: list[str] = field(default_factory=list)


def maybe_build_episode_for_event(etype: str, player: str | None, payload: dict[str, Any] | None) -> EpisodeCandidate | None:
    """Return a concise 1-2 sentence EpisodeCandidate ONLY on surprise/emotion peaks; else None."""
    data = payload if isinstance(payload, dict) else {}
    actor = str(data.get("nearest_player") or player or "Игрок").strip() or "Игрок"

    if etype == "tilt_discharge":
        cables = int(data.get("cables_melted") or 0)
        gear = int(data.get("gear_exploded") or 0)
        machine = str(data.get("machine") or "машина").strip()
        if cables <= 0 and gear <= 0:
            return None
        summary = f"{actor} доигрался со скрытым тильтом на {machine}: спалено кабелей {cables}, взорвано блоков {gear}."
        return EpisodeCandidate(
            summary=summary,
            emotion_tag="tilt",
            importance=0.88 if gear > 0 else 0.80,
            participants=[actor],
        )

    if etype == "player_report":
        target = str(data.get("target") or "кого-то").strip()
        custom_reason = str(data.get("custom_reason") or "").strip()
        reasons = data.get("reasons") or []
        reason_txt = custom_reason or (str(reasons[0]).strip() if reasons else "без причины")
        is_self = bool(data.get("self_report")) or target.lower() in {"бог а", "bog a", "boga", "артур"}
        participants = [p for p in (actor, target) if p and p.lower() not in {"кого-то", "бог а", "bog a", "boga", "артур"}]
        if is_self:
            summary = f"{actor} вкатил рапорт F8 прямо на Бога А (повод: {reason_txt})."
        else:
            summary = f"{actor} кинул рапорт F8 на {target} (повод: {reason_txt})."
        return EpisodeCandidate(
            summary=summary,
            emotion_tag="drama",
            importance=0.85 if is_self else 0.78,
            participants=participants or [actor],
        )

    if etype == "death":
        cause = str(data.get("cause") or "").strip()
        summary = f"{actor} нелепо сдох" + (f" ({cause})." if cause else ".")
        return EpisodeCandidate(
            summary=summary,
            emotion_tag="death",
            importance=0.76,
            participants=[actor],
        )

    if etype == "quest_milestone":
        title = str(data.get("quest_title") or data.get("chapter_title") or "").strip()
        if not title:
            return None
        return EpisodeCandidate(
            summary=f"{actor} закрыл веху квестов: «{title}».",
            emotion_tag="milestone",
            importance=0.78,
            participants=[actor],
        )

    if etype == "dimension":
        dim = str(data.get("to") or data.get("dimension") or "").strip()
        if not dim:
            return None
        return EpisodeCandidate(
            summary=f"{actor} впервые шагнул в измерение {dim}.",
            emotion_tag="milestone",
            importance=0.74,
            participants=[actor],
        )

    if etype == "chat":
        msg = str(data.get("message") or "").strip()
        if not msg:
            return None
        if _LIE_OR_CONFLICT_RE.search(msg):
            return EpisodeCandidate(
                summary=f"{actor} устроил разборку или спор: «{msg[:140]}».",
                emotion_tag="conflict",
                importance=0.80,
                participants=[actor],
            )
        if _PROMISE_RE.search(msg):
            return EpisodeCandidate(
                summary=f"{actor} дал слово/обещание: «{msg[:140]}».",
                emotion_tag="promise",
                importance=0.76,
                participants=[actor],
            )
        return None

    return None
