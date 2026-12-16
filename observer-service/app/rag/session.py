"""Короткая session memory (кольцевой буфер) + запись в Qdrant."""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Deque

from app.rag.embeddings import embed_query
from app.rag.facts import GLOBAL_SCOPE, normalize_scope
from app.rag.settings import RagSettings, get_rag_settings
from app.rag.store import QdrantStore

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
        store: QdrantStore | None = None,
        settings: RagSettings | None = None,
        persist_path: Path | str | None = None,
    ) -> None:
        self.settings = settings or get_rag_settings()
        self.store = store
        self.persist_path = Path(persist_path) if persist_path else None
        self._maxlen = max(4, self.settings.session_recent * 2)
        self._by_scope: dict[str, Deque[MemoryTurn]] = {}
        self._lock = threading.Lock()
        if self.persist_path:
            self._load()

    def _deque_for_locked(self, scope: str) -> Deque[MemoryTurn]:
        norm = normalize_scope(scope)
        dq = self._by_scope.get(norm)
        if dq is None:
            dq = deque(maxlen=self._maxlen)
            self._by_scope[norm] = dq
        return dq

    def _load(self) -> None:
        if not self.persist_path or not self.persist_path.exists():
            return
        try:
            raw = json.loads(self.persist_path.read_text(encoding="utf-8"))
        except Exception:
            logger.exception("Failed to read history file %s — starting empty", self.persist_path)
            return
        valid_fields = set(MemoryTurn.__dataclass_fields__)
        total = 0
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict):
                continue
            filtered = {k: v for k, v in item.items() if k in valid_fields}
            try:
                turn = MemoryTurn(**filtered)
            except TypeError:
                continue
            sc = normalize_scope(turn.scope)
            if sc != turn.scope:
                turn = MemoryTurn(
                    role=turn.role,
                    text=turn.text,
                    player=turn.player,
                    event_type=turn.event_type,
                    ts=turn.ts,
                    scope=sc,
                )
            self._deque_for_locked(sc).append(turn)
            total += 1
        logger.info("Loaded %s history turns from %s", total, self.persist_path)

    def _flush(self) -> None:
        """Атомарная запись окна истории всех скоупов (только под self._lock)."""
        if not self.persist_path:
            return
        self.persist_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.persist_path.with_suffix(self.persist_path.suffix + ".tmp")
        all_turns = [t for dq in self._by_scope.values() for t in dq]
        all_turns.sort(key=lambda t: t.ts)
        data = [asdict(t) for t in all_turns]
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.persist_path)

    def add(
        self,
        role: str,
        text: str,
        *,
        player: str | None = None,
        event_type: str | None = None,
        persist_vector: bool = True,
        scope: str = GLOBAL_SCOPE,
    ) -> None:
        text = (text or "").strip()
        if not text:
            return
        resolved_scope = normalize_scope(scope)
        turn = MemoryTurn(
            role=role,
            text=text,
            player=player,
            event_type=event_type,
            ts=time.time(),
            scope=resolved_scope,
        )
        with self._lock:
            self._deque_for_locked(resolved_scope).append(turn)
            if self.persist_path:
                try:
                    self._flush()
                except Exception:
                    logger.exception("Failed to persist history to %s", self.persist_path)

        # Private DM turns must NEVER be pushed into the shared Qdrant collection
        if persist_vector and resolved_scope == GLOBAL_SCOPE and self.store is not None:
            try:
                vector = embed_query(text[:2000])
                self.store.upsert_memory(
                    text=text[:2000],
                    vector=vector,
                    role=role,
                    player=player,
                    event_type=event_type,
                )
            except Exception:
                logger.exception("Failed to persist memory turn to Qdrant")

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
