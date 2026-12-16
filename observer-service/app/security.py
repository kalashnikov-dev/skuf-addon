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
