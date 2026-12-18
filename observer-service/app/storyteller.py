"""Storyteller & intervention contract for Bog A ("Шалости и вмешательства Бога А").

Phase 1 delivers all planned interventions over channel='DM' (F7 private chat + HUD overlay),
while reserving 'WORLD' (SkyExecutor boons/pranks/karma) and 'BODY' (Season 2 drone/NPC) for later phases.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any, Callable, Literal

from app.corpus import _STOP_WORDS, _ru_lemma_candidates, phonetic_skeleton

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


WORLD_CATALOG: dict[str, dict[str, Any]] = {
    "haste_buff": {"kind": "boon", "duration_sec": 60, "desc_ru": "накинул Haste (ускорение копки) на 60с"},
    "pelmeni_care": {"kind": "boon", "duration_sec": 10, "item_gift": True, "desc_ru": "подкормил пельменями с насыщением"},
    "cool_tilt": {"kind": "boon", "duration_sec": 0, "requires_machine": True, "desc_ru": "охладил скрытый тильт ближайших станков"},
    "ore_reveal": {"kind": "boon", "duration_sec": 12, "requires_cave": True, "desc_ru": "подсветил ближайшие руды в пещере на 12с"},
    "small_gift": {"kind": "boon", "duration_sec": 0, "requires_cave": True, "item_gift": True, "desc_ru": "подкинул в пещеру факелы/перекус"},
    "phantom_creeper": {"kind": "prank", "duration_sec": 0, "desc_ru": "пшикнул фантомным крипером прямо за спиной (без взрыва)"},
    "fart_smoke": {"kind": "prank", "duration_sec": 5, "desc_ru": "окутал дымом с тошнотой и слепотой на 5с"},
    "afk_nudge": {"kind": "prank", "duration_sec": 0, "requires_afk": True, "desc_ru": "сдвинул на пару блоков в сторону и развернул"},
    "god_note": {"kind": "prank", "duration_sec": 0, "desc_ru": "подкинул подписанную записку «Записка от Бога А»"},
    "peaceful_witness": {"kind": "prank", "duration_sec": 90, "desc_ru": "призвал мирного моба «Свидетель Артура» рядом"},
    "safe_lightning": {"kind": "prank", "duration_sec": 0, "desc_ru": "ударил безопасной молнией (без пожара и урона базе)"},
}


@dataclass(frozen=True)
class WorldActionSpec:
    effect_id: str
    kind: Literal["boon", "prank"]
    target_player: str
    reason: str
    note: str | None = None
    duration_sec: int = 0
    requester: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "effect_id": self.effect_id,
            "kind": self.kind,
            "target_player": self.target_player,
            "reason": self.reason,
            "duration_sec": int(self.duration_sec),
        }
        if self.note:
            out["note"] = self.note
        if self.requester:
            out["requester"] = self.requester
        return out


def pick_world_effect(
    intervention: BogIntervention,
    *,
    scene_snap: dict[str, Any] | None = None,
    recent_effects: list[str] | tuple[str, ...] = (),
    allow_item_gift: bool = True,
    explicit_effect_id: str | None = None,
) -> WorldActionSpec | None:
    """Pick a safe deterministic SkyExecutor world effect matching scene telemetry & anti-repeat."""
    snap = scene_snap if isinstance(scene_snap, dict) else {}
    in_cave = bool(snap.get("in_cave"))
    nearby_machines = snap.get("nearby_machines") if isinstance(snap.get("nearby_machines"), list) else []
    distressed = bool((intervention.anchor or {}).get("distressed_machine"))
    has_machines = bool(nearby_machines) or distressed or intervention.reason == "single_mishap"
    vitals = snap.get("vitals") if isinstance(snap.get("vitals"), dict) else {}
    food_val = int(vitals.get("food", 20) or 20)
    light_val = int(snap.get("light_level", 15) if snap.get("light_level") is not None else 15)

    target_kind: Literal["boon", "prank"] = "boon" if intervention.kind == "boon" else "prank"

    if explicit_effect_id and explicit_effect_id in WORLD_CATALOG:
        meta = WORLD_CATALOG[explicit_effect_id]
        eff_kind: Literal["boon", "prank"] = "boon" if meta["kind"] == "boon" else "prank"
        eff_note = default_god_note_text(intervention.target_player) if explicit_effect_id == "god_note" else None
        return WorldActionSpec(
            effect_id=explicit_effect_id,
            kind=eff_kind,
            target_player=intervention.target_player,
            reason=intervention.reason,
            note=eff_note,
            duration_sec=int(meta.get("duration_sec", 0)),
        )

    recent_tail = set(list(recent_effects)[-3:])
    candidates: list[tuple[int, str]] = []
    for eff_id, meta in WORLD_CATALOG.items():
        if meta["kind"] != target_kind:
            continue
        if meta.get("requires_cave") and not in_cave:
            continue
        if meta.get("item_gift") and not allow_item_gift:
            continue
        if meta.get("requires_machine") and not has_machines:
            continue
        if meta.get("requires_afk") and intervention.reason != "player_afk":
            continue

        prio = 50
        if target_kind == "boon":
            if eff_id == "cool_tilt" and distressed:
                prio = 5
            elif eff_id == "ore_reveal" and in_cave:
                prio = 10
            elif eff_id == "small_gift" and in_cave and (light_val <= 6 or food_val <= 10):
                prio = 12
            elif eff_id == "pelmeni_care" and (food_val <= 12 or intervention.reason == "low_vitals"):
                prio = 15
            elif eff_id == "haste_buff":
                prio = 25
        else:
            if eff_id == "afk_nudge" and intervention.reason == "player_afk":
                prio = 8
            elif eff_id == "phantom_creeper":
                prio = 15
            elif eff_id == "fart_smoke":
                prio = 20
            elif eff_id == "god_note":
                prio = 25
            elif eff_id == "peaceful_witness":
                prio = 30
            elif eff_id == "safe_lightning":
                prio = 35

        if eff_id in recent_tail:
            prio += 100
        candidates.append((prio, eff_id))

    if not candidates:
        return None
    candidates.sort(key=lambda pair: (pair[0], pair[1]))
    chosen_id = candidates[0][1]
    chosen_meta = WORLD_CATALOG[chosen_id]
    chosen_note = default_god_note_text(intervention.target_player) if chosen_id == "god_note" else None
    return WorldActionSpec(
        effect_id=chosen_id,
        kind=target_kind,
        target_player=intervention.target_player,
        reason=intervention.reason,
        note=chosen_note,
        duration_sec=int(chosen_meta.get("duration_sec", 0)),
    )


def format_world_action_prompt_hint(action: WorldActionSpec, *, backfire: bool = False) -> str:
    desc = WORLD_CATALOG.get(action.effect_id, {}).get("desc_ru", action.effect_id)
    if backfire:
        return (
            f"[ДЕЙСТВИЕ В МИРЕ (ОБРАТКА / BACKFIRE): ты сам наказал {action.target_player} — "
            f"{desc}] Поясни в образе, почему сам поймал обратку вместо своей цели."
        )
    return (
        f"[ДЕЙСТВИЕ В МИРЕ (ВЫПОЛНЕНО ДЛЯ {action.target_player}): {desc}] "
        f"Обыграй это как уже случившийся факт в 1-3 коротких строчках, БЕЗ выдумки других команд."
    )


_ORDER_CANCEL_RE = re.compile(r"\b(?:отмени\w*|удали\w*|сбрось)\s+(?:мои\s+)?заказ", re.IGNORECASE | re.UNICODE)
_ORDER_VERB_RE = re.compile(
    r"(?:пугн|напуг|натрав|ебан|ебаш|хуяр|в[ъь]?еб|долбан|шарах|поджар|толкн|пихн|пни|подъеб|подьеб|подшут|пошут|тролл|подкин|накур|телепорт|тпх|сдвин|пранк|шалост)",
    re.IGNORECASE | re.UNICODE,
)
_ORDER_REQUEST_VERB_RE = re.compile(
    r"\b(?:дай\w*|подай\w*|выдай\w*|кинь\w*|закинь\w*|скинь\w*|подбрось\w*|брось\w*|положи\w*|напиши\w*|отправь\w*|передай\w*|пошли\w*|призови\w*|позови\w*|сделай\w*|кинуть|закинуть|подкинуть|сделать|дать|написать|отправить|призвать|пугнуть|напугать|накурить|толкнуть|пнуть|ебануть|шарахнуть)\b",
    re.IGNORECASE | re.UNICODE,
)
_ORDER_NEGATION_RE = re.compile(
    r"(?:\bне\s+(?:просил\w*|надо|нужно|кидай\w*|подкидывай\w*|отправляй\w*|делай\w*|пиши\w*|трогай\w*|пугай\w*|бей\w*|ебаш\w*|толкай\w*)\b|\b(?:остановись|перестань|хватит|стоп|отстань)\b)",
    re.IGNORECASE | re.UNICODE,
)
_ORDER_INTERROGATIVE_RE = re.compile(
    r"\b(?:помнишь|получил\w*|было\s+ли|нахуя|нахера|зачем|почему|что\s+(?:именно\s+)?(?:в\s+ней|внутри|там|написано|было)|правда\s+ли|разве)\b",
    re.IGNORECASE | re.UNICODE,
)
_ORDER_PAST_ONLY_RE = re.compile(
    r"\b(?:отправлял\w*|кидал\w*|кинул\w*|закинул\w*|подкинул\w*|написал\w*|пугал\w*|напугал\w*|толкал\w*|толкнул\w*|ударил\w*|ебанул\w*)\b",
    re.IGNORECASE | re.UNICODE,
)


def default_god_note_text(player_name: str) -> str:
    clean = (player_name or "").strip() or "игрок"
    return f"Не спи, {clean}.\nЯ все равно смотрю за твоей базой."
_ORDER_UNSUPPORTED_RE = re.compile(
    r"(?:\bубей\b|\bзамочи\b|\bвзорв\w*|\bсожг\w*|\bсжеч\w*|\bзабан\w*|\bкикн\w*|\bудали\b)",
    re.IGNORECASE | re.UNICODE,
)
_ORDER_DELAY_RE = re.compile(
    r"через\s+(\d{1,3})\s*(мин\w*|сек\w*|ч(?:ас\w*)?|m\b|s\b|h\b)",
    re.IGNORECASE | re.UNICODE,
)
_ORDER_AFK_EXIT_RE = re.compile(
    r"(?:как|когда)\s+(?:он\s+)?(?:выйдет\s+из\s+афк|зашевел\w*|просн[её]тся|верн[её]тся|отвисн\w*)",
    re.IGNORECASE | re.UNICODE,
)
_ORDER_DIM_RE = re.compile(
    r"(?:в\s+ад\w*|незер\w*|nether|в\s+энд\w*|в\s+край|the_end|на\s+лун\w*|на\s+марс\w*|другую\s+планет\w*|космос\w*)",
    re.IGNORECASE | re.UNICODE,
)
_ORDER_MACHINE_RE = re.compile(
    r"(?:у\s+реактор\w*|к\s+реактор\w*|возле\s+реактор\w*|у\s+станк\w*|у\s+машин\w*)",
    re.IGNORECASE | re.UNICODE,
)
_ORDER_BASE_RE = re.compile(
    r"(?:прид[её]т\s+на\s+баз\w*|верн[её]тся\s+на\s+баз\w*|будет\s+на\s+баз\w*|прид[её]т\s+домой)",
    re.IGNORECASE | re.UNICODE,
)


@dataclass(frozen=True)
class PrankOrderSpec:
    requester: str
    target: str = ""
    effect_id: str | None = None
    trigger_type: str = "immediate"
    trigger_param: str = ""
    delay_sec: int = 0
    cancel: bool = False
    unsupported_effect: str = ""
    note_text: str = ""
    raw_text: str = ""


@dataclass(frozen=True)
class OrderResolution:
    outcome: Literal["execute_now", "queued", "backfire", "refused"]
    reason: str
    requester: str
    target: str
    world_action: WorldActionSpec | None = None
    pending_spec: dict[str, Any] | None = None


_SELF_PRONOUN_RE = re.compile(r"\b(?:себе|себя|мне|меня|мной|по\s+мне)\b", re.UNICODE)
_QUESTION_GUARD_RE = re.compile(r"^\s*(?:почему|зачем|откуда|где|кто|как)\b", re.IGNORECASE | re.UNICODE)


def _match_against_pool(
    low: str,
    tokens: list[str],
    non_stop_cands: list[tuple[str, str]],
    pool: list[str],
    *,
    requester_low: str = "",
    allow_alias_for_self: bool = False,
    alias_resolver: Callable[[str], str] | None = None,
) -> str | None:
    if not pool:
        return None
    # 1. Explicit Latin players (allow inflection suffixes on stem >= 3)
    for p_clean in pool:
        p_low = p_clean.lower()
        stem = p_low[:-1] if len(p_low) >= 5 else p_low
        if re.search(rf"\b{re.escape(stem)}[а-яёa-z0-9_]*", low, re.UNICODE):
            return p_clean

    player_skels: list[tuple[str, str]] = []
    for p_clean in pool:
        sk = phonetic_skeleton(p_clean)
        if sk:
            player_skels.append((sk, p_clean))
        alpha_core = re.sub(r"[0-9_]+", "", p_clean)
        alpha_sk = phonetic_skeleton(alpha_core)
        if alpha_sk and len(alpha_sk) >= 3 and alpha_sk != sk:
            player_skels.append((alpha_sk, p_clean))

    # 2. Exact cross-script translit + Russian inflection lemma matching (e.g. "Деву" -> "дев" -> "dev")
    for _, sk in non_stop_cands:
        for p_sk, p_clean in player_skels:
            if sk == p_sk:
                return p_clean

    # 3. External/Lorebook alias resolver
    if alias_resolver is not None:
        for tok in tokens:
            if tok.replace("ё", "е") in _STOP_WORDS or len(tok) < 3:
                continue
            for cand in _ru_lemma_candidates(tok):
                resolved = str(alias_resolver(cand) or "").strip()
                if not resolved or resolved.lower() == cand:
                    continue
                if not allow_alias_for_self and resolved.lower() == requester_low:
                    continue
                for p_clean in pool:
                    if p_clean.lower() == resolved.lower():
                        return p_clean
                if not allow_alias_for_self:
                    return resolved

    # 4. Bounded phonetic fuzzy fallback for translit typos (e.g. "дейву" ~ "dev", "арсын" ~ "arsen")
    best_score = 0.0
    best_player: str | None = None
    for _, sk in non_stop_cands:
        if len(sk) < 4:
            continue
        for p_sk, p_clean in player_skels:
            if len(p_sk) < 3 or sk[0] != p_sk[0] or abs(len(sk) - len(p_sk)) > 2:
                continue
            min_ratio = 0.80 if (len(sk) >= 5 and len(p_sk) >= 5 and sk[:2] == p_sk[:2]) else 0.84
            ratio = SequenceMatcher(None, sk, p_sk).ratio()
            if ratio >= min_ratio and ratio > best_score:
                best_score = ratio
                best_player = p_clean
    return best_player


def _match_player_in_text(
    text: str,
    *,
    requester: str,
    online_players: list[str],
    alias_resolver: Callable[[str], str] | None = None,
) -> str | None:
    low = (text or "").lower()
    req_clean = (requester or "").strip()
    req_low = req_clean.lower()
    tokens = re.findall(r"[а-яёa-z0-9_]+", low, re.UNICODE)

    non_stop_cands: list[tuple[str, str]] = []
    for tok in tokens:
        tok_norm = tok.replace("ё", "е")
        if tok_norm in _STOP_WORDS or len(tok_norm) < 3:
            continue
        for cand in _ru_lemma_candidates(tok_norm):
            sk = phonetic_skeleton(cand)
            if sk and len(sk) >= 3:
                non_stop_cands.append((cand, sk))

    other_players = [
        p.strip()
        for p in online_players
        if p and p.strip() and p.strip().lower() != req_low
    ]
    hit_other = _match_against_pool(
        low,
        tokens,
        non_stop_cands,
        other_players,
        requester_low=req_low,
        alias_resolver=alias_resolver,
    )
    if hit_other is not None:
        return hit_other

    if len(other_players) == 1 and re.search(r"\b(?:ему|его|него|нему)\b", low, re.UNICODE):
        return other_players[0]

    # Explicit self-targeting (own name or self-pronoun when no other player was addressed)
    if req_clean:
        if _SELF_PRONOUN_RE.search(low):
            return req_clean
        self_hit = _match_against_pool(
            low,
            tokens,
            non_stop_cands,
            [req_clean],
            requester_low=req_low,
            allow_alias_for_self=True,
            alias_resolver=alias_resolver,
        )
        if self_hit is not None:
            return self_hit
    return None


def _detect_requested_effect(low: str) -> str | None:
    if any(k in low for k in ("крипер", "creeper")):
        return "phantom_creeper"
    if any(k in low for k in ("молни", "гроз", "током", "ударить ток", "разряд")):
        return "safe_lightning"
    if any(k in low for k in ("дым", "накур", "перд", "слеп", "тошн")):
        return "fart_smoke"
    if any(k in low for k in ("записк", "книг", "письм")):
        return "god_note"
    if any(k in low for k in ("коз", "медвед", "свидетел")):
        return "peaceful_witness"
    if any(k in low for k in ("телепорт", "тпх", "сдвин", "дерн", "толкн", "пихн")) or re.search(
        r"\b(?:тп|пни)\b", low
    ):
        return "afk_nudge"
    return None


_NOTE_QUOTED_RE = re.compile(
    r'["\'\«\u201c]([^"\'\»\u201d]{1,220})["\'\»\u201d]',
    re.UNICODE,
)
_NOTE_EXPLICIT_PREFIX_RE = re.compile(
    r"(?:(?:с\s+текстом|с\s+надписью|текстом|надпись\w*)\s*[:\-—]?|записк\w*\s*[:\-—])\s*(.+)$",
    re.IGNORECASE | re.UNICODE,
)
_NOTE_WRITE_PREFIX_RE = re.compile(
    r"напиши(?:\s+(?:там|в\s+ней|ему|ей))?\s*[:\-—]\s*(.+)$",
    re.IGNORECASE | re.UNICODE,
)
_NOTE_TRAILING_TRIGGER_RE = re.compile(
    r"\s+(?:через\s+\d|когда\s+|как\s+(?:он\s+)?(?:выйдет|придет|придёт|вернется|вернётся|будет|пойдет|пойдёт)).*$",
    re.IGNORECASE | re.UNICODE,
)


def _extract_note_text(text: str, effect_id: str | None) -> str:
    if effect_id != "god_note":
        return ""
    m_q = _NOTE_QUOTED_RE.search(text)
    if m_q:
        return m_q.group(1).strip()[:220]
    m_p = _NOTE_EXPLICIT_PREFIX_RE.search(text) or _NOTE_WRITE_PREFIX_RE.search(text)
    if m_p:
        cand = _NOTE_TRAILING_TRIGGER_RE.sub("", m_p.group(1)).strip(" \t\r\n\"'«»")
        return cand[:220]
    return ""


def _detect_unsupported_effect(low: str) -> str:
    m = _ORDER_UNSUPPORTED_RE.search(low)
    return m.group(0).strip() if m else ""


def parse_prank_order(
    message: str,
    *,
    requester: str,
    online_players: list[str] | tuple[str, ...] = (),
    alias_resolver: Callable[[str], str] | None = None,
    allow_implicit_self: bool = False,
) -> PrankOrderSpec | None:
    """Zero-latency parser for private prank/delayed-trigger orders against another player or self."""
    text = (message or "").strip()
    if not text:
        return None
    if _ORDER_CANCEL_RE.search(text):
        return PrankOrderSpec(requester=requester, cancel=True, raw_text=text)

    low = text.lower()
    if text.rstrip().endswith("?") or _QUESTION_GUARD_RE.match(low):
        return None
    effect_id = _detect_requested_effect(low)
    note_text = _extract_note_text(text, effect_id)
    cmd_low = _NOTE_QUOTED_RE.sub(" ", low)
    if note_text and note_text.lower() in cmd_low:
        cmd_low = cmd_low.replace(note_text.lower(), " ")
    if _ORDER_NEGATION_RE.search(cmd_low) or _ORDER_INTERROGATIVE_RE.search(cmd_low):
        return None
    has_action_verb = bool(_ORDER_VERB_RE.search(cmd_low) or _ORDER_REQUEST_VERB_RE.search(cmd_low))
    if _ORDER_PAST_ONLY_RE.search(cmd_low) and not (
        has_action_verb and ("еще раз" in cmd_low or "ещё раз" in cmd_low)
    ):
        return None
    unsupported = "" if effect_id is not None else _detect_unsupported_effect(cmd_low)
    has_order_verb = bool(_ORDER_VERB_RE.search(cmd_low))
    if not has_action_verb and not unsupported:
        return None

    target = _match_player_in_text(
        text,
        requester=requester,
        online_players=list(online_players),
        alias_resolver=alias_resolver,
    )
    if not target and allow_implicit_self and has_order_verb and (requester or "").strip():
        target = requester.strip()
    if not target:
        return None

    trigger_type = "immediate"
    trigger_param = ""
    delay_sec = 0

    m_delay = _ORDER_DELAY_RE.search(low)
    if _ORDER_AFK_EXIT_RE.search(low):
        trigger_type = "on_afk_exit"
    elif _ORDER_DIM_RE.search(low):
        trigger_type = "on_dimension"
        if any(k in low for k in ("ад", "незер", "nether")):
            trigger_param = "minecraft:the_nether"
        elif any(k in low for k in ("энд", "край", "the_end")):
            trigger_param = "minecraft:the_end"
        elif "лун" in low:
            trigger_param = "moon"
        elif "марс" in low:
            trigger_param = "mars"
        else:
            trigger_param = "non_overworld"
    elif _ORDER_MACHINE_RE.search(low):
        trigger_type = "on_near_machines"
        trigger_param = "reactor" if "реактор" in low else ""
    elif _ORDER_BASE_RE.search(low):
        trigger_type = "on_at_base"
    elif m_delay:
        val = max(1, int(m_delay.group(1)))
        unit = m_delay.group(2).lower()
        if unit.startswith(("с", "s")):
            raw_sec = val
        elif unit.startswith(("ч", "h")):
            raw_sec = val * 3600
        else:
            raw_sec = val * 60
        delay_sec = max(60, min(3600, raw_sec))
        trigger_type = "after_time"
        trigger_param = "delay"

    return PrankOrderSpec(
        requester=requester,
        target=target,
        effect_id=effect_id,
        trigger_type=trigger_type,
        trigger_param=trigger_param,
        delay_sec=delay_sec,
        cancel=False,
        unsupported_effect=unsupported,
        note_text=note_text,
        raw_text=text,
    )


_LOG = logging.getLogger("observer.storyteller")

_VALID_TRIGGERS = frozenset(
    {"immediate", "after_time", "on_afk_exit", "on_dimension", "on_near_machines", "on_at_base"}
)

_PRANK_HINT_RE = re.compile(
    r"(?:записк|письм|крипер|creeper|молни|гроз|дым|перд|накур|тошн|слеп|коз|медвед|свидетел"
    r"|шалост|пранк|толкн|пихн|пни|телепорт|тпх|пугн|напуг|ебан|долбан|шарах|поджар"
    r"|убей|убить|взорв|сожг|сжеч|забан|кикн|отмени\w*\s+(?:мои\s+)?заказ)",
    re.IGNORECASE | re.UNICODE,
)
_FOLLOWUP_ORDER_RE = re.compile(
    r"\b(?:кинь\w*|закинь\w*|скинь\w*|подбрось\w*|передай\w*|передал\w*|отправь\w*|отправил\w*"
    r"|оставь\w*|напиши\w*|черкани\w*|сделай\w*|давай\w*|повтори\w*|еще\s+раз|ещё\s+раз|плиз)\b",
    re.IGNORECASE | re.UNICODE,
)


def _turn_text(turn: Any) -> str:
    if isinstance(turn, dict):
        return str(turn.get("text") or turn.get("content") or turn.get("message") or "").strip()
    return str(turn or "").strip()


def has_prank_order_hint(message: str, *, recent_turns: list[Any] | tuple[Any, ...] = ()) -> bool:
    """Fast O(1) lexical pre-filter so normal chat incurs zero extra LLM calls."""
    text = (message or "").strip()
    if not text:
        return False
    if _ORDER_CANCEL_RE.search(text) or _PRANK_HINT_RE.search(text) or _ORDER_VERB_RE.search(text):
        return True
    if recent_turns and _FOLLOWUP_ORDER_RE.search(text) and len(text.split()) <= 7:
        for turn in recent_turns[-4:]:
            if _PRANK_HINT_RE.search(_turn_text(turn)) or _ORDER_VERB_RE.search(_turn_text(turn)):
                return True
    return False


def _parse_json_object(raw: str) -> dict[str, Any] | None:
    cleaned = (raw or "").strip()
    if not cleaned:
        return None
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE | re.DOTALL).strip()
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        m = re.search(r"\{[\s\S]*\}", cleaned)
        if not m:
            return None
        try:
            parsed = json.loads(m.group(0))
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None


def _resolve_extracted_target(
    raw_target: str,
    full_message: str,
    *,
    requester: str,
    online_players: list[str] | tuple[str, ...],
    alias_resolver: Callable[[str], str] | None = None,
    allow_implicit_self: bool = False,
) -> str | None:
    cand = (raw_target or "").strip()
    players = [p.strip() for p in online_players if p and p.strip()]
    if cand:
        # Ignore AI/God addressees like "Артур" when picking a player target
        if cand.lower() in {"артур", "артуру", "бог", "бога", "бог а", "bog a", "arthur"}:
            cand = ""
    if cand:
        for p in players:
            if p.lower() == cand.lower():
                return p
        hit = _match_player_in_text(
            cand,
            requester=requester,
            online_players=players,
            alias_resolver=alias_resolver,
        )
        if hit:
            return hit
        if alias_resolver is not None:
            resolved = (alias_resolver(cand) or "").strip()
            for p in players:
                if p.lower() == resolved.lower():
                    return p
    hit_msg = _match_player_in_text(
        full_message,
        requester=requester,
        online_players=players,
        alias_resolver=alias_resolver,
    )
    if hit_msg:
        return hit_msg
    if allow_implicit_self and requester and requester.strip():
        return requester.strip()
    return None


def _build_prank_spec_from_dict(
    item: dict[str, Any],
    *,
    text: str,
    requester: str,
    online_players: list[str] | tuple[str, ...],
    recent_turns: list[Any] | tuple[Any, ...],
    alias_resolver: Callable[[str], str] | None,
    allow_implicit_self: bool,
) -> PrankOrderSpec | None:
    if not isinstance(item, dict):
        return None
    raw_eff = str(item.get("effect_id") or "").strip()
    effect_id: str | None = raw_eff if raw_eff in WORLD_CATALOG else None
    unsupported = "" if effect_id is not None else str(item.get("unsupported_effect") or "").strip()[:80]
    raw_target = str(item.get("target") or "").strip()
    if raw_target.lower() in {"self", "себя", "себе", "мне"}:
        target = requester.strip() or requester
    elif not raw_target:
        target = requester.strip() if (allow_implicit_self and requester) else ""
    else:
        target = _resolve_extracted_target(
            raw_target,
            text,
            requester=requester,
            online_players=online_players,
            alias_resolver=alias_resolver,
            allow_implicit_self=allow_implicit_self,
        ) or ""
        if target and target.lower() != (requester or "").strip().lower():
            hist_text = " ".join(_turn_text(t) for t in list(recent_turns)[-3:]) if recent_turns else ""
            grounded_msg = _match_player_in_text(
                text,
                requester=requester,
                online_players=[target, requester],
                alias_resolver=alias_resolver,
            )
            grounded_hist = (
                _match_player_in_text(
                    hist_text,
                    requester=requester,
                    online_players=[target, requester],
                    alias_resolver=alias_resolver,
                )
                if (hist_text and _FOLLOWUP_ORDER_RE.search(text))
                else None
            )
            if (grounded_msg or "").lower() != target.lower() and (grounded_hist or "").lower() != target.lower():
                target = requester.strip() if (allow_implicit_self and requester) else ""
    if not target:
        return None

    trig = str(item.get("trigger_type") or "immediate").strip()
    if trig not in _VALID_TRIGGERS:
        trig = "immediate"
    trig_param = str(item.get("trigger_param") or "").strip()[:64]
    try:
        delay_sec = int(item.get("delay_sec") or 0)
    except (TypeError, ValueError):
        delay_sec = 0
    if trig == "after_time":
        delay_sec = max(60, min(3600, delay_sec or 60))
    else:
        delay_sec = 0
    note_text = str(item.get("note_text") or "").strip()[:220]
    if note_text.lower().strip(".!?,\"'«» ") in {"артур", "артуру", "бог а", "богу а", "arthur"}:
        note_text = ""

    return PrankOrderSpec(
        requester=requester,
        target=target,
        effect_id=effect_id,
        trigger_type=trig,
        trigger_param=trig_param,
        delay_sec=delay_sec,
        cancel=False,
        unsupported_effect=unsupported,
        note_text=note_text,
        raw_text=text,
    )


def extract_prank_orders_with_llm(
    message: str,
    *,
    router: Any | None,
    requester: str,
    online_players: list[str] | tuple[str, ...] = (),
    recent_turns: list[Any] | tuple[Any, ...] = (),
    alias_resolver: Callable[[str], str] | None = None,
    allow_implicit_self: bool = False,
    max_actions: int = 3,
) -> list[PrankOrderSpec]:
    """Neuro-symbolic compound prank/world-action extractor (supports 1..3 actions per turn)."""
    text = (message or "").strip()
    if not text:
        return []
    if _ORDER_CANCEL_RE.search(text):
        return [PrankOrderSpec(requester=requester, cancel=True, raw_text=text)]
    if not has_prank_order_hint(text, recent_turns=recent_turns):
        return []

    if router is None or not getattr(router, "ready", True):
        fb = parse_prank_order(
            text,
            requester=requester,
            online_players=online_players,
            alias_resolver=alias_resolver,
            allow_implicit_self=allow_implicit_self,
        )
        return [fb] if fb is not None else []

    turns_lines: list[str] = []
    for t in list(recent_turns)[-4:]:
        if isinstance(t, dict):
            pl = str(t.get("player") or t.get("role") or "?").strip()
            tx = _turn_text(t)
        else:
            pl = "?"
            tx = _turn_text(t)
        if tx:
            turns_lines.append(f"- {pl}: {tx[:180]}")
    history_block = "\n".join(turns_lines) if turns_lines else "(пусто)"
    players_csv = ", ".join(p.strip() for p in online_players if p and p.strip()) or requester
    effects_csv = "; ".join(
        f"{k} ({meta.get('desc_ru', '')})" for k, meta in sorted(WORLD_CATALOG.items())
    )

    sys_msg = (
        "Ты строгий NLU-парсер игровых команд для аддона Minecraft. Возвращай ТОЛЬКО JSON-объект без пояснений.\n"
        "Различай РЕАЛЬНУЮ просьбу/приказ игрока сделать действие от вопросов, воспоминаний и запретов.\n"
        "- Вопросы/наезды/воспоминания ('помнишь ты кидал?', 'что внутри записки?', 'почему отказал?') -> is_order=false.\n"
        "- Запреты ('хватит кидать', 'не надо больше', 'остановись') -> is_order=false (или cancel=true если отмена заказов).\n"
        "- Просьбы в ЛЮБОЙ форме ('хочу чтобы ты передал...', 'оставь записку...', 'не не не... оставь Арсену', "
        "короткий дожим 'кинь'/'сделай' после прошлого хода про шалость/записку) -> is_order=true.\n"
        "- Если игрок просит СРАЗУ 2-3 разных действия в одной фразе ('толкни дева и еще дай ему записку'), "
        f"верни ВСЕ действия массивом actions (до {max(1, max_actions)} штук) в порядке просьбы.\n"
        "- Если игрок диктует текст записки словами ('в кавычках пишу содержимое ...', 'с текстом ...', 'напиши ему ...'), "
        "извлеки ТОЧНЫЙ текст записки в note_text дословно (не цензурь, это внутриигровая записка).\n"
        "- Не путай обращение к боту ('Артур'/'Бог А') или нейтральное ('братец'/'друг') с игроком. Если другой игрок НЕ назван в сообщении или недавнем контексте — ставь target='self', НИКОГДА не подставляй чужой ник наугад.\n"
        "- Если игрок НЕ диктовал текст записки явно, оставь note_text='' (не клади в note_text обращение 'артур'/'артуру').\n"
        f"Допустимые effect_id: {effects_csv}. Если просят невозможное (убить, взорвать, сжечь, забанить, выдать алмазы/креатив) "
        "-> effect_id=null и заполни unsupported_effect.\n"
        'Схема JSON: {"is_order": bool, "cancel": bool, "actions": [{"target": str, "effect_id": str|null, '
        '"unsupported_effect": str, "note_text": str, '
        '"trigger_type": "immediate|after_time|on_afk_exit|on_dimension|on_near_machines|on_at_base", '
        '"trigger_param": str, "delay_sec": int}]}.'
    )
    user_msg = (
        f"Заказчик: {requester}\n"
        f"Онлайн-игроки: {players_csv}\n"
        f"Недавний контекст:\n{history_block}\n"
        f"Сообщение игрока: {text}"
    )
    msgs = [{"role": "system", "content": sys_msg}, {"role": "user", "content": user_msg}]

    def _non_safety_route(r: Any) -> bool:
        return "nemotron" not in str(getattr(r, "model_id", "")).lower()

    try:
        routes = getattr(router, "routes", ()) or ()
        flt = _non_safety_route if any(_non_safety_route(r) for r in routes) else None
        res = router.complete(
            msgs,
            temperature=0.0,
            max_tokens=320,
            reasoning_effort="low",
            response_format={"type": "json_object"},
            route_filter=flt,
        )
        data = _parse_json_object(getattr(res, "content", "") or "")
    except Exception as exc:
        _LOG.debug("extract_prank_orders_with_llm failed (%s) -> regex fallback", exc)
        data = None

    if data is None:
        fb = parse_prank_order(
            text,
            requester=requester,
            online_players=online_players,
            alias_resolver=alias_resolver,
            allow_implicit_self=allow_implicit_self,
        )
        return [fb] if fb is not None else []

    if bool(data.get("cancel")):
        return [PrankOrderSpec(requester=requester, cancel=True, raw_text=text)]
    if not bool(data.get("is_order")):
        return []

    raw_actions = data.get("actions")
    candidates: list[dict[str, Any]] = (
        [a for a in raw_actions if isinstance(a, dict)]
        if isinstance(raw_actions, list) and raw_actions
        else [data]
    )
    out: list[PrankOrderSpec] = []
    seen: set[tuple[str, str, str]] = set()
    for item in candidates[: max(1, max_actions)]:
        spec = _build_prank_spec_from_dict(
            item,
            text=text,
            requester=requester,
            online_players=online_players,
            recent_turns=recent_turns,
            alias_resolver=alias_resolver,
            allow_implicit_self=allow_implicit_self,
        )
        if spec is None:
            continue
        key = (spec.target.lower(), spec.effect_id or "", spec.trigger_type)
        if key in seen:
            continue
        seen.add(key)
        out.append(spec)
    return out


def extract_prank_order_with_llm(
    message: str,
    *,
    router: Any | None,
    requester: str,
    online_players: list[str] | tuple[str, ...] = (),
    recent_turns: list[Any] | tuple[Any, ...] = (),
    alias_resolver: Callable[[str], str] | None = None,
    allow_implicit_self: bool = False,
) -> PrankOrderSpec | None:
    """Single-action convenience wrapper over extract_prank_orders_with_llm."""
    orders = extract_prank_orders_with_llm(
        message,
        router=router,
        requester=requester,
        online_players=online_players,
        recent_turns=recent_turns,
        alias_resolver=alias_resolver,
        allow_implicit_self=allow_implicit_self,
        max_actions=1,
    )
    return orders[0] if orders else None


def resolve_prank_order(
    order: PrankOrderSpec,
    *,
    requester_relation: dict[str, Any] | None = None,
    target_relation: dict[str, Any] | None = None,
    target_state: dict[str, Any] | None = None,
    target_online: bool = False,
    requester_can_order: bool = True,
    target_world_cd_remaining_sec: float = 0.0,
    recent_requester_effects: list[str] | tuple[str, ...] = (),
    recent_target_effects: list[str] | tuple[str, ...] = (),
    rng_roll: float = 0.5,
    now: float | None = None,
) -> OrderResolution:
    """Deterministic pre-LLM arbitration: agree, queue delayed/cooldown, refuse, or backfire onto requester."""
    t_now = float(now if now is not None else 0.0)
    req_rel = requester_relation if isinstance(requester_relation, dict) else {}
    tgt_rel = target_relation if isinstance(target_relation, dict) else {}
    t_state = target_state if isinstance(target_state, dict) else {}

    if order.unsupported_effect:
        return OrderResolution("refused", "unsupported_effect", order.requester, order.target)

    if not requester_can_order:
        return OrderResolution("refused", "requester_order_cooldown", order.requester, order.target)

    is_self = order.target.strip().lower() == order.requester.strip().lower()
    req_annoy = float(req_rel.get("annoyance", 0.2))
    req_trust = float(req_rel.get("trust", 0.5))
    tgt_trust = float(tgt_rel.get("trust", 0.5))
    tgt_annoy = float(tgt_rel.get("annoyance", 0.2))

    # Backfire: annoying snitch or targeting God's favorite player (skip for explicit self-orders)
    if not is_self and (req_annoy >= 0.55 or (tgt_trust >= 0.65 and req_trust < 0.40 and tgt_annoy < 0.30)):
        bf_intv = BogIntervention(
            intervention_id=f"bf-{uuid.uuid4().hex[:8]}",
            kind="prank",
            channel="WORLD",
            target_player=order.requester,
            reason="prank_order_backfire",
            relation_tone="hostile",
            intensity=0.75,
        )
        bf_act = pick_world_effect(
            bf_intv,
            scene_snap=None,
            recent_effects=recent_requester_effects,
            explicit_effect_id=order.effect_id if order.effect_id in WORLD_CATALOG else None,
        )
        if bf_act is not None:
            bf_act = WorldActionSpec(
                effect_id=bf_act.effect_id,
                kind="prank",
                target_player=order.requester,
                reason="backfire",
                note="Хотел подставить сокомандника — прилетело обратно.",
                duration_sec=bf_act.duration_sec,
                requester=order.requester,
            )
        return OrderResolution("backfire", "requester_in_disfavor", order.requester, order.requester, world_action=bf_act)

    mode = str(t_state.get("proactive_mode") or "on").strip().lower()
    in_call = bool(t_state.get("in_call"))
    if mode == "off" or in_call:
        return OrderResolution("refused", "target_unavailable", order.requester, order.target)

    if order.trigger_type == "immediate" and not target_online:
        return OrderResolution("refused", "target_offline", order.requester, order.target)

    is_dead = bool(t_state.get("dead")) or (
        t_state.get("hp") is not None and float(t_state.get("hp")) <= 0.0
    )
    if order.trigger_type == "immediate" and is_dead:
        return OrderResolution("refused", "target_dead", order.requester, order.target)

    reveal = rng_roll < 0.20

    if order.trigger_type != "immediate":
        fire_at = t_now + float(order.delay_sec) if order.trigger_type == "after_time" else t_now
        return OrderResolution(
            outcome="queued",
            reason=f"scheduled_{order.trigger_type}",
            requester=order.requester,
            target=order.target,
            pending_spec={
                "requester": order.requester,
                "target": order.target,
                "effect_id": order.effect_id,
                "kind": "prank",
                "trigger_type": order.trigger_type,
                "trigger_param": order.trigger_param,
                "fire_after_ts": fire_at,
                "expires_ts": t_now + 7200.0,
                "reveal_requester": reveal,
                "note": order.note_text or None,
            },
        )

    if target_world_cd_remaining_sec > 0.0:
        return OrderResolution(
            outcome="queued",
            reason="target_world_cooldown",
            requester=order.requester,
            target=order.target,
            pending_spec={
                "requester": order.requester,
                "target": order.target,
                "effect_id": order.effect_id,
                "kind": "prank",
                "trigger_type": "cooldown_wait",
                "trigger_param": "cooldown",
                "fire_after_ts": t_now + float(target_world_cd_remaining_sec),
                "expires_ts": t_now + 7200.0,
                "reveal_requester": reveal,
                "note": order.note_text or None,
            },
        )

    ok_intv = BogIntervention(
        intervention_id=f"ord-{uuid.uuid4().hex[:8]}",
        kind="prank",
        channel="WORLD",
        target_player=order.target,
        reason="prank_order",
        relation_tone="neutral",
        intensity=0.65,
    )
    picked = pick_world_effect(
        ok_intv,
        scene_snap=t_state,
        recent_effects=recent_target_effects,
        explicit_effect_id=order.effect_id,
    )
    if picked is not None:
        if order.note_text:
            note = order.note_text
        elif picked.effect_id == "god_note":
            note = f"Привет от {order.requester}." if (reveal and not is_self) else default_god_note_text(order.target)
        else:
            note = None
        picked = WorldActionSpec(
            effect_id=picked.effect_id,
            kind="prank",
            target_player=order.target,
            reason="prank_order",
            note=note,
            duration_sec=picked.duration_sec,
            requester=order.requester if (reveal and not is_self) else None,
        )
    return OrderResolution(
        "execute_now",
        "self_order" if is_self else "ok",
        order.requester,
        order.target,
        world_action=picked,
    )


def evaluate_pending_trigger(
    row: dict[str, Any],
    player_states: dict[str, dict[str, Any]],
    *,
    now: float | None = None,
) -> bool:
    """Evaluate time/AFK/dimension/machine/base triggers against live online_player_states."""
    t_now = float(now if now is not None else 0.0)
    target = str(row.get("target") or "").strip().lower()
    if not target:
        return False
    state = player_states.get(target)
    if not isinstance(state, dict) or not state.get("online", True):
        return False
    if str(state.get("proactive_mode") or "on").strip().lower() == "off" or bool(state.get("in_call")):
        return False

    trig = str(row.get("trigger_type") or "after_time").strip().lower()
    param = str(row.get("trigger_param") or "").strip().lower()
    fire_after = float(row.get("fire_after_ts") or 0.0)

    if trig in {"after_time", "cooldown_wait"}:
        return t_now >= fire_after
    if trig == "on_afk_exit":
        return bool(state.get("recently_exited_afk"))
    if trig == "on_dimension":
        dim = str(state.get("dimension") or "").strip().lower()
        if not dim:
            return False
        if param == "non_overworld":
            return dim != "minecraft:overworld"
        return param in dim
    if trig == "on_near_machines":
        machines = [str(m).lower() for m in (state.get("nearby_machines") or [])]
        if not machines:
            return False
        if param:
            if param == "reactor":
                return any(("reactor" in m or "реактор" in m or "мультиблок" in m) for m in machines)
            return any(param in m for m in machines)
        return len(machines) >= 1
    if trig == "on_at_base":
        machines = state.get("nearby_machines") or []
        return len(machines) >= 2
    return False


def resolve_prank_orders(
    orders: list[PrankOrderSpec] | tuple[PrankOrderSpec, ...],
    *,
    requester_relation: dict[str, Any] | None = None,
    target_relations: dict[str, dict[str, Any] | None] | None = None,
    target_states: dict[str, dict[str, Any] | None] | None = None,
    online_players: list[str] | tuple[str, ...] = (),
    resolve_fn: Callable[[str], str] | None = None,
    requester_can_order: bool = True,
    target_world_cd_by_player: dict[str, float] | None = None,
    recent_requester_effects: list[str] | tuple[str, ...] = (),
    recent_effects_by_player: dict[str, list[str] | tuple[str, ...]] | None = None,
    rng_roll: float = 0.5,
    now: float | None = None,
) -> list[OrderResolution]:
    """Arbitrate 1..N prank orders from a single compound command without self-blocking on cooldown."""
    online_set = {p.strip().lower() for p in online_players if p and p.strip()}
    rel_map = target_relations or {}
    state_map = target_states or {}
    cd_map = target_world_cd_by_player or {}
    rec_map = {k: list(v) for k, v in (recent_effects_by_player or {}).items()}
    resolutions: list[OrderResolution] = []
    for order in orders:
        canon = (resolve_fn(order.target).strip() if resolve_fn else "") or order.target
        t_low = order.target.strip().lower()
        c_low = canon.strip().lower()
        t_rel = rel_map.get(c_low) if c_low in rel_map else rel_map.get(t_low)
        t_state = state_map.get(t_low) or state_map.get(c_low) or {}
        t_online = (t_low in online_set or c_low in online_set) if online_players else bool(t_state.get("online", True))
        cd_rem = float(cd_map.get(c_low, cd_map.get(t_low, 0.0)) or 0.0)
        rec = rec_map.get(c_low, rec_map.get(t_low, []))
        res = resolve_prank_order(
            order,
            requester_relation=requester_relation,
            target_relation=t_rel,
            target_state=t_state,
            target_online=t_online,
            requester_can_order=requester_can_order,
            target_world_cd_remaining_sec=cd_rem,
            recent_requester_effects=recent_requester_effects,
            recent_target_effects=rec,
            rng_roll=rng_roll,
            now=now,
        )
        resolutions.append(res)
        if res.outcome == "backfire":
            break
        if res.outcome == "execute_now" and res.world_action is not None:
            rec_map.setdefault(c_low, []).append(res.world_action.effect_id)
    return resolutions


def format_prank_orders_prompt_hint(
    resolutions: list[OrderResolution] | tuple[OrderResolution, ...],
    *,
    now: float | None = None,
) -> str:
    """Format single or compound prank resolutions into one clear grounding hint."""
    clean = [r for r in resolutions if r is not None]
    if not clean:
        return ""
    if len(clean) == 1:
        return format_prank_order_prompt_hint(clean[0], now=now)
    lines = [format_prank_order_prompt_hint(r, now=now) for r in clean]
    return "[СОСТАВНОЙ ЗАКАЗ ШАЛОСТЕЙ — ВМЕСТЕ ЗА ОДИН ХОД]:\n" + "\n".join(lines)


def format_prank_order_prompt_hint(res: OrderResolution, *, now: float | None = None) -> str:
    if res.outcome == "backfire":
        eff = res.world_action.effect_id if res.world_action else "prank"
        desc = WORLD_CATALOG.get(eff, {}).get("desc_ru", eff)
        return (
            f"[ЗАКАЗ ШАЛОСТИ -> ОБРАТКА (BACKFIRE): заказчик={res.requester}, эффект={eff} ({desc})] "
            f"Игрок просил нашкодить другому, но ты кинул шалость ему самому — разнеси его по-свойски в 1-3 строках."
        )
    if res.outcome == "refused":
        if res.reason == "unsupported_effect":
            return (
                f"[ЗАКАЗ ШАЛОСТИ -> ОТКАЗ (unsupported_effect): цель={res.target}] "
                f"Ты НЕ можешь убивать, взрывать, сжигать, банить или делать несуществующие эффекты. "
                f"Откажи {res.requester} в образе, НЕ выдумывая будто уже сделал; можешь кратко назвать реальные шалости "
                f"(крипер, безопасная молния, дым, записка, коза, толчок АФК)."
            )
        if res.reason == "target_dead":
            return (
                f"[ЗАКАЗ ШАЛОСТИ -> ОТКАЗ (target_dead): цель={res.target} сейчас мёртв/лежит на экране смерти] "
                f"Честно откажи {res.requester} в образе («он уже сдох, пусть сначала возродится»), "
                f"НЕ выдумывай будто эффект сработал."
            )
        return (
            f"[ЗАКАЗ ШАЛОСТИ -> ОТКАЗ ({res.reason}): цель={res.target}] "
            f"Откажи заказчику {res.requester} в образе (цель недоступна/выключила режим/кд), без выдумывания действий."
        )
    if res.outcome == "queued" and res.pending_spec:
        trig = res.pending_spec.get("trigger_type", "after_time")
        eff_id = str(res.pending_spec.get("effect_id") or "")
        desc = WORLD_CATALOG.get(eff_id, {}).get("desc_ru", "шалость") if eff_id else "шалость"
        if trig == "cooldown_wait":
            t_now = float(now if now is not None else 0.0)
            fire_after = float(res.pending_spec.get("fire_after_ts") or 0.0)
            rem_s = max(1, int(round(fire_after - t_now))) if (t_now > 0.0 and fire_after > t_now) else 60
            wait_str = f"~{max(1, (rem_s + 59) // 60)} мин" if rem_s >= 60 else f"~{rem_s} сек"
            return (
                f"[ЗАКАЗ ШАЛОСТИ -> ОТЛОЖЕНО В ОЧЕРЕДЬ (КД на {res.target}, сработает через {wait_str}): {desc}] "
                f"НЕ ври и НЕ говори 'ща сделаю/уже прилетело' — честно скажи {res.requester} в 1-2 строках, "
                f"что цель на кд и сработает примерно через {wait_str}."
            )
        return (
            f"[ЗАКАЗ ШАЛОСТИ -> ПОСТАВЛЕН В ОЧЕРЕДЬ ({trig}): цель={res.target}, {desc}] "
            f"Подтверди заказчику {res.requester} в 1-2 строках, что сделаешь позже по условию (НЕ говори что уже сработало)."
        )
    eff = res.world_action.effect_id if res.world_action else "prank"
    desc = WORLD_CATALOG.get(eff, {}).get("desc_ru", eff)
    note_extra = f" с текстом «{res.world_action.note}»" if (res.world_action and res.world_action.note) else ""
    if res.reason == "self_order":
        return (
            f"[ЗАКАЗ ШАЛОСТИ НА СЕБЯ -> ВЫПОЛНЕНО СЕЙЧАС: цель={res.target} (сам себе), "
            f"реальный_эффект={eff} ({desc}{note_extra})] "
            f"Игрок сам попросил шалость на себя — подтверди в 1-2 строках ТОЛЬКО реальный эффект ({desc}{note_extra}) "
            f"и стебани его как мазохиста (скучно стало или крыша поехала), БЕЗ выдумки других действий."
        )
    return (
        f"[ЗАКАЗ ШАЛОСТИ -> ВЫПОЛНЕНО СЕЙЧАС: цель={res.target}, реальный_эффект={eff} ({desc}{note_extra})] "
        f"Подтверди заказчику {res.requester} в 1-2 строках ТОЛЬКО этот реальный эффект ({desc}{note_extra}), "
        f"НЕ выдумывай и НЕ приписывай другие действия (молнию, смерть, взрыв и т.п.)."
    )
