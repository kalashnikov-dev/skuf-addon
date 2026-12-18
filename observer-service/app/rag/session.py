"""Короткая session memory (кольцевой буфер) + запись в единый SQLite memory.db."""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Deque

from app.rag.facts import GLOBAL_SCOPE, normalize_scope
from app.rag.settings import RagSettings, get_rag_settings
from app.rag.sqlite_store import SqliteMemoryStore

logger = logging.getLogger("observer.rag.session")


@dataclass(frozen=True)
class MemoryTurn:
    role: str  # player | observer | event
    text: str
    player: str | None = None
    event_type: str | None = None
    ts: float = 0.0
    scope: str = GLOBAL_SCOPE


class SessionMemory:
    def __init__(
        self,
        store: SqliteMemoryStore | None = None,
        settings: RagSettings | None = None,
        persist_path: Path | str | None = None,
        on_vector_write: Callable[[int, str, str], None] | None = None,
    ) -> None:
        self.settings = settings or get_rag_settings()
        self.persist_path = Path(persist_path) if persist_path else None
        self._owns_db = False
        if store is not None:
            self.store: SqliteMemoryStore | None = store
        elif self.persist_path is not None:
            if self.persist_path.suffix == ".db":
                db_path = self.persist_path
            elif self.persist_path.name == "history.json":
                db_path = self.persist_path.with_name("memory.db")
            else:
                db_path = self.persist_path.with_suffix(".db")
            self.store = SqliteMemoryStore(db_path, vec_enabled=False)
            self._owns_db = True
        else:
            self.store = None
        self._on_vector_write = on_vector_write
        self._maxlen = max(4, self.settings.session_recent * 2)
        self._by_scope: dict[str, Deque[MemoryTurn]] = {}
        self._lock = threading.Lock()
        if self.store is not None:
            self._load()

    def close(self) -> None:
        if self._owns_db and self.store is not None:
            self.store.close()

    def _deque_for_locked(self, scope: str) -> Deque[MemoryTurn]:
        norm = normalize_scope(scope)
        dq = self._by_scope.get(norm)
        if dq is None:
            dq = deque(maxlen=self._maxlen)
            self._by_scope[norm] = dq
        return dq

    def _load(self) -> None:
        if self.store is None:
            return
        if self.persist_path is not None and self.persist_path.suffix == ".json" and self.persist_path.exists():
            try:
                self.store.migrate_legacy_json(
                    facts_json=None,
                    history_json=self.persist_path,
                    norm_fn=lambda s: s.strip().lower(),
                    scope_fn=normalize_scope,
                )
            except Exception:
                logger.exception("Failed to migrate legacy history JSON %s", self.persist_path)
        rows = self.store.recent_history(limit=max(self._maxlen * 4, 64), scope=None)
        for row in rows:
            sc = normalize_scope(row.get("scope"))
            turn = MemoryTurn(
                role=str(row.get("role") or ""),
                text=str(row.get("text") or ""),
                player=row.get("player"),
                event_type=row.get("event_type"),
                ts=float(row.get("ts") or 0.0),
                scope=sc,
            )
            self._deque_for_locked(sc).append(turn)
        logger.info("Loaded %s history turns from %s", len(rows), self.store.db_path)

    def add(
        self,
        role: str,
        text: str,
        *,
        player: str | None = None,
        event_type: str | None = None,
        persist_vector: bool = True,
        scope: str = GLOBAL_SCOPE,
    ) -> int:
        text = (text or "").strip()
        if not text:
            return 0
        resolved_scope = normalize_scope(scope)
        now = time.time()
        turn = MemoryTurn(
            role=role,
            text=text,
            player=player,
            event_type=event_type,
            ts=now,
            scope=resolved_scope,
        )
        turn_id = 0
        with self._lock:
            self._deque_for_locked(resolved_scope).append(turn)
            if self.store is not None:
                try:
                    turn_id = self.store.add_history(
                        role=role,
                        text=text,
                        player=player,
                        event_type=event_type,
                        ts=now,
                        scope=resolved_scope,
                    )
                except Exception:
                    logger.exception("Failed to persist history to %s", self.store.db_path)

        if (
            persist_vector
            and turn_id
            and self._on_vector_write is not None
        ):
            try:
                self._on_vector_write(turn_id, text[:2000], resolved_scope)
            except Exception:
                logger.exception("Failed to schedule history vector write")
        return turn_id

    def recent(self, n: int | None = None, *, scope: str | None = GLOBAL_SCOPE) -> list[MemoryTurn]:
        limit = n if n is not None else self.settings.session_recent
        with self._lock:
            if scope is None:
                items = [t for dq in self._by_scope.values() for t in dq]
                items.sort(key=lambda t: t.ts)
            else:
                norm = normalize_scope(scope)
                items = list(self._by_scope.get(norm, ()))
        return items[-limit:]

    def recent_observer_lines(self, n: int = 5, *, scope: str = GLOBAL_SCOPE) -> list[str]:
        lines = [t.text for t in self.recent(scope=scope) if t.role == "observer"]
        return lines[-n:]

    def as_prompt_block(self, *, scope: str = GLOBAL_SCOPE) -> str:
        resolved = normalize_scope(scope)
        if resolved == GLOBAL_SCOPE:
            turns = self.recent(scope=GLOBAL_SCOPE)
            if not turns:
                return ""
            lines = ["Недавний контекст сессии (не повторяй свои старые формулировки):"]
            for t in turns:
                who = "Бог А" if t.role == "observer" else (t.player or t.role)
                prefix = f"[{t.event_type}] " if t.event_type else ""
                lines.append(f"- {who}: {prefix}{t.text}")
            return "\n".join(lines)

        global_tail = self.recent(4, scope=GLOBAL_SCOPE)
        private_turns = self.recent(scope=resolved)
        sections: list[str] = []
        if global_tail:
            g_lines = ["Недавний общий контекст сервера:"]
            for t in global_tail:
                who = "Бог А" if t.role == "observer" else (t.player or t.role)
                prefix = f"[{t.event_type}] " if t.event_type else ""
                g_lines.append(f"- {who}: {prefix}{t.text}")
            sections.append("\n".join(g_lines))
        if private_turns:
            p_lines = ["Недавняя личка (не повторяй свои формулировки, остальные игроки это не видят):"]
            for t in private_turns:
                who = "Бог А" if t.role == "observer" else (t.player or t.role)
                p_lines.append(f"- [ЛС] {who}: {t.text}")
            sections.append("\n".join(p_lines))
        return "\n\n".join(sections)
