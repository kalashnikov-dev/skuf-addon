#!/usr/bin/env python3
"""Pre-commit & CI privacy guard for SkufAddon.

Blocks:
1. Raw Arthur chat dumps, private memory state, .env secrets, local MCP configs, and SQLite DBs.
2. Common API key / private key patterns accidentally staged into tracked text files.

Never prints matched secret values.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

FORBIDDEN_BASENAMES = frozenset(
    {
        "result.json",
        "chat_output.txt",
        "trajectories.jsonl",
        "ratings.jsonl",
        "dossiers.json",
        "mood.json",
        "facts.json",
        "history.json",
        ".env",
        ".env.local",
        "mcp_config.json",
        ".mcp.json",
        "mcp.json",
    }
)

FORBIDDEN_EXTENSIONS = frozenset({".sqlite", ".sqlite3", ".db"})

FORBIDDEN_PREFIXES = (
    ".agents/",
    "observer-service/data/",
    "observer-service/data-local/",
)

# Existing minimal 10 KB built-in fallback committed before arthur_corpus/ split
ALLOWED_TRACKED_PATHS = frozenset({"observer-service/app/chat_output.txt"})

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Google AI Studio / Gemini key", re.compile(r"AIzaSy[A-Za-z0-9_-]{30,}")),
    ("OpenRouter API key", re.compile(r"sk-or-v1-[a-f0-9]{32,}")),
    ("OpenAI API key", re.compile(r"sk-(?:proj|live|test)-[A-Za-z0-9_-]{20,}")),
    ("GitHub PAT", re.compile(r"(?:ghp|gho|ghu|ghs)_[A-Za-z0-9]{30,}")),
    ("Private key header", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
]

MAX_SCAN_BYTES = 2 * 1024 * 1024
SELF_REL = "scripts/check_privacy_guard.py"

OBSERVER_JAVA_PREFIX = "src/main/java/com/arturgpt/skufaddon/observer/"
FTB_QUESTS_IMPORT_RE = re.compile(r"^\s*import\s+dev\.ftb\.mods\.ftbquests\.quest\.")
FTB_CLIENT_ONLY_TITLE_RE = re.compile(r"\.(?:getTitle|getAltTitle|getMutableTitle)\s*\(")


def _normalize_rel(raw: str, repo_root: Path) -> str:
    p = Path(raw)
    if p.is_absolute():
        try:
            p = p.resolve().relative_to(repo_root.resolve())
        except ValueError:
            pass
    s = p.as_posix()
    while s.startswith("./"):
        s = s[2:]
    return s


def _all_tracked_files(repo_root: Path) -> list[str]:
    proc = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=repo_root,
        capture_output=True,
        check=True,
    )
    return [chunk.decode("utf-8", errors="replace") for chunk in proc.stdout.split(b"\x00") if chunk]


def check_paths(rel_paths: list[str], repo_root: Path) -> list[str]:
    violations: list[str] = []
    for raw in rel_paths:
        rel = _normalize_rel(raw, repo_root)
        low = rel.lower()
        name = Path(low).name

        if name != ".env.example" and low not in ALLOWED_TRACKED_PATHS:
            if name in FORBIDDEN_BASENAMES:
                violations.append(f"{rel}: forbidden private/raw filename '{name}'")
                continue
            if Path(low).suffix in FORBIDDEN_EXTENSIONS:
                violations.append(f"{rel}: forbidden database extension '{Path(low).suffix}'")
                continue
            if any(low.startswith(pref) for pref in FORBIDDEN_PREFIXES):
                violations.append(f"{rel}: forbidden private directory path")
                continue

        if low == SELF_REL:
            continue

        full = repo_root / rel
        if not full.is_file():
            continue
        try:
            if full.stat().st_size > MAX_SCAN_BYTES:
                continue
            raw_bytes = full.read_bytes()
        except OSError:
            continue

        if b"\x00" in raw_bytes:
            continue  # binary file

        text = raw_bytes.decode("utf-8", errors="ignore")
        check_ftb_client_title = (
            low.startswith(OBSERVER_JAVA_PREFIX)
            and low.endswith(".java")
            and any(FTB_QUESTS_IMPORT_RE.match(ln) for ln in text.splitlines())
        )
        for lineno, line in enumerate(text.splitlines(), 1):
            if "privacy-guard:allow" in line:
                continue
            for label, pat in SECRET_PATTERNS:
                if pat.search(line):
                    violations.append(f"{rel}:{lineno}: detected potential secret ({label})")
            if check_ftb_client_title:
                stripped = line.strip()
                if stripped.startswith(("//", "/*", "*")):
                    continue
                if FTB_CLIENT_ONLY_TITLE_RE.search(stripped):
                    violations.append(
                        f"{rel}:{lineno}: client-only FTB Quests title method (@OnlyIn(Dist.CLIENT)); "
                        "use getRawTitle() + TextUtils.parseRawText()"
                    )
    return violations


def main() -> int:
    parser = argparse.ArgumentParser(description="Check files against privacy and secret rules.")
    parser.add_argument("files", nargs="*", help="Paths to check (e.g., from pre-commit)")
    parser.add_argument("--all-tracked", action="store_true", help="Scan all git-tracked files")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    targets = _all_tracked_files(repo_root) if args.all_tracked else list(args.files)
    if not targets:
        return 0

    violations = check_paths(targets, repo_root)
    if violations:
        print("[privacy-guard] BLOCKED:", file=sys.stderr)
        for v in violations:
            print(f"  - {v}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
