"""Deterministic voice-report parsing for the iPhone 13 dictaphone (POST /voice/report).

Extracts:
- target_name: online/roster player name or "Бог А" (handles Russian case inflections & nicknames)
- reasons_mask: bitmask mirroring Java ReportReason enum (1, 2, 4, 8, 16, 32, 64, 128)
- custom_reason: sanitized transcript snippet (<= 120 chars)
- needs_picker: True when target is missing or ambiguous (client opens prefilled ReportScreen)
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

logger = logging.getLogger("observer.voice_report")

BOG_A_NAME = "Бог А"
MAX_CUSTOM_REASON_LEN = 120

# Mirrors src/main/java/com/arturgpt/skufaddon/reports/ReportReason.java
REPORT_REASONS: dict[int, str] = {
    1: "Потел за ММР",
    2: "Пересматривал демку втихаря",
    4: "Испортил вайб в сауне",
    8: "Списал фид на радиацию",
    16: "Сказал «ваще похуй» и сжёг кабель",
    32: "Нет реги",
    64: "Мозг гниёт",
    128: "Спать лёг вместо катки",
}

_BOG_A_ALIASES: tuple[str, ...] = (
    "бог а",
    "бога",
    "богу",
    "богом",
    "боге",
    "бога а",
    "артур",
    "артура",
    "артуру",
    "артуром",
    "артуре",
    "артурчик",
    "артурчика",
    "артурчику",
    "бог",
)

# Common colloquial Russian short names -> canonical fragments (checked only against actual candidates)
_COMMON_DIMINUTIVES: dict[str, tuple[str, ...]] = {
    "арсен": ("арсен", "арсенч", "сеня", "сеню", "сене"),
    "иван": ("иван", "ван", "ваня", "ваню", "ване", "вань"),
    "егор": ("егор", "егорч", "жора"),
    "кост": ("кост", "костя", "костян"),
    "дмит": ("дмит", "дим", "димас", "дима", "диму", "диме"),
    "алекс": ("алекс", "леш", "лёш", "саш", "саня", "саню"),
    "максим": ("максим", "макс"),
    "артем": ("артем", "артём", "тём", "тем"),
    "кирилл": ("кирилл", "кирюх"),
    "данил": ("данил", "дань", "дан"),
}

_REASON_PATTERNS: tuple[tuple[int, re.Pattern[str]], ...] = (
    (1, re.compile(r"\b(?:пот(?:ел|еет|ный|а|ит)|ммр|mmr|ранг|потеет|дрочит\s+рейтинг)\b", re.IGNORECASE)),
    (2, re.compile(r"\b(?:демк[а-я]*|репле[йяе][а-я]*|повтор[а-я]*|втихаря|пересматрив[а-я]*)\b", re.IGNORECASE)),
    (4, re.compile(r"\b(?:вайб[а-я]*|саун[а-я]*|атмосфер[а-я]*|задушил|душнил[а-я]*)\b", re.IGNORECASE)),
    (8, re.compile(r"\b(?:радиац[а-я]*|фид(?:ит|ил|ер|а)?|сдох|умер|списал|откис)\b", re.IGNORECASE)),
    (
        16,
        re.compile(
            r"\b(?:похуй|пофиг|кабел[ьяеи][а-я]*|провод[а-я]*|сж[её]г|спалил|перепутал|взорвал|расплав[а-я]*)\b",
            re.IGNORECASE,
        ),
    ),
    (32, re.compile(r"\b(?:нет\s+реги|не\s+летит|реги\s+нет|пинг[а-я]*)\b", re.IGNORECASE)),
    (64, re.compile(r"\b(?:мозг[а-я]*\s+гни[её]т|гни[её]т\s+мозг|брейнрот|тупит|затупил[а-я]*)\b", re.IGNORECASE)),
    (128, re.compile(r"\b(?:спать\s+л[её]г|л[её]г\s+спать|уснул[а-я]*|заснул[а-я]*|проспал[а-я]*)\b", re.IGNORECASE)),
)

_RU_ENDINGS = (
    "ями",
    "ами",
    "ого",
    "его",
    "ому",
    "ему",
    "ыми",
    "ими",
    "ов",
    "ев",
    "ам",
    "ям",
    "ах",
    "ях",
    "ом",
    "ем",
    "ой",
    "ей",
    "ую",
    "юю",
    "ия",
    "ий",
    "ие",
    "ый",
    "а",
    "я",
    "у",
    "ю",
    "е",
    "о",
    "и",
    "ы",
    "ь",
    "й",
)


def _norm(text: str) -> str:
    return (text or "").lower().replace("ё", "е").strip()


def _stem_ru(word: str) -> str:
    w = _norm(word)
    if len(w) <= 3:
        return w
    for end in _RU_ENDINGS:
        if w.endswith(end) and len(w) - len(end) >= 3:
            return w[: -len(end)]
    return w


def sanitize_custom_reason(raw: str | None) -> str:
    clean = re.sub(r"[\x00-\x1f\x7f\s]+", " ", raw or "").strip()
    if len(clean) > MAX_CUSTOM_REASON_LEN:
        return clean[:MAX_CUSTOM_REASON_LEN].strip()
    return clean


def infer_reason_mask(transcript: str) -> int:
    text = _norm(transcript)
    if not text:
        return 0
    mask = 0
    for bit, pattern in _REASON_PATTERNS:
        if pattern.search(text):
            mask |= bit
    return mask


_LAT_TO_RU_DIGRAPHS: tuple[tuple[str, str], ...] = (
    ("shch", "щ"),
    ("sch", "щ"),
    ("zh", "ж"),
    ("ch", "ч"),
    ("sh", "ш"),
    ("ya", "я"),
    ("yu", "ю"),
    ("yo", "е"),
    ("ye", "е"),
    ("kh", "х"),
    ("ts", "ц"),
)
_LAT_TO_RU_CHARS: dict[str, str] = {
    "a": "а", "b": "б", "c": "к", "d": "д", "e": "е", "f": "ф", "g": "г",
    "h": "х", "i": "и", "j": "ж", "k": "к", "l": "л", "m": "м", "n": "н",
    "o": "о", "p": "п", "q": "к", "r": "р", "s": "с", "t": "т", "u": "у",
    "v": "в", "w": "в", "x": "кс", "y": "й", "z": "з",
}


def _translit_lat_to_ru(text: str) -> str:
    s = _norm(text)
    if not re.search(r"[a-z]", s):
        return s
    for src, dst in _LAT_TO_RU_DIGRAPHS:
        s = s.replace(src, dst)
    return "".join(_LAT_TO_RU_CHARS.get(ch, ch) for ch in s)


def _candidate_aliases(candidate: str, nickname_map: dict[str, str] | None) -> set[str]:
    low = _norm(candidate)
    aliases: set[str] = {low}
    stem = _stem_ru(low)
    if len(stem) >= 3:
        aliases.add(stem)
    ru = _translit_lat_to_ru(low)
    if ru != low and len(ru) >= 3:
        aliases.add(ru)
        ru_stem = _stem_ru(ru)
        if len(ru_stem) >= 3:
            aliases.add(ru_stem)

    if nickname_map:
        for mc_nick, canon in nickname_map.items():
            mc_low = _norm(mc_nick)
            canon_low = _norm(canon)
            if mc_low == low:
                aliases.add(canon_low)
                if len(_stem_ru(canon_low)) >= 3:
                    aliases.add(_stem_ru(canon_low))
            elif canon_low == low:
                aliases.add(mc_low)
                if len(_stem_ru(mc_low)) >= 3:
                    aliases.add(_stem_ru(mc_low))

    expanded = set(aliases)
    for key, dims in _COMMON_DIMINUTIVES.items():
        if any(a.startswith(key) for a in aliases):
            expanded.update(dims)
    return expanded


def match_report_target(
    transcript: str,
    candidates: list[str],
    nickname_map: dict[str, str] | None = None,
) -> tuple[str | None, float]:
    """Return (canonical_candidate_or_BogA, confidence in [0..1])."""
    text = _norm(transcript)
    if not text:
        return None, 0.0

    tokens = re.findall(r"[a-zа-я0-9_-]+", text)
    if not tokens:
        return None, 0.0
    stems = [_stem_ru(t) for t in tokens]

    scores: dict[str, float] = {}

    # 1. Match online / roster player candidates (prioritize exact/nickname matches over Bog A if both appear? score tie-break!)
    clean_candidates = [c.strip() for c in candidates if c and c.strip() and _norm(c) != _norm(BOG_A_NAME)]
    for cand in clean_candidates:
        aliases = _candidate_aliases(cand, nickname_map)
        cand_low = _norm(cand)
        best = 0.0
        for idx, tok in enumerate(tokens):
            if tok == cand_low:
                best = max(best, 0.98)
            elif tok in aliases and len(tok) >= 3:
                best = max(best, 0.92)
            else:
                st = stems[idx]
                for al in aliases:
                    if len(al) < 3:
                        continue
                    if st == al:
                        best = max(best, 0.88)
                    elif len(al) >= 4 and len(tok) >= 4 and tok.startswith(al):
                        best = max(best, 0.84)
                    elif len(st) >= 4 and len(al) >= 4 and al.startswith(st):
                        best = max(best, 0.78)
        if best > 0.0:
            scores[cand] = max(scores.get(cand, 0.0), best)

    # 2. Match "Бог А" / Arthur aliases
    boga_best = 0.0
    if "бог а" in text:
        boga_best = 0.98
    else:
        for tok in tokens:
            if tok in _BOG_A_ALIASES:
                boga_best = max(boga_best, 0.95 if tok.startswith("артур") else 0.90)
    if boga_best > 0.0:
        scores[BOG_A_NAME] = boga_best

    if not scores:
        return None, 0.0

    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    top_name, top_score = ranked[0]
    # Ambiguous tie (two different people mentioned equally strongly) -> force picker
    if len(ranked) >= 2 and abs(top_score - ranked[1][1]) < 0.05 and top_score < 0.95:
        return None, round(top_score * 0.5, 2)
    return top_name, round(top_score, 2)


def _try_llm_parse(
    transcript: str,
    candidates: list[str],
    llm_router: Any,
) -> dict[str, Any] | None:
    if llm_router is None:
        return None
    opts = [*candidates, BOG_A_NAME]
    prompt = (
        "Разбери голосовой рапорт в Minecraft и верни ТОЛЬКО JSON без пояснений: "
        '{"target": "<имя из списка или null>", "reasons": [<номера битов>]}.\n'
        f"Список целей: {', '.join(opts)}\n"
        f"Биты причин: {json.dumps(REPORT_REASONS, ensure_ascii=False)}\n"
        f"Фраза: {transcript}"
    )
    try:
        raw = llm_router.chat(
            [{"role": "user", "content": prompt}],
            max_tokens=120,
            temperature=0.0,
            timeout=5.0,
        )
        m = re.search(r"\{.*?\}", str(raw), re.DOTALL)
        if not m:
            return None
        data = json.loads(m.group(0))
        return data if isinstance(data, dict) else None
    except Exception:
        logger.debug("Optional LLM voice_report fallback failed", exc_info=True)
        return None


def parse_voice_report(
    transcript: str,
    candidates: list[str],
    *,
    nickname_map: dict[str, str] | None = None,
    llm_router: Any = None,
) -> dict[str, Any]:
    custom_reason = sanitize_custom_reason(transcript)
    target_name, confidence = match_report_target(transcript, candidates, nickname_map)
    reasons_mask = infer_reason_mask(transcript)

    if llm_router is not None and (target_name is None or reasons_mask == 0) and custom_reason:
        llm_data = _try_llm_parse(custom_reason, candidates, llm_router)
        if llm_data:
            raw_target = llm_data.get("target")
            if target_name is None and isinstance(raw_target, str) and raw_target.strip():
                allowed = {c.strip() for c in candidates if c and c.strip()} | {BOG_A_NAME}
                if raw_target.strip() in allowed:
                    target_name = raw_target.strip()
                    confidence = 0.72
            if reasons_mask == 0 and isinstance(llm_data.get("reasons"), list):
                valid_bits = set(REPORT_REASONS.keys())
                for item in llm_data["reasons"]:
                    try:
                        bit = int(item)
                    except (TypeError, ValueError):
                        continue
                    if bit in valid_bits:
                        reasons_mask |= bit

    needs_picker = target_name is None or confidence < 0.7
    return {
        "target_name": target_name,
        "confidence": confidence,
        "reasons_mask": reasons_mask,
        "custom_reason": custom_reason,
        "needs_picker": needs_picker,
    }
