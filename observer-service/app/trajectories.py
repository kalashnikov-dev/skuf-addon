"""Append-only trajectory & human rating logger (KTO/DPO/ORPO dataset capture)."""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger("observer.trajectories")

VALID_RATINGS = {"good", "bad"}


class TrajectoryLogger:
    """Thread-safe JSONL logger for Bog A turns and explicit ratings."""

    def __init__(self, memory_dir: Path) -> None:
        self.memory_dir = Path(memory_dir)
        self.trajectories_path = self.memory_dir / "trajectories.jsonl"
        self.ratings_path = self.memory_dir / "ratings.jsonl"
        self._lock = threading.Lock()
        self.last_reply_id: str | None = None

    def _append(self, path: Path, record: dict[str, Any]) -> None:
        with self._lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def log_turn(
        self,
        *,
        events_text: str,
        reply: str | None,
        model_used: str | None,
        stage: str,
        latency_ms: int,
        players: list[str] | None = None,
        lorebook_entities: list[str] | None = None,
        reticl_hits: int = 0,
        temperature: float | None = None,
        reply_id: str | None = None,
        scope: str = "global",
    ) -> str:
        rid = reply_id or uuid.uuid4().hex[:12]
        record = {
            "reply_id": rid,
            "ts": time.time(),
            "iso": datetime.now(timezone.utc).isoformat(),
            "scope": scope,
            "players": players or [],
            "events_text": events_text[:1500],
            "reply": reply,
            "model_used": model_used,
            "stage": stage,
            "latency_ms": latency_ms,
            "lorebook_entities": lorebook_entities or [],
            "reticl_hits": reticl_hits,
            "temperature": temperature,
        }
        try:
            self._append(self.trajectories_path, record)
            if reply and str(reply).strip():
                self.last_reply_id = rid
        except Exception:
            logger.exception("Failed to append trajectory record")
        return rid

    def rate_reply(
        self,
        reply_id: str,
        rating: str,
        *,
        ideal_rewrite: str | None = None,
        note: str | None = None,
        rated_by: str | None = None,
    ) -> dict[str, Any]:
        rid = (reply_id or "").strip()
        if rid.lower() in {"", "latest", "last"}:
            rid = (self.last_reply_id or "").strip()
        rate = (rating or "").strip().lower()
        if not rid:
            raise ValueError("reply_id is required (no recent Bog A reply yet)")
        if rate not in VALID_RATINGS:
            raise ValueError(f"rating must be one of {sorted(VALID_RATINGS)}")
        record = {
            "reply_id": rid,
            "rating": rate,
            "ideal_rewrite": (ideal_rewrite or "").strip() or None,
            "note": (note or "").strip() or None,
            "rated_by": (rated_by or "").strip() or None,
            "ts": time.time(),
            "iso": datetime.now(timezone.utc).isoformat(),
        }
        self._append(self.ratings_path, record)
        return record
