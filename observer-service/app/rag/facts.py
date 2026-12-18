"""Файловое хранилище фактов Бога А (T1/T2 память с защитой T0, подтверждениями и мягким invalid_at).

Уровни памяти:
- T0: неизменяемый SOUL.md (запись из чата запрещена через is_t0_injection).
- T1: подтверждённые durable-факты (явная команда «запомни» или промоут из Dreaming).
- T2: Defer-кандидаты из авто-экстракции (ждут >=2 подтверждений в Dreaming).
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from app.rag.sqlite_store import (
    RECALL_REINFORCE_COOLDOWN_SEC,
    SqliteMemoryStore,
    classify_fademem_state,
    compute_fademem_strength,
    is_direct_recall_query,
    reinforce_fademem_strength,
)
from app.security import check_memory_write_safety

logger = logging.getLogger("observer.rag.facts")

GLOBAL_SCOPE = "global"
_CYRILLIC_WORD_RE = re.compile(r"^[а-я]+$")


def _ru_stem(token: str) -> str:
    """Lightweight Russian suffix trimmer covering common case/plural inflections."""
    norm = (token or "").lower().replace("ё", "е")
    if not _CYRILLIC_WORD_RE.fullmatch(norm):
        return norm
    if len(norm) >= 6:
        return norm[:-2]
    if len(norm) >= 4:
        return norm[:-1]
    return norm


def _format_relative_age(ts: float, now: float | None = None) -> str:
    cur = time.time() if now is None else now
    age = max(0.0, cur - float(ts or 0.0))
    if age < 90.0:
        return "только что"
    if age < 3600.0:
        return f"{int(age // 60)} мин назад"
    if age < 172800.0:
        return f"{int(age // 3600)} ч назад"
    return f"{int(age // 86400)} дн назад"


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


_COORDS_RE = re.compile(
    r"(?:\bкоординат\w*\b|-?\d{2,}\s*[,;\s]\s*-?\d{2,})",
    re.IGNORECASE | re.UNICODE,
)
_FRIEND_ROLE_RE = re.compile(
    r"\b(?:друг\w*|кент\w*|сопарти\w*|тиммейт\w*|админ\w*|прозвищ\w*|кличк\w*|зовут|роль)\b",
    re.IGNORECASE | re.UNICODE,
)


def _is_protected_fact(origin: str, text: str, explicit_protected: bool | None) -> bool:
    if explicit_protected is not None:
        return bool(explicit_protected)
    if (origin or "").strip().lower() == "explicit":
        return True
    cleaned = (text or "").strip()
    return bool(_COORDS_RE.search(cleaned) or _FRIEND_ROLE_RE.search(cleaned))


def _parse_turn_ids(raw: Any) -> list[int]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            return []
    if not isinstance(raw, list):
        return []
    out: list[int] = []
    for item in raw:
        try:
            v = int(item)
            if v > 0 and v not in out:
                out.append(v)
        except (TypeError, ValueError):
            continue
    return out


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
    access_count: int = 0
    last_accessed_ts: float = 0.0
    importance: float = 0.6
    protected: bool = False
    strength: float = 1.0
    source_turn_ids: list[int] = field(default_factory=list)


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
    """SQLite-backed хранилище фактов T1/T2 с дедупом, мягким устареванием и scoped изоляцией."""

    def __init__(
        self,
        path: Path,
        store: SqliteMemoryStore | None = None,
        settings: Any = None,
        on_vector_write: Callable[[int, str, str], None] | None = None,
    ) -> None:
        self.path = Path(path)
        self._owns_db = store is None
        if store is not None:
            self.store = store
        else:
            if self.path.suffix == ".db":
                db_path = self.path
            elif self.path.name == "facts.json":
                db_path = self.path.with_name("memory.db")
            else:
                db_path = self.path.with_suffix(".db")
            self.store = SqliteMemoryStore(db_path, vec_enabled=False)
        self.settings = settings
        self._on_vector_write = on_vector_write
        self._facts: list[Fact] = []
        self._by_key: dict[tuple[str, str], Fact] = {}
        self._fact_ids: dict[tuple[str, str], int] = {}
        self._lock = threading.Lock()
        self._load()

    def close(self) -> None:
        if self._owns_db:
            self.store.close()

    def _load(self) -> None:
        if self.path.suffix == ".json" and self.path.exists():
            try:
                self.store.migrate_legacy_json(
                    facts_json=self.path,
                    history_json=None,
                    norm_fn=_normalize,
                    scope_fn=normalize_scope,
                )
            except Exception:
                logger.exception("Failed to migrate legacy facts JSON %s", self.path)
        rows = self.store.load_all_facts()
        valid_fields = set(Fact.__dataclass_fields__)
        for item in rows:
            filtered = {k: v for k, v in item.items() if k in valid_fields}
            if "protected" in filtered:
                filtered["protected"] = bool(filtered["protected"])
            if "source_turn_ids" in filtered:
                filtered["source_turn_ids"] = _parse_turn_ids(filtered["source_turn_ids"])
            try:
                fact = Fact(**filtered)
            except TypeError:
                continue
            fact.scope = normalize_scope(fact.scope)
            if not fact.valid_at and fact.ts:
                fact.valid_at = fact.ts
            if not fact.last_accessed_ts and fact.ts:
                fact.last_accessed_ts = fact.ts
            key = _normalize(fact.text)
            scoped_key = (fact.scope, key)
            if key and scoped_key not in self._by_key:
                self._facts.append(fact)
                self._by_key[scoped_key] = fact
                if item.get("id"):
                    self._fact_ids[scoped_key] = int(item["id"])
        logger.info("Loaded %s facts from %s", len(self._facts), self.store.db_path)

    def _sync_fact(self, fact: Fact) -> int:
        key = _normalize(fact.text)
        fact_id = self.store.upsert_fact(
            text=fact.text,
            norm_key=key,
            origin=fact.origin,
            subject=fact.subject,
            source_player=fact.source_player,
            ts=fact.ts,
            tier=fact.tier,
            tag=fact.tag,
            confirmations=fact.confirmations,
            valid_at=fact.valid_at,
            invalid_at=fact.invalid_at,
            invalidation_reason=fact.invalidation_reason,
            scope=normalize_scope(fact.scope),
            access_count=int(fact.access_count),
            last_accessed_ts=float(fact.last_accessed_ts or fact.ts),
            importance=float(fact.importance),
            protected=bool(fact.protected),
            strength=float(fact.strength),
            source_turn_ids_json=json.dumps(_parse_turn_ids(fact.source_turn_ids)),
        )
        self._fact_ids[(normalize_scope(fact.scope), key)] = fact_id
        return fact_id

    def _flush_all(self) -> None:
        payload: list[dict[str, Any]] = []
        for f in self._facts:
            d = asdict(f)
            d["norm_key"] = _normalize(f.text)
            d["scope"] = normalize_scope(f.scope)
            payload.append(d)
        self.store.replace_all_facts(payload)

    def _notify_vector(self, fact_id: int, fact: Fact) -> None:
        if (
            self._on_vector_write is not None
            and fact.tier == "T1"
            and fact.invalid_at is None
        ):
            try:
                self._on_vector_write(fact_id, fact.text[:2000], normalize_scope(fact.scope))
            except Exception:
                logger.exception("Failed to schedule fact vector write")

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
        protected: bool | None = None,
        importance: float | None = None,
        source_turn_ids: list[int] | None = None,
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
        is_prot = _is_protected_fact(origin, text, protected)
        eff_imp = (
            max(0.0, min(1.0, float(importance)))
            if importance is not None
            else (0.85 if is_prot else (0.65 if resolved_tier == "T1" else 0.45))
        )
        turns = _parse_turn_ids(source_turn_ids)

        now = time.time()
        with self._lock:
            existing = self._by_key.get(scoped_key)
            if existing is not None:
                # Если существующий T2-факт повторно подтверждён — увеличиваем confirmations
                if existing.invalid_at is None:
                    existing.confirmations += 1
                    for tid in turns:
                        if tid not in existing.source_turn_ids:
                            existing.source_turn_ids.append(tid)
                    if is_prot:
                        existing.protected = True
                    promoted = resolved_tier == "T1" and existing.tier == "T2"
                    if promoted:
                        existing.tier = "T1"
                        existing.origin = origin
                    try:
                        fid = self._sync_fact(existing)
                        if promoted:
                            self._notify_vector(fid, existing)
                    except Exception:
                        logger.exception("Failed to flush updated confirmation count to %s", self.store.db_path)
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
                    match.last_accessed_ts = now
                    for tid in turns:
                        if tid not in match.source_turn_ids:
                            match.source_turn_ids.append(tid)
                    try:
                        self._sync_fact(match)
                    except Exception:
                        logger.exception("Failed to flush near-dup confirmation count to %s", self.store.db_path)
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
                access_count=0,
                last_accessed_ts=now,
                importance=eff_imp,
                protected=is_prot,
                strength=1.0,
                source_turn_ids=turns,
            )
            self._facts.append(fact)
            self._by_key[scoped_key] = fact
            fid = 0
            try:
                fid = self._sync_fact(fact)
            except Exception:
                logger.exception("Failed to persist fact to %s", self.store.db_path)

        if fid:
            self._notify_vector(fid, fact)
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
            fid = self._sync_fact(fact)
        self._notify_vector(fid, fact)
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
            self._sync_fact(fact)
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

            for f in matched:
                self._sync_fact(f)
            if kept is not None:
                fid = self._sync_fact(kept)
                if should_promote:
                    self._notify_vector(fid, kept)
            elif existing_canon is not None and existing_canon.invalid_at is None:
                fid = self._sync_fact(existing_canon)
                if should_promote:
                    self._notify_vector(fid, existing_canon)
            else:
                fid = self._sync_fact(self._by_key[scoped_canon])
                if should_promote:
                    self._notify_vector(fid, self._by_key[scoped_canon])
            return True, should_promote

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return [asdict(f) for f in self._facts]

    def restore_snapshot(self, snap: list[dict[str, Any]]) -> None:
        valid_fields = set(Fact.__dataclass_fields__)
        with self._lock:
            self._facts = []
            self._by_key = {}
            self._fact_ids = {}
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
            self._flush_all()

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

    def reinforce_recalled(
        self,
        items: list[tuple[str, str]],
        *,
        now: float | None = None,
        cooldown_sec: float = RECALL_REINFORCE_COOLDOWN_SEC,
    ) -> int:
        """Strengthen targeted-retrieved facts respecting spacing-effect 1h cooldown."""
        if not items:
            return 0
        cur = time.time() if now is None else float(now)
        reinforced = 0
        with self._lock:
            for scope_raw, text in items:
                sc = normalize_scope(scope_raw)
                key = _normalize(text)
                fact = self._by_key.get((sc, key))
                if fact is None or fact.invalid_at is not None:
                    continue
                last_acc = float(fact.last_accessed_ts or fact.ts or 0.0)
                if last_acc > 0 and (cur - last_acc) < cooldown_sec:
                    continue
                eff_now = compute_fademem_strength(
                    tier=fact.tier,
                    ts=fact.ts,
                    last_accessed_ts=last_acc,
                    importance=fact.importance,
                    protected=fact.protected,
                    strength=fact.strength,
                    now=cur,
                )
                fact.strength = 1.0 if fact.protected else reinforce_fademem_strength(eff_now, fact.access_count)
                fact.access_count += 1
                fact.last_accessed_ts = cur
                self._sync_fact(fact)
                reinforced += 1
        return reinforced

    def find_forget_matches(self, target_query: str, *, scope: str, limit: int = 5) -> list[Fact]:
        """Match active T1/T2 facts in an exact scope by keyword/stem overlap."""
        resolved = normalize_scope(scope)
        active = [f for f in self.all(scope=resolved)]
        if not active or not (target_query or "").strip():
            return []
        q_norm = _normalize(target_query)
        tokens = set(re.findall(r"\w+", target_query.lower()))
        stop = {"как", "что", "где", "кто", "мой", "моя", "моё", "мои", "это", "про", "об", "обо", "все", "всё"}
        keywords = {t for t in tokens if len(t) > 2 and t not in stop}
        stems = {_ru_stem(k) for k in keywords} | {k.replace("ё", "е") for k in keywords}
        scored: list[tuple[int, float, Fact]] = []
        for f in active:
            t_norm = f.text.lower().replace("ё", "е")
            if q_norm and q_norm in t_norm:
                scored.append((100, float(f.ts or 0.0), f))
                continue
            hits = sum(1 for s in stems if s and s in t_norm)
            if hits > 0:
                scored.append((hits, float(f.ts or 0.0), f))
        scored.sort(key=lambda it: (it[0], it[1]), reverse=True)
        return [it[2] for it in scored[:limit]]

    def _fact_fademem_state(self, fact: Fact, *, now: float) -> str:
        eff = compute_fademem_strength(
            tier=fact.tier,
            ts=fact.ts,
            last_accessed_ts=fact.last_accessed_ts,
            importance=fact.importance,
            protected=fact.protected,
            strength=fact.strength,
            now=now,
        )
        return classify_fademem_state(eff, protected=fact.protected)

    def select_for_prompt(
        self,
        query: str | None = None,
        limit: int | None = None,
        *,
        allowed_scopes: set[str] | None = None,
        private_always_limit: int = 5,
        now: float | None = None,
    ) -> list[Fact]:
        """Select Active (and query-triggered Dormant) T1 facts without side-effect reinforcement."""
        cur_now = time.time() if now is None else float(now)
        direct_recall = is_direct_recall_query(query)
        allowed = {normalize_scope(s) for s in allowed_scopes} if allowed_scopes is not None else {GLOBAL_SCOPE}
        raw_t1 = [f for f in self.by_tier("T1") if normalize_scope(f.scope) in allowed]
        if not raw_t1:
            return []

        facts: list[Fact] = []
        for f in raw_t1:
            st = self._fact_fademem_state(f, now=cur_now)
            if st == "silent":
                continue
            if st == "dormant" and not direct_recall:
                continue
            facts.append(f)
        if not facts:
            return []

        matched: list[Fact]
        if query:
            tokens = set(re.findall(r"\w+", query.lower()))
            stop_words = {"как", "что", "где", "кто", "или", "это", "ты", "бог", "чем", "мне", "его", "нам", "все", "тут"}
            keywords = {t for t in tokens if len(t) > 2 and t not in stop_words}
            if keywords:
                stems = {_ru_stem(k) for k in keywords} | {k.replace("ё", "е") for k in keywords}
                matched = []
                for f in facts:
                    text_norm = f.text.lower().replace("ё", "е")
                    subj_norm = (f.subject or "").lower().replace("ё", "е")
                    player_norm = (f.source_player or "").lower().replace("ё", "е")
                    if (
                        any(s in text_norm for s in stems if s)
                        or (player_norm and player_norm in keywords)
                        or (subj_norm and any(s in subj_norm for s in stems if s))
                    ):
                        matched.append(f)
            else:
                matched = []
        else:
            matched = [f for f in facts if self._fact_fademem_state(f, now=cur_now) == "active"]

        has_private_scope = any(s != GLOBAL_SCOPE for s in allowed)
        selected_keys: set[tuple[str, str]] = {(normalize_scope(f.scope), _normalize(f.text)) for f in matched}
        if has_private_scope and private_always_limit > 0:
            private_facts = sorted(
                (
                    f for f in facts
                    if normalize_scope(f.scope) != GLOBAL_SCOPE
                    and self._fact_fademem_state(f, now=cur_now) == "active"
                ),
                key=lambda f: float(f.ts or 0.0),
                reverse=True,
            )[:private_always_limit]
            for pf in private_facts:
                pk = (normalize_scope(pf.scope), _normalize(pf.text))
                if pk not in selected_keys:
                    matched.append(pf)
                    selected_keys.add(pk)

        if not matched:
            return []

        matched.sort(
            key=lambda f: (
                0 if normalize_scope(f.scope) != GLOBAL_SCOPE else 1,
                0 if self._fact_fademem_state(f, now=cur_now) == "active" else 1,
                -float(f.ts or 0.0),
            )
        )
        if limit is not None:
            matched = matched[:limit]
        return matched

    def find_similar_active(self, text: str, *, scope: str = GLOBAL_SCOPE, limit: int = 3) -> list[Fact]:
        """Find top active T1 facts in exact scope sharing stems (or newest if scope is small)."""
        resolved_scope = normalize_scope(scope)
        active = sorted(
            self.by_tier("T1", scope=resolved_scope),
            key=lambda f: float(f.ts or 0.0),
            reverse=True,
        )
        if not active or limit <= 0:
            return []
        tokens = set(re.findall(r"\w+", (text or "").lower()))
        stop_words = {"как", "что", "где", "кто", "или", "это", "ты", "бог", "чем", "мне", "его", "нам", "все", "тут"}
        keywords = {t for t in tokens if len(t) > 2 and t not in stop_words}
        stems = {_ru_stem(k) for k in keywords} | {k.replace("ё", "е") for k in keywords}

        scored: list[tuple[int, float, Fact]] = []
        for f in active:
            t_norm = f.text.lower().replace("ё", "е")
            hits = sum(1 for s in stems if s and s in t_norm)
            if hits > 0:
                scored.append((hits, float(f.ts or 0.0), f))
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        out = [item[2] for item in scored[:limit]]
        if len(out) < limit and len(active) <= limit:
            seen = {_normalize(f.text) for f in out}
            for f in active:
                if _normalize(f.text) not in seen:
                    out.append(f)
                    seen.add(_normalize(f.text))
                if len(out) >= limit:
                    break
        return out

    def as_prompt_block(
        self,
        query: str | None = None,
        limit: int | None = None,
        *,
        allowed_scopes: set[str] | None = None,
        now: float | None = None,
    ) -> str:
        """Компактный блок активных (и смутноватых при прямом вопросе) T1-фактов."""
        cur_now = time.time() if now is None else float(now)
        facts = self.select_for_prompt(query=query, limit=limit, allowed_scopes=allowed_scopes, now=cur_now)
        if not facts:
            return ""
        lines = ["Что ты уже знаешь (запомненные факты):"]
        for f in facts:
            who = f" (от {f.source_player})" if f.source_player else ""
            priv = "[личное] " if normalize_scope(f.scope) != GLOBAL_SCOPE else ""
            dorm = "[смутно помнишь] " if self._fact_fademem_state(f, now=cur_now) == "dormant" else ""
            age = _format_relative_age(f.ts, now=cur_now)
            tag = f"[{f.tag}] " if f.tag and f.tag != "Факт" else ""
            lines.append(f"- {priv}{dorm}[{age}] {tag}{f.text}{who}")
        return "\n".join(lines)
