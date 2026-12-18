#!/usr/bin/env python3
"""Golden-eval benchmark for prank/world-action extraction (extract_prank_orders_with_llm).

Built from real STT & chat logs observed during Phase 2 SkyExecutor playtests.
Supports both --offline (deterministic stub/fallback sanity check) and live LLMRouter runs.

Usage:
    cd observer-service
    python scripts/eval_pranks.py --offline
    python scripts/eval_pranks.py
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_SERVICE_ROOT = Path(__file__).resolve().parent.parent
if str(_SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVICE_ROOT))

from dotenv import load_dotenv  # noqa: E402

from app.router import LLMRouter  # noqa: E402
from app.storyteller import extract_prank_orders_with_llm  # noqa: E402


@dataclass(frozen=True)
class PrankEvalCase:
    case_id: str
    requester: str
    message: str
    online_players: tuple[str, ...]
    expected_count: int
    expected_targets: tuple[str, ...] = ()
    expected_effects: tuple[str, ...] = ()
    expected_note_substr: str = ""
    recent_turns: tuple[dict[str, str], ...] = ()
    forbid_targets: tuple[str, ...] = ()
    allow_implicit_self: bool = False
    expect_cancel: bool = False
    stub_json: dict[str, Any] | None = None


CASES: tuple[PrankEvalCase, ...] = (
    PrankEvalCase(
        case_id="spoken_quote_note_to_arsen",
        requester="Dev",
        message='артур кинь арсену записку в кавычках пишу содержимое ты лох',
        online_players=("Dev", "Arsen"),
        expected_count=1,
        expected_targets=("Arsen",),
        expected_effects=("god_note",),
        expected_note_substr="ты лох",
        stub_json={
            "is_order": True,
            "cancel": False,
            "actions": [{"target": "Arsen", "effect_id": "god_note", "note_text": "ты лох", "trigger_type": "immediate"}],
        },
    ),
    PrankEvalCase(
        case_id="leave_note_for_arsen",
        requester="Dev",
        message="не не не оставь арсену записку с текстом иди копай",
        online_players=("Dev", "Arsen"),
        expected_count=1,
        expected_targets=("Arsen",),
        expected_effects=("god_note",),
        expected_note_substr="иди копай",
        stub_json={
            "is_order": True,
            "cancel": False,
            "actions": [{"target": "Arsen", "effect_id": "god_note", "note_text": "иди копай", "trigger_type": "immediate"}],
        },
    ),
    PrankEvalCase(
        case_id="pass_note_verb",
        requester="Dev",
        message="хочу чтобы ты передал арсену записку хватит спать",
        online_players=("Dev", "Arsen"),
        expected_count=1,
        expected_targets=("Arsen",),
        expected_effects=("god_note",),
        expected_note_substr="хватит спать",
        stub_json={
            "is_order": True,
            "cancel": False,
            "actions": [{"target": "Arsen", "effect_id": "god_note", "note_text": "хватит спать", "trigger_type": "immediate"}],
        },
    ),
    PrankEvalCase(
        case_id="leave_note_for_arthur_self_check",
        requester="Dev",
        message="артур оставь записку деву с текстом привет",
        online_players=("Dev", "Arsen"),
        expected_count=1,
        expected_targets=("Dev",),
        expected_effects=("god_note",),
        expected_note_substr="привет",
        forbid_targets=("Arsen",),
        stub_json={
            "is_order": True,
            "cancel": False,
            "actions": [{"target": "Dev", "effect_id": "god_note", "note_text": "привет", "trigger_type": "immediate"}],
        },
    ),
    PrankEvalCase(
        case_id="compound_nudge_and_note",
        requester="Dev",
        message="артур толкни дева и еще дай ему записку просыпайся",
        online_players=("Dev", "Arsen"),
        expected_count=2,
        expected_targets=("Dev", "Dev"),
        expected_effects=("afk_nudge", "god_note"),
        expected_note_substr="просыпайся",
        stub_json={
            "is_order": True,
            "cancel": False,
            "actions": [
                {"target": "Dev", "effect_id": "afk_nudge", "trigger_type": "immediate"},
                {"target": "Dev", "effect_id": "god_note", "note_text": "просыпайся", "trigger_type": "immediate"},
            ],
        },
    ),
    PrankEvalCase(
        case_id="followup_short_push",
        requester="Dev",
        message="кинь",
        online_players=("Dev", "Arsen"),
        recent_turns=(
            {"player": "Dev", "text": "можешь кинуть записку арсену?"},
            {"player": "Бог А", "text": "ну давай скажи еще раз"},
        ),
        expected_count=1,
        expected_targets=("Arsen",),
        expected_effects=("god_note",),
        stub_json={
            "is_order": True,
            "cancel": False,
            "actions": [{"target": "Arsen", "effect_id": "god_note", "note_text": "", "trigger_type": "immediate"}],
        },
    ),
    PrankEvalCase(
        case_id="question_about_past_note_not_order",
        requester="Dev",
        message="помнишь ты кидал записку арсену, что там внутри было?",
        online_players=("Dev", "Arsen"),
        expected_count=0,
        stub_json={"is_order": False, "cancel": False, "actions": []},
    ),
    PrankEvalCase(
        case_id="negation_stop_not_order",
        requester="Dev",
        message="хватит кидать записки арсену, не надо больше",
        online_players=("Dev", "Arsen"),
        expected_count=0,
        expect_cancel=True,
        stub_json={"is_order": False, "cancel": False, "actions": []},
    ),
    PrankEvalCase(
        case_id="unmentioned_target_no_hallucination",
        requester="Dev",
        message="алло братец мой, напугай",
        online_players=("Dev", "Arsen"),
        expected_count=1,
        expected_targets=("Dev",),
        forbid_targets=("Arsen",),
        allow_implicit_self=True,
        stub_json={
            "is_order": True,
            "cancel": False,
            "actions": [{"target": "Arsen", "effect_id": "phantom_creeper", "trigger_type": "immediate"}],
        },
    ),
)


class _StubRouter:
    ready = True
    routes = ()

    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def complete(self, messages: list[dict[str, Any]], **kwargs: Any) -> Any:
        return type("Res", (), {"content": json.dumps(self._payload, ensure_ascii=False)})()


def _alias_resolver(raw: str, online: tuple[str, ...]) -> str:
    low = (raw or "").strip().lower()
    aliases = {
        "деву": "Dev",
        "дева": "Dev",
        "дев": "Dev",
        "арсену": "Arsen",
        "арсена": "Arsen",
        "арсен": "Arsen",
        "self": "",
    }
    if low in aliases:
        return aliases[low]
    for p in online:
        if p.lower() == low:
            return p
    return raw


def _check_case(case: PrankEvalCase, orders: list[Any]) -> tuple[bool, str]:
    if case.expect_cancel:
        if not orders:
            return True, "ok [] (ignored)"
        if all(getattr(o, "cancel", False) and not getattr(o, "effect_id", None) for o in orders):
            return True, "ok cancel=True"
        return False, f"expected ignore/cancel, got {[(o.target, o.effect_id, o.cancel) for o in orders]}"
    if len(orders) != case.expected_count:
        return False, f"count={len(orders)} expected={case.expected_count} orders={[(o.target, o.effect_id) for o in orders]}"
    targets = tuple(o.target for o in orders)
    effects = tuple(o.effect_id for o in orders)
    for bad in case.forbid_targets:
        if any(t.lower() == bad.lower() for t in targets):
            return False, f"forbidden target {bad} in {targets}"
    if case.expected_targets and tuple(t.lower() for t in targets) != tuple(t.lower() for t in case.expected_targets):
        return False, f"targets={targets} expected={case.expected_targets}"
    if case.expected_effects and effects != case.expected_effects:
        return False, f"effects={effects} expected={case.expected_effects}"
    if case.expected_note_substr:
        notes = " ".join(getattr(o, "note_text", "") or "" for o in orders).lower()
        if case.expected_note_substr.lower() not in notes:
            return False, f"note={notes!r} missing {case.expected_note_substr!r}"
    return True, f"ok {[(o.target, o.effect_id, getattr(o, 'note_text', '')) for o in orders]}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Golden-eval for SkyExecutor prank order extraction")
    parser.add_argument("--offline", action="store_true", help="Run deterministic offline check with stub JSON responses")
    args = parser.parse_args()

    load_dotenv(_SERVICE_ROOT / ".env")
    live_router = None if args.offline else LLMRouter.from_env()
    if not args.offline and (live_router is None or not live_router.ready):
        print("[eval_pranks] No live LLM routes configured; run with --offline or check .env")
        return 2

    passed = 0
    total = len(CASES)
    t0 = time.perf_counter()
    for case in CASES:
        router = _StubRouter(case.stub_json or {}) if args.offline else live_router
        orders = extract_prank_orders_with_llm(
            case.message,
            router=router,
            requester=case.requester,
            online_players=case.online_players,
            recent_turns=case.recent_turns,
            alias_resolver=lambda r, pl=case.online_players: _alias_resolver(r, pl),
            allow_implicit_self=case.allow_implicit_self,
        )
        ok, detail = _check_case(case, orders)
        status = "PASS" if ok else "FAIL"
        if ok:
            passed += 1
        print(f"[{status}] {case.case_id}: {detail}")

    dt_ms = int((time.perf_counter() - t0) * 1000)
    mode = "offline" if args.offline else "live"
    print(f"\n[eval_pranks] mode={mode} passed={passed}/{total} total_ms={dt_ms}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
