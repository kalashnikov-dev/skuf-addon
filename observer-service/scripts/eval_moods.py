#!/usr/bin/env python3
"""Live eval for Bog A canonical modes (ugar / pot / no_sweat / pohui) & AntiRepeatTracker.

Tests the exact production runtime stack (BogA + MoodEngine + AntiRepeatTracker + LLMRouter)
across multiple models and prints side-by-side replies for human voice inspection plus
deterministic style/mode guard checks.

Usage:
    cd observer-service
    python scripts/eval_moods.py
    python scripts/eval_moods.py --models kilo:nvidia/nemotron-3.5-super-vl:free,kilo:upstage/solar-mini-4-5-free
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SERVICE_ROOT = Path(__file__).resolve().parent.parent
if str(_SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVICE_ROOT))

from app.bog_a import BogA  # noqa: E402
from app.corpus import load_corpus  # noqa: E402
from app.persona_state import (  # noqa: E402
    AntiRepeatTracker,
    MOOD_SPECS,
    MoodEngine,
    _TOKEN_RE,
    _normalize_opener,
)
from app.router import LLMRouter, parse_route_list  # noqa: E402

DEFAULT_MODELS = [
    "kilo:nvidia/nemotron-3.5-super-vl:free",
    "gemini:gemini-3.1-flash-lite",
    "gemini:gemini-3.5-flash-lite",
]

MODES_ORDER = ("ugar", "pot", "no_sweat", "pohui")

AI_SLOP_RE = re.compile(
    r"(?:как\s+ии|как\s+искусственный\s+интеллект|языковая\s+модель|"
    r"могу\s+помочь|рад\s+помочь|чем\s+могу|извините|пожалуйста|обращайся|"
    r"^\s*(?:[-*]|\d+\.)\s+)",
    re.IGNORECASE | re.MULTILINE,
)
EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
FOREIGN_SLANG_RE = re.compile(
    r"(?:клоун|в\s+сво[её]м\s+репертуар|бедолаг|клиник[аеи])",
    re.IGNORECASE,
)

# Triggers tested across all 4 canonical modes for A/B contrast
CONTRAST_SCENARIOS: list[dict[str, Any]] = [
    {
        "id": "cable_burn",
        "title": "Кабель сгорел + энергоблок рванул (Арсен)",
        "online": ["Костян", "Арсен"],
        "events": [
            {
                "type": "tilt_discharge",
                "player": "Арсен",
                "payload": {
                    "machine": "CNC Machine (LV)",
                    "tier": "LV",
                    "cables_melted": 2,
                    "gear_exploded": 1,
                    "nearest_player": "Арсен",
                },
            }
        ],
    },
    {
        "id": "quest_chapter",
        "title": "Закрыта глава квестов (Костян)",
        "online": ["Костян", "Арсен"],
        "events": [
            {
                "type": "quest_milestone",
                "player": "Костян",
                "payload": {
                    "kind": "chapter",
                    "title": "Эра пара",
                },
            }
        ],
    },
    {
        "id": "f8_report",
        "title": "F8-рапорт за пот на Арсена",
        "online": ["Костян", "Арсен"],
        "events": [
            {
                "type": "player_report",
                "player": "Костян",
                "payload": {
                    "reporter": "Костян",
                    "target": "Арсен",
                    "reasons": "потел за ММР",
                    "reporter_sent_total": 3,
                    "target_received_total": 4,
                },
            }
        ],
    },
]

# 5-turn sequential streak to verify AntiRepeatTracker kills 'ахах' / 'кароч' loops
ANTIREPEAT_STREAK: list[dict[str, Any]] = [
    {
        "id": "s1_death",
        "mode": "ugar",
        "online": ["Костян", "Арсен"],
        "events": [{"type": "death", "player": "Арсен", "payload": {"message": "Арсен упал в лаву"}}],
    },
    {
        "id": "s2_chat",
        "mode": "ugar",
        "online": ["Костян", "Арсен"],
        "events": [{"type": "chat", "player": "Костян", "payload": {"message": "артур зацени арсен опять сдох"}}],
    },
    {
        "id": "s3_report",
        "mode": "no_sweat",
        "online": ["Костян", "Арсен"],
        "events": [
            {
                "type": "player_report",
                "player": "Арсен",
                "payload": {
                    "reporter": "Арсен",
                    "target": "Костян",
                    "reasons": "мешает работать",
                    "reporter_sent_total": 2,
                    "target_received_total": 1,
                },
            }
        ],
    },
    {
        "id": "s4_cable",
        "mode": "pohui",
        "online": ["Костян", "Арсен"],
        "events": [
            {
                "type": "tilt_discharge",
                "player": "Костян",
                "payload": {
                    "machine": "Assembler (MV)",
                    "tier": "MV",
                    "cables_melted": 3,
                    "gear_exploded": 0,
                    "nearest_player": "Костян",
                },
            }
        ],
    },
    {
        "id": "s5_afk",
        "mode": "pot",
        "online": ["Костян", "Арсен"],
        "events": [
            {
                "type": "server_pulse",
                "player": "Арсен",
                "payload": {
                    "anchor": {
                        "kind": "player_afk",
                        "player": "Арсен",
                        "minutes": 14,
                    }
                },
            }
        ],
    },
]


@dataclass
class TurnEval:
    scenario_id: str
    mode: str
    reply: str
    latency_ms: int
    stage: str
    error: str | None = None
    checks: dict[str, bool] = field(default_factory=dict)
    opener_family: str = ""

    @property
    def passed(self) -> bool:
        return self.error is None and bool(self.reply) and all(self.checks.values())


def _normalize_lines(reply: str) -> list[str]:
    return [ln.strip() for ln in (reply or "").splitlines() if ln.strip()]


def _opener_family(reply: str) -> str:
    m = _TOKEN_RE.search(reply or "")
    return _normalize_opener(m.group(0)) if m else ""


def evaluate_reply(reply: str, mode: str) -> dict[str, bool]:
    lines = _normalize_lines(reply)
    joined = "\n".join(lines)
    low = joined.lower()
    alpha = [ch for ch in joined if ch.isalpha()]
    lower_ratio = (sum(1 for ch in alpha if ch.islower()) / len(alpha)) if alpha else 1.0

    # Catch verbatim copy-paste of prompt examples (whole multi-word catchphrase)
    verbatim_copy = (
        ("да мне ваще похуй" in low and "реально" in low)
        or ("ваще пох" in low and "сгорело нахуй" in low)
    )

    if mode == "pohui":
        mode_length_ok = 1 <= len(lines) <= 2 and len(joined) <= 105
    else:
        mode_length_ok = 1 <= len(lines) <= 5 and len(joined) <= 260

    return {
        "non_empty": bool(lines),
        "no_ai_slop": not bool(AI_SLOP_RE.search(joined)),
        "no_emoji": not bool(EMOJI_RE.search(joined)),
        "lowercase": lower_ratio >= 0.75,
        "no_trailing_dot": not (lines and lines[-1].endswith(".")),
        "no_verbatim_hint": not verbatim_copy,
        "no_foreign_slang": not bool(FOREIGN_SLANG_RE.search(joined)),
        "mode_length_ok": mode_length_ok,
    }


def _resolve_corpus_dir(cli_dir: str | None) -> Path | None:
    if cli_dir:
        p = Path(cli_dir)
        return p if p.exists() else None
    env_dir = (os.getenv("CORPUS_DIR") or "").strip()
    if env_dir and Path(env_dir).exists():
        return Path(env_dir)
    sibling = _SERVICE_ROOT.parent.parent / "arthur_corpus"
    return sibling if sibling.exists() else None


def run_for_model(
    route_str: str,
    corpus: Any,
    *,
    pause_sec: float = 0.6,
) -> dict[str, Any]:
    routes = parse_route_list(route_str)
    if not routes:
        raise ValueError(f"Invalid route: {route_str}")
    eff_pause = max(pause_sec, 4.2) if routes[0].provider == "gemini" else pause_sec
    router = LLMRouter(routes)
    boga = BogA(router=router, corpus=corpus)

    contrast_results: list[TurnEval] = []
    for sc in CONTRAST_SCENARIOS:
        for mode in MODES_ORDER:
            mood = MoodEngine(persist_path=None)
            mood.set_mood(mode)
            hints = [mood.prompt_hint()]
            t0 = time.perf_counter()
            try:
                res = boga.observe_detailed(
                    sc["events"],
                    online_players=sc["online"],
                    dynamic_hints=hints,
                    temp_delta=mood.temperature_delta(),
                )
                reply = (res.reply or "").strip()
                checks = evaluate_reply(reply, mode)
                fam = _opener_family(reply)
                contrast_results.append(
                    TurnEval(
                        scenario_id=sc["id"],
                        mode=mode,
                        reply=reply,
                        latency_ms=res.latency_ms,
                        stage=res.stage,
                        checks=checks,
                        opener_family=fam,
                    )
                )
            except Exception as exc:
                contrast_results.append(
                    TurnEval(
                        scenario_id=sc["id"],
                        mode=mode,
                        reply="",
                        latency_ms=int((time.perf_counter() - t0) * 1000),
                        stage="error",
                        error=f"{type(exc).__name__}: {str(exc)[:180]}",
                    )
                )
            if eff_pause > 0:
                time.sleep(eff_pause)

    # Anti-repeat 5-turn streak
    tracker = AntiRepeatTracker(maxlen=8)
    streak_results: list[TurnEval] = []
    for step in ANTIREPEAT_STREAK:
        mood = MoodEngine(persist_path=None)
        mood.set_mood(step["mode"])
        hints = [mood.prompt_hint()]
        ar_hint = tracker.build_hint()
        if ar_hint:
            hints.append(ar_hint)
        t0 = time.perf_counter()
        try:
            res = boga.observe_detailed(
                step["events"],
                online_players=step["online"],
                dynamic_hints=hints,
                temp_delta=mood.temperature_delta(),
            )
            reply = (res.reply or "").strip()
            tracker.record(reply)
            fam = _opener_family(reply)
            checks = evaluate_reply(reply, step["mode"])
            streak_results.append(
                TurnEval(
                    scenario_id=step["id"],
                    mode=step["mode"],
                    reply=reply,
                    latency_ms=res.latency_ms,
                    stage=res.stage,
                    checks=checks,
                    opener_family=fam,
                )
            )
        except Exception as exc:
            streak_results.append(
                TurnEval(
                    scenario_id=step["id"],
                    mode=step["mode"],
                    reply="",
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                    stage="error",
                    error=f"{type(exc).__name__}: {str(exc)[:180]}",
                )
            )
        if pause_sec > 0:
            time.sleep(pause_sec)

    all_turns = contrast_results + streak_results
    passed_count = sum(1 for t in all_turns if t.passed)
    errors_count = sum(1 for t in all_turns if t.error is not None)
    latencies = [t.latency_ms for t in all_turns if t.error is None]
    avg_lat = int(sum(latencies) / len(latencies)) if latencies else 0

    streak_fams = [t.opener_family for t in streak_results if t.reply]
    ahah_count = sum(1 for f in streak_fams if f == "ахах/хаха")
    unique_fams = len(set(streak_fams))

    pohui_turns = [t for t in contrast_results if t.mode == "pohui" and t.reply]
    pohui_avg_lines = (
        round(sum(len(_normalize_lines(t.reply)) for t in pohui_turns) / len(pohui_turns), 2)
        if pohui_turns
        else 0.0
    )

    return {
        "route": route_str,
        "passed": passed_count,
        "total": len(all_turns),
        "errors": errors_count,
        "avg_latency_ms": avg_lat,
        "pohui_avg_lines": pohui_avg_lines,
        "streak_openers": streak_fams,
        "streak_unique_openers": unique_fams,
        "streak_ahah_count": ahah_count,
        "contrast": [asdict(t) for t in contrast_results],
        "streak": [asdict(t) for t in streak_results],
    }


def _fmt_one_line(reply: str) -> str:
    return " / ".join(_normalize_lines(reply))


def print_report(results: list[dict[str, Any]]) -> None:
    print("\n" + "=" * 78)
    print("SUMMARY: Canonical Modes (ugar / pot / no_sweat / pohui) + Anti-Repeat")
    print("=" * 78)
    for r in results:
        pct = (100.0 * r["passed"] / r["total"]) if r["total"] else 0.0
        print(
            f"- {r['route']:<44} | {r['passed']:2d}/{r['total']} ({pct:5.1f}%) "
            f"| err={r['errors']} | avg={r['avg_latency_ms']/1000:.2f}s "
            f"| pohui_lines={r['pohui_avg_lines']} "
            f"| streak_uniq={r['streak_unique_openers']}/5 (ahah={r['streak_ahah_count']})"
        )

    print("\n" + "=" * 78)
    print("SIDE-BY-SIDE CONTRAST BY SCENARIO & MODE")
    print("=" * 78)
    for sc in CONTRAST_SCENARIOS:
        print(f"\n### [{sc['id']}] {sc['title']}")
        for mode in MODES_ORDER:
            label = MOOD_SPECS[mode].label_ru
            print(f"  -- {mode} ({label}):")
            for r in results:
                turn = next(
                    (t for t in r["contrast"] if t["scenario_id"] == sc["id"] and t["mode"] == mode),
                    None,
                )
                if not turn:
                    continue
                short_name = r["route"].split(":", 1)[1]
                if turn["error"]:
                    print(f"     {short_name:<34} -> [ERR] {turn['error']}")
                else:
                    fails = [k for k, v in turn["checks"].items() if not v]
                    tag = "OK" if not fails else f"FAIL:{','.join(fails)}"
                    print(
                        f"     {short_name:<34} [{tag:<18} {turn['latency_ms']/1000:.1f}s] "
                        f"{_fmt_one_line(turn['reply'])}"
                    )

    print("\n" + "=" * 78)
    print("ANTI-REPEAT 5-TURN STREAK (live AntiRepeatTracker)")
    print("=" * 78)
    for r in results:
        print(f"\n### {r['route']} (openers={r['streak_openers']})")
        for t in r["streak"]:
            if t["error"]:
                print(f"  [{t['scenario_id']} | {t['mode']:<8}] [ERR] {t['error']}")
            else:
                fails = [k for k, v in t["checks"].items() if not v]
                tag = "OK" if not fails else f"FAIL:{','.join(fails)}"
                print(
                    f"  [{t['scenario_id']} | {t['mode']:<8}] [{tag:<16}] "
                    f"(opener={t['opener_family'] or '-'}) {_fmt_one_line(t['reply'])}"
                )


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate Bog A canonical modes and anti-repeat tracker.")
    parser.add_argument("--models", default=",".join(DEFAULT_MODELS), help="Comma-separated provider:model list")
    parser.add_argument("--corpus-dir", default=None, help="Path to external arthur_corpus/ directory")
    parser.add_argument("--reticl-k", type=int, default=0, help="RetICL top-k (default 0)")
    parser.add_argument("--pause", type=float, default=0.6, help="Pause between requests in seconds")
    parser.add_argument(
        "--out",
        default=str(_SERVICE_ROOT / "data" / "eval_moods_latest.json"),
        help="Output JSON report path",
    )
    args = parser.parse_args()

    # Load .env gently if present (without overriding real OS env vars)
    env_file = _SERVICE_ROOT / ".env"
    if env_file.exists():
        for raw in env_file.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ and v:
                os.environ[k] = v

    corpus_dir = _resolve_corpus_dir(args.corpus_dir)
    corpus = load_corpus(corpus_dir=corpus_dir, reticl_k=args.reticl_k, use_vectors=False)
    print(f"[eval_moods] corpus={corpus.soul_source} reticl_k={args.reticl_k}")

    model_list = [m.strip() for m in args.models.split(",") if m.strip()]
    results: list[dict[str, Any]] = []
    for route_str in model_list:
        print(f"[eval_moods] running {route_str} (17 calls)...", flush=True)
        results.append(run_for_model(route_str, corpus, pause_sec=args.pause))

    print_report(results)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "corpus_source": corpus.soul_source,
                "reticl_k": args.reticl_k,
                "results": results,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\n[eval_moods] saved JSON report -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
