"""Storyteller & intervention contract for Bog A ("Шалости и вмешательства Бога А").

Phase 1 delivers all planned interventions over channel='DM' (F7 private chat + HUD overlay),
while reserving 'WORLD' (SkyExecutor boons/pranks/karma) and 'BODY' (Season 2 drone/NPC) for later phases.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Literal

InterventionKind = Literal["boon", "banter", "prank", "karma"]
InterventionChannel = Literal["DM", "WORLD", "BODY"]
RelationTone = Literal["warm", "neutral", "prickly", "hostile"]

HARSH_KINDS = frozenset({"karma", "prank"})

_KIND_LABELS_RU: dict[str, str] = {
    "boon": "подгон/забота",
    "banter": "подкол/диалог",
    "prank": "шалость",
    "karma": "карма/наезд",
}

_TONE_INSTRUCTIONS_RU: dict[str, str] = {
    "warm": "отношение тёплое — беззлобно подначь, прояви заботу по-свойски",
    "neutral": "отношение ровное — живой стёб или замечание по ситуации",
    "prickly": "раздражён игроком — язви сухо и колко",
    "hostile": "сильное раздражение — жёсткий сарказм, попрекни косяками (без длинных лекций)",
}


@dataclass(frozen=True)
class BogIntervention:
    intervention_id: str
    kind: InterventionKind
    channel: InterventionChannel
    target_player: str
    reason: str
    relation_tone: RelationTone
    intensity: float
    anchor: dict[str, Any] = field(default_factory=dict)
    safety_flags: dict[str, bool] = field(
        default_factory=lambda: {"allow_skip": False, "non_destructive": True}
    )


def compute_relation_tone(relation: dict[str, Any] | None) -> RelationTone:
    if not isinstance(relation, dict):
        return "neutral"
    respect = float(relation.get("respect", 0.5))
    annoyance = float(relation.get("annoyance", 0.2))
    trust = float(relation.get("trust", 0.5))
    if annoyance >= 0.72 or (annoyance >= 0.55 and trust < 0.35):
        return "hostile"
    if annoyance >= 0.45 or respect < 0.30:
        return "prickly"
    if (trust >= 0.65 and annoyance < 0.35) or (respect >= 0.70 and annoyance < 0.40):
        return "warm"
    return "neutral"


def plan_intervention(
    anchor: dict[str, Any],
    *,
    target_player: str,
    relation: dict[str, Any] | None = None,
    mood_code: str = "ugar",
    recent_kinds: list[str] | tuple[str, ...] = (),
    channel: InterventionChannel = "DM",
) -> BogIntervention:
    """Plan an ArthurTech Storyteller intervention balanced by relations, MoodEngine, and On/Off tension wave."""
    reason = str(anchor.get("kind") or "pulse").strip() or "pulse"
    tone = compute_relation_tone(relation)
    recent_tail = [str(k).strip().lower() for k in list(recent_kinds)[-2:]]
    in_cooloff = len(recent_tail) >= 2 and all(k in HARSH_KINDS for k in recent_tail)

    kind: InterventionKind = "banter"
    intensity = 0.5

    if in_cooloff:
        kind = "boon" if (tone == "warm" or reason in {"low_vitals", "memory_followup"}) else "banter"
        intensity = 0.35
    elif reason == "single_mishap":
        if tone in {"hostile", "prickly"} or mood_code == "pohui":
            kind = "karma"
            intensity = 0.8 if tone == "hostile" else 0.65
        else:
            kind = "prank"
            intensity = 0.6
    elif reason == "low_vitals":
        if tone == "warm":
            kind = "boon"
            intensity = 0.55
        elif tone == "hostile":
            kind = "prank"
            intensity = 0.65
        else:
            kind = "banter"
            intensity = 0.5
    elif reason == "memory_followup":
        kind = "boon" if tone in {"warm", "neutral"} else "banter"
        intensity = 0.45
    elif reason in {"player_afk", "insomnia", "auto_peek"}:
        kind = "prank" if (mood_code == "ugar" or tone in {"prickly", "hostile"}) else "banter"
        intensity = 0.55

    return BogIntervention(
        intervention_id=f"intv-{uuid.uuid4().hex[:8]}",
        kind=kind,
        channel=channel,
        target_player=target_player,
        reason=reason,
        relation_tone=tone,
        intensity=intensity,
        anchor=dict(anchor),
    )


def format_intervention_prompt_hint(intervention: BogIntervention) -> str:
    kind_ru = _KIND_LABELS_RU.get(intervention.kind, intervention.kind)
    tone_hint = _TONE_INSTRUCTIONS_RU.get(intervention.relation_tone, "")
    target = intervention.target_player or "игроку"
    return (
        f"[ПРОАКТИВНОЕ ЛС / СЦЕНАРИЙ: {kind_ru} | повод={intervention.reason} | "
        f"канал=F7 ЛС ({intervention.channel})] Пиши лично игроку {target} в приватную личку "
        f"(другие игроки это не видят; {tone_hint}). Реагируй коротко и живо (1-3 строки), НИКОГДА не возвращай SKIP."
    )
