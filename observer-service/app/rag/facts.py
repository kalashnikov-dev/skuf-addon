"""Файловое хранилище фактов Бога А (T1/T2 память с защитой T0, подтверждениями и мягким invalid_at).

Уровни памяти:
- T0: неизменяемый SOUL.md (запись из чата запрещена через is_t0_injection).
- T1: подтверждённые durable-факты (явная команда «запомни» или промоут из Dreaming).
- T2: Defer-кандидаты из авто-экстракции (ждут >=2 подтверждений в Dreaming).
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from app.security import is_t0_injection

logger = logging.getLogger("observer.rag.facts")


@dataclass
class Fact:
    text: str
    origin: str = "explicit"       # explicit («запомни») | auto (CORE) | dream
    subject: str | None = None
    source_player: str | None = None
    ts: float = 0.0
    tier: str = "T1"               # T1 (confirmed) | T2 (deferred candidate)
    tag: str = "Факт"              # Факт | Мем | Гипербола | Спорно
    confirmations: int = 1
    valid_at: float = 0.0
    invalid_at: float | None = None
    invalidation_reason: str | None = None


def _normalize(text: str) -> str:
    """Ключ для дедупа: нижний регистр, схлопнутые пробелы, без пунктуации по краям."""
    t = (text or "").strip().lower()
    t = re.sub(r"\s+", " ", t)
    return t.strip(" \t\n.,!?:;\"'«»()-")


class FactStore:
    """Список фактов T1/T2 в JSON-файле с дедупом, мягким устареванием и атомарной записью."""

    def __init__(self, path: Path, store=None, settings=None) -> None:
        self.path = Path(path)
        self.store = store          # опциональный QdrantStore для дублирования вектором
        self.settings = settings
        self._facts: list[Fact] = []
        self._by_key: dict[str, Fact] = {}
        self._lock = threading.Lock()
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            logger.exception("Failed to read facts file %s — starting empty", self.path)
            return
        valid_fields = set(Fact.__dataclass_fields__)
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict):
                continue
            filtered = {k: v for k, v in item.items() if k in valid_fields}
            try:
                fact = Fact(**filtered)
            except TypeError:
                continue
            if not fact.valid_at and fact.ts:
                fact.valid_at = fact.ts
            key = _normalize(fact.text)
            if key and key not in self._by_key:
                self._facts.append(fact)
                self._by_key[key] = fact
        logger.info("Loaded %s facts from %s", len(self._facts), self.path)

    def _flush(self) -> None:
        """Атомарная запись всего списка (через временный файл + os.replace)."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        data = [asdict(f) for f in self._facts]
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def remember(
        self,
        text: str,
        *,
        origin: str = "explicit",
        subject: str | None = None,
        player: str | None = None,
        tier: str | None = None,
        tag: str = "Факт",
    ) -> bool:
        """Добавить факт (или инкрементировать confirmations у существующего T2).

        Возвращает True, если добавлен новый факт (не дубль и не T0-инъекция).
        """
        text = (text or "").strip()
        if not text:
            return False
        if is_t0_injection(text):
            logger.warning("Blocked T0 injection attempt in FactStore.remember: %s", text[:80])
            return False
        key = _normalize(text)
        if not key:
            return False

        resolved_tier = tier or ("T2" if origin == "auto" else "T1")
        if resolved_tier not in {"T1", "T2"}:
            resolved_tier = "T2"

        now = time.time()
        with self._lock:
            existing = self._by_key.get(key)
            if existing is not None:
                # Если существующий T2-факт повторно подтверждён — увеличиваем confirmations
                if existing.invalid_at is None:
                    existing.confirmations += 1
                    if resolved_tier == "T1" and existing.tier == "T2":
                        existing.tier = "T1"
                        existing.origin = origin
                    try:
                        self._flush()
                    except Exception:
                        logger.exception("Failed to flush updated confirmation count to %s", self.path)
                return False

            fact = Fact(
                text=text,
                origin=origin,
                subject=subject,
                source_player=player,
                ts=now,
                tier=resolved_tier,
                tag=tag or "Факт",
                confirmations=1,
                valid_at=now,
                invalid_at=None,
            )
            self._facts.append(fact)
            self._by_key[key] = fact
            try:
                self._flush()
            except Exception:
                logger.exception("Failed to persist fact to %s", self.path)

        # Опционально — вектор в Qdrant для подтверждённых T1 (best-effort)
        if self.store is not None and resolved_tier == "T1":
            try:
                from app.rag.embeddings import embed_query

                vector = embed_query(text[:2000])
                self.store.upsert_memory(
                    text=text[:2000],
                    vector=vector,
                    role="fact",
                    player=player,
                    event_type=origin,
                )
            except Exception:
                logger.exception("Failed to upsert fact vector to Qdrant")
        return True

    def promote(self, text_or_key: str) -> bool:
        """Перевести активный T2-факт в T1."""
        key = _normalize(text_or_key)
        with self._lock:
            fact = self._by_key.get(key)
            if fact is None or fact.invalid_at is not None or fact.tier == "T1":
                return False
            fact.tier = "T1"
            fact.valid_at = time.time()
            self._flush()
            return True

    def invalidate(self, text_or_key: str, *, reason: str = "superseded") -> bool:
        """Мягкое устаревание факта (ставит invalid_at, ничего не удаляя физически)."""
        key = _normalize(text_or_key)
        with self._lock:
            fact = self._by_key.get(key)
            if fact is None or fact.invalid_at is not None:
                return False
            fact.invalid_at = time.time()
            fact.invalidation_reason = reason
            self._flush()
            return True

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return [asdict(f) for f in self._facts]

    def restore_snapshot(self, snap: list[dict[str, Any]]) -> None:
        valid_fields = set(Fact.__dataclass_fields__)
        with self._lock:
            self._facts = []
            self._by_key = {}
            for item in snap:
                if not isinstance(item, dict):
                    continue
                filtered = {k: v for k, v in item.items() if k in valid_fields}
                fact = Fact(**filtered)
                key = _normalize(fact.text)
                if key:
                    self._facts.append(fact)
                    self._by_key[key] = fact
            self._flush()

    def all(self, *, include_invalidated: bool = False) -> list[Fact]:
        with self._lock:
            if include_invalidated:
                return list(self._facts)
            return [f for f in self._facts if f.invalid_at is None]

    def by_tier(self, tier: str) -> list[Fact]:
        with self._lock:
            return [f for f in self._facts if f.invalid_at is None and f.tier == tier]

    def count(self, *, tier: str | None = None, include_invalidated: bool = False) -> int:
        with self._lock:
            items = self._facts if include_invalidated else [f for f in self._facts if f.invalid_at is None]
            if tier is not None:
                items = [f for f in items if f.tier == tier]
            return len(items)

    def as_prompt_block(self, query: str | None = None, limit: int | None = None) -> str:
        """Компактный блок активных T1-фактов для инъекции в контекст."""
        facts = self.by_tier("T1")
        if not facts:
            return ""
        if query:
            tokens = set(re.findall(r"\w+", query.lower()))
            stop_words = {"как", "что", "где", "кто", "или", "это", "ты", "бог", "чем", "мне", "его", "нам", "все", "тут"}
            keywords = {t for t in tokens if len(t) > 2 and t not in stop_words}
            if keywords:
                matched = [
                    f for f in facts
                    if any(k in f.text.lower() for k in keywords)
                    or (f.source_player and f.source_player.lower() in keywords)
                    or (f.subject and f.subject.lower() in keywords)
                ]
                facts = matched
            else:
                facts = []
        if not facts:
            return ""
        if limit is not None:
            facts = facts[-limit:]
        lines = ["Что ты уже знаешь (запомненные факты):"]
        for f in facts:
            who = f" (от {f.source_player})" if f.source_player else ""
            tag = f"[{f.tag}] " if f.tag and f.tag != "Факт" else ""
            lines.append(f"- {tag}{f.text}{who}")
        return "\n".join(lines)
