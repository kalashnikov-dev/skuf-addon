"""Sleep-time memory consolidation (Dreaming) with soft invalidation and rollback diffs.

Responsibilities:
1. Deterministic pass (0 LLM calls): promote active T2 facts with confirmations >= min_confirmations -> T1.
2. Optional LLM contradiction pass (via DREAM_ROUTES): detect strictly superseded/contradicted older T1 facts
   and softly close them with invalid_at (never hard-deletes).
3. Snapshot diff persisted to MEMORY_DIR/dream_history/<dream_id>.json for full rollback via rollback(dream_id).
4. IdleDreamDaemon: background asyncio loop that runs ONLY after idle period (0 RPM impact during active play).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from app.rag.facts import FactStore
from app.security import strip_think_and_html

logger = logging.getLogger("observer.rag.dream")

_DREAM_CONTRADICTION_SYSTEM = (
    "Ты — ночной консолидатор памяти (Dreaming) для ИИ-наблюдателя.\n"
    "Тебе передан список активных T1-фактов с их временными метками (ts).\n"
    "Найди ТОЛЬКО явные противоречия, где БОЛЕЕ НОВЫЙ факт напрямую опровергает или "
    "делает устаревшим БОЛЕЕ СТАРЫЙ факт (например, человек сменил работу/город/игру).\n"
    "НЕ трогай шутки/мемы и НЕ объединяй разные факты без явного противоречия.\n"
    'Верни строго JSON: {"invalidate": [{"text": "точный текст старого факта", "reason": "кратко почему устарел"}]}\n'
    'Если противоречий нет — верни {"invalidate": []}.'
)


@dataclass
class DreamReport:
    dream_id: str
    dry_run: bool
    promoted: list[str] = field(default_factory=list)
    invalidated: list[dict[str, str]] = field(default_factory=list)
    t1_after: int = 0
    t2_after: int = 0
    used_llm: bool = False
    ts: float = 0.0


class DreamEngine:
    """Consolidates T2 -> T1 and softly invalidates contradicted T1 facts with rollback support."""

    def __init__(
        self,
        fact_store: FactStore,
        history_dir: Path,
        *,
        router: Any = None,
    ) -> None:
        self.facts = fact_store
        self.history_dir = Path(history_dir)
        self.router = router

    def _find_contradictions_llm(self) -> list[dict[str, str]]:
        if self.router is None or not getattr(self.router, "ready", False):
            return []
        t1 = self.facts.by_tier("T1")
        if len(t1) < 2:
            return []
        payload = [
            {"text": f.text, "tag": f.tag, "ts": int(f.ts), "player": f.source_player}
            for f in t1[-60:]
        ]
        try:
            res = self.router.complete(
                [
                    {"role": "system", "content": _DREAM_CONTRADICTION_SYSTEM},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
                ],
                temperature=0.0,
                max_tokens=800,
                reasoning_effort="low",
                response_format={"type": "json_object"},
            )
            cleaned = strip_think_and_html(res.content)
            m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
            if not m:
                return []
            parsed = json.loads(m.group(0))
            items = parsed.get("invalidate") or []
            out: list[dict[str, str]] = []
            for it in items:
                if isinstance(it, dict) and str(it.get("text") or "").strip():
                    out.append(
                        {
                            "text": str(it["text"]).strip(),
                            "reason": str(it.get("reason") or "superseded").strip(),
                        }
                    )
            return out
        except Exception:
            logger.exception("Dream LLM contradiction check failed — deterministic pass still applied")
            return []

    def run(
        self,
        *,
        dry_run: bool = False,
        min_confirmations: int = 2,
        use_llm: bool = True,
    ) -> DreamReport:
        now = time.time()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        dream_id = f"dream_{stamp}_{secrets.token_hex(3)}"

        pre_snapshot = self.facts.snapshot()
        candidates = [
            f.text
            for f in self.facts.by_tier("T2")
            if f.confirmations >= max(1, min_confirmations)
        ]
        contradictions = self._find_contradictions_llm() if (use_llm and self.router is not None) else []

        promoted: list[str] = []
        invalidated: list[dict[str, str]] = []

        if dry_run:
            return DreamReport(
                dream_id=dream_id,
                dry_run=True,
                promoted=candidates,
                invalidated=contradictions,
                t1_after=self.facts.count(tier="T1"),
                t2_after=self.facts.count(tier="T2"),
                used_llm=bool(use_llm and self.router is not None and getattr(self.router, "ready", False)),
                ts=now,
            )

        for text in candidates:
            if self.facts.promote(text):
                promoted.append(text)

        for item in contradictions:
            if self.facts.invalidate(item["text"], reason=item["reason"]):
                invalidated.append(item)

        report = DreamReport(
            dream_id=dream_id,
            dry_run=False,
            promoted=promoted,
            invalidated=invalidated,
            t1_after=self.facts.count(tier="T1"),
            t2_after=self.facts.count(tier="T2"),
            used_llm=bool(use_llm and self.router is not None and getattr(self.router, "ready", False)),
            ts=now,
        )

        # Persist rollback diff whenever something changed (or always for audit trail)
        if promoted or invalidated:
            self.history_dir.mkdir(parents=True, exist_ok=True)
            diff_file = self.history_dir / f"{dream_id}.json"
            diff_file.write_text(
                json.dumps(
                    {
                        "report": asdict(report),
                        "pre_snapshot": pre_snapshot,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            logger.info(
                "Dream %s completed: promoted=%s invalidated=%s (saved rollback diff)",
                dream_id,
                len(promoted),
                len(invalidated),
            )
        return report

    def rollback(self, dream_id: str) -> dict[str, Any]:
        """Restore FactStore state to the pre-dream snapshot saved for dream_id."""
        clean_id = re.sub(r"[^a-zA-Z0-9_-]", "", (dream_id or "").strip())
        if not clean_id:
            raise ValueError("Invalid dream_id")
        diff_file = self.history_dir / f"{clean_id}.json"
        if not diff_file.exists():
            raise FileNotFoundError(f"Dream snapshot not found: {clean_id}")
        data = json.loads(diff_file.read_text(encoding="utf-8"))
        snap = data.get("pre_snapshot")
        if not isinstance(snap, list):
            raise ValueError(f"Corrupted dream snapshot: {clean_id}")
        self.facts.restore_snapshot(snap)
        logger.info("Rolled back dream %s -> restored %s facts", clean_id, len(snap))
        return {
            "ok": True,
            "rolled_back": clean_id,
            "restored_total": len(snap),
            "t1_count": self.facts.count(tier="T1"),
            "t2_count": self.facts.count(tier="T2"),
        }

    def list_history(self, limit: int = 10) -> list[str]:
        if not self.history_dir.exists():
            return []
        files = sorted(self.history_dir.glob("dream_*.json"), reverse=True)
        return [f.stem for f in files[:limit]]


class IdleDreamDaemon:
    """Async background daemon triggering DreamEngine only during server idle windows."""

    def __init__(
        self,
        engine_fn: Callable[[], DreamEngine | None],
        last_activity_fn: Callable[[], float],
        *,
        idle_minutes: float = 60.0,
        min_interval_hours: float = 6.0,
        poll_seconds: float = 120.0,
    ) -> None:
        self._engine_fn = engine_fn
        self._last_activity_fn = last_activity_fn
        self.idle_sec = max(60.0, idle_minutes * 60.0)
        self.min_interval_sec = max(300.0, min_interval_hours * 3600.0)
        self.poll_sec = max(10.0, poll_seconds)
        self._last_dream_ts: float = 0.0
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop.clear()
            self._task = asyncio.create_task(self._loop(), name="skuf-idle-dream-daemon")
            logger.info(
                "IdleDreamDaemon started (idle=%sm, min_interval=%sh)",
                round(self.idle_sec / 60.0, 1),
                round(self.min_interval_sec / 3600.0, 1),
            )

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.poll_sec)
                break
            except asyncio.TimeoutError:
                pass
            now = time.time()
            last_act = self._last_activity_fn()
            if last_act <= 0 or (now - last_act) < self.idle_sec:
                continue
            if self._last_dream_ts > 0 and (now - self._last_dream_ts) < self.min_interval_sec:
                continue
            engine = self._engine_fn()
            if engine is None:
                continue
            try:
                report = await asyncio.to_thread(engine.run, dry_run=False)
                self._last_dream_ts = now
                logger.info(
                    "IdleDreamDaemon tick: id=%s promoted=%s invalidated=%s",
                    report.dream_id,
                    len(report.promoted),
                    len(report.invalidated),
                )
            except Exception:
                logger.exception("IdleDreamDaemon failed")
