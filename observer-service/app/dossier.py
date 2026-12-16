"""Persistent deterministic per-player dossier (0 LLM tokens on write).

Tracks real in-game history per player across sessions (deaths, F8 reports sent/received,
hidden-tilt cable burns / gear explosions, quest milestones, and last mishap) so Bog A
naturally remembers each friend's reputation without bloating the prompt.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger("observer.dossier")


def _empty_entry(name: str) -> dict[str, Any]:
    return {
        "name": name,
        "deaths": 0,
        "last_death_cause": "",
        "reports_sent": 0,
        "reports_received": 0,
        "report_reasons": {},
        "cables_melted": 0,
        "gear_exploded": 0,
        "quest_milestones": 0,
        "last_milestone": "",
        "last_mishap": "",
        "last_seen_ts": 0.0,
    }


class PlayerDossierStore:
    """Thread-safe atomic JSON store for per-player server reputation."""

    def __init__(self, persist_path: Path | None = None) -> None:
        self.persist_path = Path(persist_path) if persist_path else None
        self._lock = threading.Lock()
        self._players: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if not self.persist_path or not self.persist_path.exists():
            return
        try:
            raw = json.loads(self.persist_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key, val in raw.items():
                    if isinstance(val, dict):
                        entry = _empty_entry(str(val.get("name") or key))
                        entry.update(val)
                        self._players[key] = entry
        except Exception:
            logger.exception("Failed to load player dossiers from %s", self.persist_path)

    def _save(self) -> None:
        if not self.persist_path:
            return
        try:
            self.persist_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.persist_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._players, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.persist_path)
        except Exception:
            logger.exception("Failed to save player dossiers to %s", self.persist_path)

    def _get_or_create(self, raw_name: str, resolve: Callable[[str], str]) -> dict[str, Any] | None:
        cleaned = (raw_name or "").strip()
        if not cleaned or cleaned.lower() in {"кто-то", "кого-то", "server", "claude", "none"}:
            return None
        canon = resolve(cleaned).strip() or cleaned
        key = canon.lower()
        entry = self._players.get(key)
        if entry is None:
            entry = _empty_entry(canon)
            self._players[key] = entry
        return entry

    def record_events(
        self,
        events: list[dict[str, Any]],
        *,
        resolve_name: Callable[[str], str] | None = None,
    ) -> None:
        resolve = resolve_name or (lambda s: s)
        now = time.time()
        changed = False

        with self._lock:
            for ev in events:
                etype = str(ev.get("type") or "")
                player_raw = str(ev.get("player") or "")
                payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}

                actor = self._get_or_create(player_raw, resolve)
                if actor is not None:
                    actor["last_seen_ts"] = now
                    changed = True

                if etype == "death" and actor is not None:
                    cause = str(payload.get("cause") or "unknown")
                    actor["deaths"] = int(actor.get("deaths", 0)) + 1
                    actor["last_death_cause"] = cause
                    actor["last_mishap"] = f"сдох ({cause})"
                    changed = True

                elif etype == "player_report":
                    rep = self._get_or_create(str(payload.get("reporter") or player_raw), resolve)
                    tgt = self._get_or_create(str(payload.get("target") or ""), resolve)
                    if rep is not None:
                        rep["reports_sent"] = int(rep.get("reports_sent", 0)) + 1
                        rep["last_seen_ts"] = now
                        changed = True
                    if tgt is not None:
                        tgt["reports_received"] = int(tgt.get("reports_received", 0)) + 1
                        reasons = payload.get("reasons") or []
                        if isinstance(reasons, str):
                            reasons = [reasons]
                        rmap = dict(tgt.get("report_reasons") or {})
                        for r in reasons:
                            rs = str(r).strip()
                            if rs:
                                rmap[rs] = int(rmap.get(rs, 0)) + 1
                        tgt["report_reasons"] = rmap
                        if reasons:
                            tgt["last_mishap"] = f"рапорт F8 ({reasons[0]})"
                        changed = True

                elif etype == "tilt_discharge":
                    near = self._get_or_create(str(payload.get("nearest_player") or player_raw), resolve)
                    cables = int(payload.get("cables_melted") or 0)
                    gear = int(payload.get("gear_exploded") or 0)
                    machine = str(payload.get("machine") or "машина")
                    if near is not None and (cables > 0 or gear > 0):
                        near["cables_melted"] = int(near.get("cables_melted", 0)) + cables
                        near["gear_exploded"] = int(near.get("gear_exploded", 0)) + gear
                        near["last_mishap"] = f"тильт на {machine} (каб.{cables}/блок.{gear})"
                        changed = True

                elif etype == "quest_milestone" and actor is not None:
                    actor["quest_milestones"] = int(actor.get("quest_milestones", 0)) + 1
                    title = str(payload.get("quest_title") or payload.get("chapter_title") or "")
                    if title:
                        actor["last_milestone"] = title
                    changed = True

            if changed:
                self._save()

    def _format_entry(self, entry: dict[str, Any]) -> str | None:
        bits: list[str] = []
        deaths = int(entry.get("deaths", 0))
        if deaths > 0:
            cause = entry.get("last_death_cause") or ""
            bits.append(f"смертей {deaths}" + (f" (посл.: {cause})" if cause else ""))
        rec = int(entry.get("reports_received", 0))
        if rec > 0:
            rmap = entry.get("report_reasons") or {}
            top_reason = Counter(rmap).most_common(1)[0][0] if rmap else ""
            bits.append(f"рапортов на него {rec}" + (f" (чаще: {top_reason})" if top_reason else ""))
        sent = int(entry.get("reports_sent", 0))
        if sent >= 2:
            bits.append(f"сам накатал рапортов {sent}")
        cables = int(entry.get("cables_melted", 0))
        gear = int(entry.get("gear_exploded", 0))
        if cables > 0 or gear > 0:
            bits.append(f"спалил кабелей {cables}" + (f" и энергоблоков {gear}" if gear > 0 else ""))
        ms = int(entry.get("quest_milestones", 0))
        if ms > 0 and entry.get("last_milestone"):
            bits.append(f"вех квестов {ms} (посл.: {entry['last_milestone']})")
        if not bits:
            return None
        return f"- {entry['name']}: " + ", ".join(bits)

    def format_for_players(
        self,
        players: list[str],
        *,
        resolve_name: Callable[[str], str] | None = None,
        max_players: int = 2,
    ) -> str:
        resolve = resolve_name or (lambda s: s)
        lines: list[str] = []
        seen: set[str] = set()
        with self._lock:
            for raw in players:
                canon = resolve(raw or "").strip() or (raw or "").strip()
                key = canon.lower()
                if not key or key in seen:
                    continue
                seen.add(key)
                entry = self._players.get(key)
                if entry is None:
                    continue
                line = self._format_entry(entry)
                if line:
                    lines.append(line)
                    if len(lines) >= max_players:
                        break
        if not lines:
            return ""
        return "[ДОСЬЕ ИГРОКОВ НА СЕРВЕРЕ]\n" + "\n".join(lines)

    def summary(self, limit: int = 6) -> list[dict[str, Any]]:
        with self._lock:
            ordered = sorted(
                self._players.values(),
                key=lambda e: (
                    int(e.get("deaths", 0)) + int(e.get("reports_received", 0)) + int(e.get("cables_melted", 0)),
                    float(e.get("last_seen_ts", 0.0)),
                ),
                reverse=True,
            )
            return [
                {
                    "name": e["name"],
                    "deaths": e["deaths"],
                    "reports_received": e["reports_received"],
                    "reports_sent": e["reports_sent"],
                    "cables_melted": e["cables_melted"],
                    "gear_exploded": e["gear_exploded"],
                    "quest_milestones": e["quest_milestones"],
                    "last_mishap": e["last_mishap"],
                }
                for e in ordered[:limit]
            ]
