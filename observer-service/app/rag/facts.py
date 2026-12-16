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

from app.security import check_memory_write_safety

logger = logging.getLogger("observer.rag.facts")

GLOBAL_SCOPE = "global"


def normalize_scope(scope: str | None) -> str:
    s = (scope or "").strip().lower()
    if not s or s == GLOBAL_SCOPE:
        return GLOBAL_SCOPE
    if s.startswith("private:"):
        tail = s.split(":", 1)[1].strip()
        return f"private:{tail}" if tail else GLOBAL_SCOPE
    return s


def private_scope(player: str) -> str:
    p = (player or "").strip().lower()
    return f"private:{p}" if p else GLOBAL_SCOPE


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
    scope: str = GLOBAL_SCOPE


def _normalize(text: str) -> str:
    """Ключ для дедупа: нижний регистр, схлопнутые пробелы, без пунктуации по краям."""
    t = (text or "").strip().lower()
    t = re.sub(r"\s+", " ", t)
    return t.strip(" \t\n.,!?:;\"'«»()-")


_RU_STOPWORDS = frozenset(
    {
        "в", "во", "на", "и", "а", "но", "у", "к", "ко", "по", "с", "со",
        "за", "из", "от", "до", "о", "об", "для", "про", "при", "над", "под",
        "не", "ни", "да", "ну", "что", "это", "как", "так", "уже", "все", "всё",
        "там", "тут", "где", "его", "ее", "её", "их", "наш", "наша", "наши",
        "мы", "вы", "он", "она", "они", "компания", "игрок", "игроки",
        "сервер", "сервере",
    }
)

_RU_ENDINGS_RE = re.compile(
    r"(?:иями|ями|ами|ого|его|ому|ему|ыми|ими|ость|иях|ах|ях|ой|ей|ий|ый|ая|яя|ое|ее|ые|ие|ом|ем|ам|ям|ов|ев|у|ю|а|я|е|и|ы|о)$"
)
_TOKEN_EXTRACT_RE = re.compile(r"-?\d+|[a-zA-Zа-яА-ЯёЁ]{2,}")
_NUMBER_EXTRACT_RE = re.compile(r"(?<![a-zA-Zа-яА-ЯёЁ])-?\d+(?!\w)")


def _stem_token(tok: str) -> str:
    t = tok.lower().replace("ё", "е")
    if re.fullmatch(r"-?\d+", t):
        return t
    if len(t) <= 3:
        return t
    stripped = _RU_ENDINGS_RE.sub("", t)
    if len(stripped) >= 3:
        t = stripped
    if len(t) >= 6:
        return t[:5]
    return t[:6]


def _content_stems(text: str) -> set[str]:
    tokens = _TOKEN_EXTRACT_RE.findall((text or "").lower())
    stems: set[str] = set()
    for tok in tokens:
        norm = tok.replace("ё", "е")
        if norm in _RU_STOPWORDS:
            continue
        stems.add(_stem_token(norm))
    return stems


def _extract_numbers(text: str) -> set[str]:
    return set(_NUMBER_EXTRACT_RE.findall(text or ""))


def _is_near_duplicate_t2(text_a: str, text_b: str) -> bool:
    nums_a = _extract_numbers(text_a)
    nums_b = _extract_numbers(text_b)
    if nums_a and nums_b and nums_a != nums_b:
        return False
    sa = _content_stems(text_a)
    sb = _content_stems(text_b)
    if not sa or not sb:
        return False
    inter = len(sa & sb)
    if inter < 3:
        return False
    overlap = inter / min(len(sa), len(sb))
    jaccard = inter / len(sa | sb)
    return overlap >= 0.70 or jaccard >= 0.55


class FactStore:
    """Список фактов T1/T2 в JSON-файле с дедупом, мягким устареванием и атомарной записью."""

    def __init__(self, path: Path, store=None, settings=None) -> None:
        self.path = Path(path)
        self.store = store          # опциональный QdrantStore для дублирования вектором
        self.settings = settings
        self._facts: list[Fact] = []
        self._by_key: dict[tuple[str, str], Fact] = {}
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
            fact.scope = normalize_scope(fact.scope)
            if not fact.valid_at and fact.ts:
                fact.valid_at = fact.ts
            key = _normalize(fact.text)
            scoped_key = (fact.scope, key)
            if key and scoped_key not in self._by_key:
                self._facts.append(fact)
                self._by_key[scoped_key] = fact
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
        scope: str = GLOBAL_SCOPE,
    ) -> bool:
        """Добавить факт (или инкрементировать confirmations у существующего T2).

        Возвращает True, если добавлен новый факт (не дубль и не T0-инъекция).
        """
        text = (text or "").strip()
        if not text:
            return False
        safe, reason = check_memory_write_safety(text)
        if not safe:
            logger.warning("Blocked %s attempt in FactStore.remember: %s", reason, text[:80])
            return False
        key = _normalize(text)
        if not key:
            return False

        resolved_scope = normalize_scope(scope)
        scoped_key = (resolved_scope, key)
        resolved_tier = tier or ("T2" if origin == "auto" else "T1")
        if resolved_tier not in {"T1", "T2"}:
            resolved_tier = "T2"

        now = time.time()
        with self._lock:
            existing = self._by_key.get(scoped_key)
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

            if resolved_tier == "T2":
                match = next(
                    (
                        f for f in self._facts
                        if f.invalid_at is None
                        and f.tier == "T2"
                        and normalize_scope(f.scope) == resolved_scope
                        and _is_near_duplicate_t2(text, f.text)
                    ),
                    None,
                )
                if match is not None:
                    match.confirmations += 1
                    match.ts = now
                    try:
                        self._flush()
                    except Exception:
                        logger.exception("Failed to flush near-dup confirmation count to %s", self.path)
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
                scope=resolved_scope,
            )
            self._facts.append(fact)
            self._by_key[scoped_key] = fact
            try:
                self._flush()
            except Exception:
                logger.exception("Failed to persist fact to %s", self.path)

        # Опционально — вектор в Qdrant ТОЛЬКО для global подтверждённых T1 (приватные в Qdrant не уходят)
        if self.store is not None and resolved_tier == "T1" and resolved_scope == GLOBAL_SCOPE:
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

    def promote(self, text_or_key: str, *, scope: str = GLOBAL_SCOPE) -> bool:
        """Перевести активный T2-факт в T1."""
        key = _normalize(text_or_key)
        scoped_key = (normalize_scope(scope), key)
        with self._lock:
            fact = self._by_key.get(scoped_key)
            if fact is None or fact.invalid_at is not None or fact.tier == "T1":
                return False
            fact.tier = "T1"
            fact.valid_at = time.time()
            self._flush()
            return True

    def invalidate(self, text_or_key: str, *, reason: str = "superseded", scope: str = GLOBAL_SCOPE) -> bool:
        """Мягкое устаревание факта (ставит invalid_at, ничего не удаляя физически)."""
        key = _normalize(text_or_key)
        scoped_key = (normalize_scope(scope), key)
        with self._lock:
            fact = self._by_key.get(scoped_key)
            if fact is None or fact.invalid_at is not None:
                return False
            fact.invalid_at = time.time()
            fact.invalidation_reason = reason
            self._flush()
            return True

    def merge_t2_cluster(
        self,
        source_texts: list[str],
        canonical: str,
        *,
        tag: str = "Факт",
        subject: str | None = None,
        promote_if_at_least: int | None = None,
        scope: str = GLOBAL_SCOPE,
    ) -> tuple[bool, bool]:
        """Слить >=2 активных T2-факта в один каноничный (строго внутри одного scope)."""
        canon_clean = (canonical or "").strip()
        if not canon_clean or not check_memory_write_safety(canon_clean)[0]:
            return False, False
        canon_key = _normalize(canon_clean)
        if not canon_key:
            return False, False

        resolved_scope = normalize_scope(scope)
        scoped_canon = (resolved_scope, canon_key)

        with self._lock:
            matched: list[Fact] = []
            seen_keys: set[str] = set()
            for src in source_texts:
                sk = _normalize(src)
                if not sk or sk in seen_keys:
                    continue
                fact = self._by_key.get((resolved_scope, sk))
                if fact is not None and fact.invalid_at is None and fact.tier == "T2":
                    matched.append(fact)
                    seen_keys.add(sk)

            if len(matched) < 2:
                return False, False

            total_conf = sum(f.confirmations for f in matched)
            now = time.time()
            should_promote = promote_if_at_least is not None and total_conf >= max(1, promote_if_at_least)

            kept = next((f for f in matched if _normalize(f.text) == canon_key), None)
            if kept is not None:
                for f in matched:
                    if f is not kept:
                        f.invalid_at = now
                        f.invalidation_reason = "merged_into_dream"
                kept.confirmations = total_conf
                kept.ts = now
                if should_promote:
                    kept.tier = "T1"
                    kept.valid_at = now
            else:
                for f in matched:
                    f.invalid_at = now
                    f.invalidation_reason = "merged_into_dream"
                existing_canon = self._by_key.get(scoped_canon)
                if existing_canon is not None and existing_canon.invalid_at is None:
                    existing_canon.confirmations += total_conf
                    existing_canon.ts = now
                    if should_promote and existing_canon.tier == "T2":
                        existing_canon.tier = "T1"
                        existing_canon.valid_at = now
                else:
                    new_fact = Fact(
                        text=canon_clean,
                        origin="dream",
                        subject=subject or next((f.subject for f in matched if f.subject), None),
                        source_player=matched[-1].source_player,
                        ts=now,
                        tier="T1" if should_promote else "T2",
                        tag=tag or matched[0].tag,
                        confirmations=total_conf,
                        valid_at=now,
                        invalid_at=None,
                        scope=resolved_scope,
                    )
                    self._facts.append(new_fact)
                    self._by_key[scoped_canon] = new_fact

            self._flush()
            return True, should_promote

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
                fact.scope = normalize_scope(fact.scope)
                key = _normalize(fact.text)
                if key:
                    self._facts.append(fact)
                    self._by_key[(fact.scope, key)] = fact
            self._flush()

    def all(self, *, include_invalidated: bool = False, scope: str | None = None) -> list[Fact]:
        norm_scope = normalize_scope(scope) if scope is not None else None
        with self._lock:
            items = self._facts if include_invalidated else [f for f in self._facts if f.invalid_at is None]
            if norm_scope is not None:
                items = [f for f in items if normalize_scope(f.scope) == norm_scope]
            return list(items)

    def by_tier(self, tier: str, *, scope: str | None = None) -> list[Fact]:
        norm_scope = normalize_scope(scope) if scope is not None else None
        with self._lock:
            items = [f for f in self._facts if f.invalid_at is None and f.tier == tier]
            if norm_scope is not None:
                items = [f for f in items if normalize_scope(f.scope) == norm_scope]
            return items

    def count(self, *, tier: str | None = None, include_invalidated: bool = False, scope: str | None = None) -> int:
        norm_scope = normalize_scope(scope) if scope is not None else None
        with self._lock:
            items = self._facts if include_invalidated else [f for f in self._facts if f.invalid_at is None]
            if tier is not None:
                items = [f for f in items if f.tier == tier]
            if norm_scope is not None:
                items = [f for f in items if normalize_scope(f.scope) == norm_scope]
            return len(items)

    def as_prompt_block(
        self,
        query: str | None = None,
        limit: int | None = None,
        *,
        allowed_scopes: set[str] | None = None,
    ) -> str:
        """Компактный блок активных T1-фактов для инъекции в контекст (strict scope filter)."""
        allowed = {normalize_scope(s) for s in allowed_scopes} if allowed_scopes is not None else {GLOBAL_SCOPE}
        facts = [f for f in self.by_tier("T1") if normalize_scope(f.scope) in allowed]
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
            priv = "[личное] " if normalize_scope(f.scope) != GLOBAL_SCOPE else ""
            tag = f"[{f.tag}] " if f.tag and f.tag != "Факт" else ""
            lines.append(f"- {priv}{tag}{f.text}{who}")
        return "\n".join(lines)
