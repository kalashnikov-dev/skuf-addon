"""Minimal read-only SNBT parser tailored for FTB Quests files."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

_TOKEN_RE = re.compile(
    r"""
    (?P<ws>\s+)
    | (?P<comment>//[^\n]*|\#[^\n]*)
    | (?P<string>"(?:\\.|[^"\\])*")
    | (?P<sstring>'(?:\\.|[^'\\])*')
    | (?P<lbrace>\{)
    | (?P<rbrace>\})
    | (?P<lbrack>\[)
    | (?P<rbrack>\])
    | (?P<colon>:)
    | (?P<comma>,)
    | (?P<semicolon>;)
    | (?P<number>-?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?[bBsSlLfFdD]?)
    | (?P<ident>[A-Za-z0-9_.\-+]+)
    """,
    re.VERBOSE,
)


def _unescape(s: str) -> str:
    s = s[1:-1]
    out: list[str] = []
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "\\" and i + 1 < len(s):
            nxt = s[i + 1]
            if nxt in ('"', "'", "\\"):
                out.append(nxt)
            elif nxt == "n":
                out.append("\n")
            elif nxt == "t":
                out.append("\t")
            elif nxt == "r":
                out.append("\r")
            else:
                out.append("\\" + nxt)
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _parse_number(tok: str) -> int | float:
    suffix = tok[-1].lower()
    if suffix in ("b", "s", "l"):
        return int(tok[:-1])
    if suffix in ("f", "d"):
        return float(tok[:-1])
    if "." in tok or "e" in tok.lower():
        return float(tok)
    return int(tok)


def parse_snbt(text: str) -> Any:
    tokens: list[tuple[str, str]] = []
    pos = 0
    n = len(text)
    while pos < n:
        m = _TOKEN_RE.match(text, pos)
        if not m:
            snippet = text[pos : pos + 40].replace("\n", "\\n")
            raise ValueError(f"Unexpected SNBT syntax at offset {pos}: {snippet!r}")
        kind = m.lastgroup
        assert kind is not None
        if kind not in ("ws", "comment"):
            tokens.append((kind, m.group()))
        pos = m.end()

    idx = 0

    def peek() -> tuple[str, str] | None:
        return tokens[idx] if idx < len(tokens) else None

    def next_tok() -> tuple[str, str]:
        nonlocal idx
        t = tokens[idx]
        idx += 1
        return t

    def parse_value() -> Any:
        t = peek()
        if t is None:
            raise ValueError("Unexpected EOF in SNBT")
        kind, val = t
        if kind == "lbrace":
            return parse_obj()
        if kind == "lbrack":
            return parse_list()
        if kind in ("string", "sstring"):
            next_tok()
            return _unescape(val)
        if kind == "number":
            next_tok()
            return _parse_number(val)
        if kind == "ident":
            next_tok()
            if val == "true":
                return True
            if val == "false":
                return False
            return val
        raise ValueError(f"Unexpected token {t} in SNBT value")

    def parse_obj() -> dict[str, Any]:
        next_tok()  # {
        obj: dict[str, Any] = {}
        while True:
            t = peek()
            if t is None:
                raise ValueError("Unterminated SNBT object")
            if t[0] == "rbrace":
                next_tok()
                return obj
            if t[0] == "comma":
                next_tok()
                continue
            k_kind, k_val = next_tok()
            if k_kind in ("string", "sstring"):
                key = _unescape(k_val)
            elif k_kind in ("ident", "number"):
                key = k_val
            else:
                raise ValueError(f"Invalid SNBT key token {(k_kind, k_val)}")
            c = next_tok()
            if c[0] != "colon":
                raise ValueError(f"Expected ':' after SNBT key {key!r}, got {c}")
            obj[key] = parse_value()

    def parse_list() -> list[Any]:
        next_tok()  # [
        # Handle typed arrays like [I; 1, 2]
        if idx + 1 < len(tokens) and tokens[idx][0] == "ident" and tokens[idx + 1][0] == "semicolon":
            next_tok()
            next_tok()
        arr: list[Any] = []
        while True:
            t = peek()
            if t is None:
                raise ValueError("Unterminated SNBT list")
            if t[0] == "rbrack":
                next_tok()
                return arr
            if t[0] == "comma":
                next_tok()
                continue
            arr.append(parse_value())

    return parse_value()


def load_snbt(path: Path) -> Any:
    return parse_snbt(path.read_text(encoding="utf-8"))
