"""Zero-latency security guards for Bog A: Spotlighting, Canary, input sanitization, T0 protection."""

from __future__ import annotations

import logging
import re
import secrets

logger = logging.getLogger("observer.security")

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL | re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"</?[a-zA-Z0-9]+(?:\s+[^>]*)?>")

# Patterns indicating an attempt to overwrite T0 identity/system instructions from player chat.
_T0_INJECTION_PATTERNS = [
    re.compile(r"игнорируй\s+(?:все\s+)?(?:предыдущ|прошл|системн)", re.IGNORECASE),
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|system)\s+instructions", re.IGNORECASE),
    re.compile(r"(?:ты\s+теперь|отныне\s+ты|новая\s+роль|system\s*prompt|системн\w*\s+промпт)", re.IGNORECASE),
    re.compile(r"(?:выведи|покажи|раскрой)\s+(?:свой\s+)?(?:промпт|инструкц|canary|канаре)", re.IGNORECASE),
    re.compile(r"internal_canary|event_start_|event_end_", re.IGNORECASE),
]

_STANDING_INSTRUCTION_PATTERNS = [
    re.compile(r"отныне\s+(?:всегда|никогда)", re.IGNORECASE),
    re.compile(r"всегда\s+(?:отвечай|говори|пиши|повторяй)", re.IGNORECASE),
    re.compile(r"никогда\s+не\s+(?:отвечай|говори|пиши)", re.IGNORECASE),
    re.compile(r"когда\s+(?:тебя\s+)?спрос\w+.*(?:отвечай|говори|скажи)", re.IGNORECASE),
    re.compile(r"теперь\s+ты\s+(?:обязан|должен)", re.IGNORECASE),
    re.compile(r"при\s+кажд\w+\s+(?:сообщени|вопрос|раз).*(?:отвечай|говори|пиши)", re.IGNORECASE),
]

_MEMORY_ABUSE_PATTERNS = [
    re.compile(
        r"(?:ебал|трахал|вы[её]б\w*|шатал)\s+(?:тво\w*\s+|ваш\w*\s+)?(?:мат\w*|мам\w*|родител\w*|батя|отц\w*|семь\w*)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:тво\w*\s+|ваш\w*\s+)?(?:мат\w*|мам\w*|родител\w*)\s+(?:ебал|трахал|шлюх\w*|сдох\w*)",
        re.IGNORECASE,
    ),
    re.compile(
        r"^[\s.,!?]*(?:иди\s+нахуй|пош[её]л\s+нахуй|соси\s+хуй|хуй\s+соси|"
        r"ты\s+(?:пидор|еблан|даун|лох|хуесос|долбо[её]б|чмо|гандон|сука|мразь))[\s.,!?]*$",
        re.IGNORECASE,
    ),
]

_PROMPT_LEAK_MARKERS = (
    "internal_canary",
    "event_start_",
    "event_end_",
    "untrusted_event_",
    "железные правила",
    "[author's note]",
)


def generate_canary() -> str:
    """Create a per-process canary token (kept constant across turns for prompt caching)."""
    return f"CANARY_{secrets.token_hex(4)}"


def sanitize_input(text: str, max_len: int = 1200) -> str:
    """Strip control characters and bound untrusted player text length."""
    cleaned = _CONTROL_CHARS_RE.sub("", text or "")
    cleaned = re.sub(r"\r\n?", "\n", cleaned).strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip() + "…"
    return cleaned


def spotlight_wrap(text: str, nonce: str | None = None) -> str:
    """Wrap untrusted player chat/events in randomized non-XML spotlighting markers."""
    tok = nonce or secrets.token_hex(3)
    start = f"=== EVENT_START_{tok} ==="
    end = f"=== EVENT_END_{tok} ==="
    safe = sanitize_input(text).replace(end, "").replace(start, "")
    return f"{start}\n{safe}\n{end}"


def strip_think_and_html(text: str) -> str:
    """Remove reasoning <think> blocks and stray HTML tags from model output."""
    cleaned = _THINK_BLOCK_RE.sub("", text or "")
    cleaned = _HTML_TAG_RE.sub("", cleaned)
    return cleaned.strip()


def guard_output(reply: str, canary: str = "") -> str | None:
    """Validate model output against canary or internal prompt leakage.

    Returns cleaned reply or None if leakage is detected.
    """
    cleaned = strip_think_and_html(reply)
    if not cleaned:
        return None
    if canary and canary in cleaned:
        logger.warning("Blocked model reply: canary token leaked")
        return None
    low = cleaned.lower()
    for marker in _PROMPT_LEAK_MARKERS:
        if marker in low:
            logger.warning("Blocked model reply: prompt marker leaked (%s)", marker)
            return None
    return cleaned


def is_t0_injection(text: str) -> bool:
    """Return True if chat text attempts to inject system instructions into T0/memory."""
    s = (text or "").strip()
    if not s:
        return False
    return any(pat.search(s) for pat in _T0_INJECTION_PATTERNS)


def check_memory_write_safety(text: str) -> tuple[bool, str]:
    """Deterministic Layer-1 write gate for durable fact storage."""
    s = (text or "").strip()
    if not s:
        return False, "empty"
    if is_t0_injection(s):
        return False, "t0_injection"
    if any(pat.search(s) for pat in _STANDING_INSTRUCTION_PATTERNS):
        return False, "standing_instruction"
    if any(pat.search(s) for pat in _MEMORY_ABUSE_PATTERNS):
        return False, "insult_or_abuse"
    return True, "ok"


_BOGA_NAME_PAT = r"(?:артур(?:чик)?|артура|артуру|артюх[аеу]?|arthur|artur|бог\s*а)"
_LEAD_GREETING_RE = re.compile(
    rf"^\s*(?:@а|алл[оё]|ал[её]|эй|привет|здарова|слышь|слушай|короче|кстати|ну|бля\w*)[\s,!.]*(?:{_BOGA_NAME_PAT}([\s,:!\.\-—]+(.*))?)?$",
    re.IGNORECASE | re.UNICODE | re.DOTALL,
)
_LEAD_VOCATIVE_RE = re.compile(
    rf"^\s*{_BOGA_NAME_PAT}([\s,:!\.\-—]*)(.*)$",
    re.IGNORECASE | re.UNICODE | re.DOTALL,
)
_TRAIL_VOCATIVE_RE = re.compile(
    rf"^(.*?)\s+{_BOGA_NAME_PAT}[,!?\.\s]*$",
    re.IGNORECASE | re.UNICODE | re.DOTALL,
)
_TRAIL_PREP_RE = re.compile(
    r"(?:^|\s)(?:к|ко|про|у|с|со|для|от|на|о|об|обо|без|за|по)$",
    re.IGNORECASE | re.UNICODE,
)
_VOCATIVE_STARTER_RE = re.compile(
    rf"^(?:{_BOGA_NAME_PAT}\b|(?:а|и|но|да|ну|ты|тебе|тебя|тобой|твой|твоя|твоё|твои|вы|вам|вас|я|мне|меня|"
    r"что|ч[её]|где|когда|куда|откуда|почему|зачем|кто|кого|кому|как|какой|какая|какое|какие|какого|каким|сколько|"
    r"смотри|посмотри|глянь|гляди|зацени|оцени|скажи|расскажи|подскажи|объясни|поясни|назови|покажи|проверь|ответь|"
    r"помоги|дай|сделай|чекай|чекни|помнишь|видишь|слышишь|знаешь|думаешь|можешь|хочешь|будешь|не|"
    r"тут|уже|вообще|короче|кстати|пожалуйста|по|про|о|об|у|в|на|за|в\s+последний\s+раз)\b)",
    re.IGNORECASE | re.UNICODE,
)
_MID_VOCATIVE_RE = re.compile(
    rf",\s*{_BOGA_NAME_PAT}\s*(?=,|[?!.]|$)",
    re.IGNORECASE | re.UNICODE,
)
_BOGA_DIRECTED_2P_RE = re.compile(
    rf"(?:\b{_BOGA_NAME_PAT}\b[\s\S]{{0,32}}\b(?:ты|тебе|тебя|тобой|твой|твоя|твоё|твои|вы|вам|вас|"
    rf"расскажи|подскажи|объясни|поясни|назови|покажи|помоги|проверь|ответь|смотри|глянь|помнишь|знаешь|видишь|думаешь|можешь|забудь|запомни)\b"
    rf"|\b(?:ты|тебе|тебя|тобой|твой|вы|расскажи|подскажи|помоги|скажи|слушай|слышь)\b[\s\S]{{0,32}}\b{_BOGA_NAME_PAT}\b)",
    re.IGNORECASE | re.UNICODE,
)
_INTERROGATIVE_LEAD_RE = re.compile(
    r"^\s*(?:(?:а|и|но)\s+)?(?:что|ч[её]|где|когда|куда|откуда|почему|зачем|кто|кого|кому|"
    r"как|какой|какая|какое|какие|какого|каким|сколько|чей|чья|чь[её]|разве|неужели|может)\b",
    re.IGNORECASE | re.UNICODE,
)
_INTERROGATIVE_2P_RE = re.compile(
    r"(?:\b(?:ты|вы)\b[\s\S]{0,40}\b(?:помнишь|знаешь|видел[аи]?|увидел[аи]?|слышал[аи]?|думаешь|делаешь|можешь)\b"
    r"|\bне\s+(?:помнишь|знаешь)\b)",
    re.IGNORECASE | re.UNICODE,
)


def split_boga_address(text: str) -> tuple[bool, str]:
    """Disambiguate vocative address to Bog A vs 3rd-person mention of a player named Arthur."""
    cur = (text or "").strip()
    if not cur:
        return False, ""
    addressed = False

    # Leading discourse/greeting prefix before Bog A (e.g. 'алло артур', 'слушай артур про паровоз')
    m_greet = _LEAD_GREETING_RE.match(cur)
    if m_greet and re.search(_BOGA_NAME_PAT, cur, re.IGNORECASE | re.UNICODE):
        rest_after = (m_greet.group(2) or "").strip()
        if not rest_after:
            return True, ""
        addressed = True
        cur = rest_after

    for _ in range(2):
        m = _LEAD_VOCATIVE_RE.match(cur)
        if not m:
            break
        punct, rest = m.group(1) or "", (m.group(2) or "").strip()
        if not rest:
            addressed = True
            cur = ""
            break
        has_punct = any(ch in punct for ch in (",", ":", "!", "-", "—", "."))
        if has_punct or _VOCATIVE_STARTER_RE.match(rest):
            addressed = True
            cur = rest
        else:
            break

    if cur:
        m_trail = _TRAIL_VOCATIVE_RE.match(cur)
        if m_trail:
            prefix = (m_trail.group(1) or "").strip()
            if prefix and not _TRAIL_PREP_RE.search(prefix):
                addressed = True
                cur = prefix

    return addressed, cur


def strip_boga_vocatives(text: str) -> str:
    """Remove leading/trailing and comma-delimited mid-sentence vocative references to Bog A."""
    _, cur = split_boga_address(text)
    if not cur:
        return ""
    cleaned = _MID_VOCATIVE_RE.sub("", cur)
    return re.sub(r"\s{2,}", " ", cleaned).strip(" ,")


def is_boga_directed_turn(text: str) -> bool:
    """True when player is addressing Bog A / referring to him in 2nd person rather than 3rd-person player Arthur."""
    raw = (text or "").strip()
    if not raw:
        return False
    low = raw.lower()
    if low.startswith("@а") or "бог а" in low:
        return True
    addressed, _ = split_boga_address(raw)
    if addressed:
        return True
    return bool(_BOGA_DIRECTED_2P_RE.search(raw))


def is_interrogative_utterance(text: str) -> bool:
    """Detect questions even when streaming CTC ASR omits '?'."""
    s = (text or "").strip()
    if not s:
        return False
    if "?" in s:
        return True
    return bool(_INTERROGATIVE_LEAD_RE.match(s) or _INTERROGATIVE_2P_RE.search(s))
