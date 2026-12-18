"""Unified SQLite (WAL + FTS5 + sqlite-vec RRF) memory engine replacing Qdrant and split JSON files."""

from __future__ import annotations

import json
import logging
import math
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable

try:
    import sqlite_vec
    from sqlite_vec import serialize_float32

    SQLITE_VEC_AVAILABLE = True
except ImportError:  # pragma: no cover - optional runtime fallback
    sqlite_vec = None  # type: ignore[assignment]
    serialize_float32 = None  # type: ignore[assignment]
    SQLITE_VEC_AVAILABLE = False

logger = logging.getLogger("observer.rag.sqlite")

_FTS_STOP_WORDS = frozenset(
    {"как", "что", "где", "кто", "или", "это", "ты", "бог", "чем", "мне", "его", "нам", "все", "тут", "and", "or", "not", "near"}
)
_FTS_TOKEN_RE = re.compile(r"[а-яёa-z0-9]+", re.IGNORECASE | re.UNICODE)


def fts5_query_expr(query: str) -> str:
    """Build a safe FTS5 MATCH expression using stemmed alphanumeric prefix tokens."""
    seen: list[str] = []
    norm = (query or "").lower().replace("ё", "е")
    for tok in _FTS_TOKEN_RE.findall(norm):
        if len(tok) < 3 or tok in _FTS_STOP_WORDS:
            continue
        if len(tok) >= 6:
            stem = tok[:5]
        elif len(tok) >= 4 and not tok.isdigit() and tok[-1] in "аяоеуыиью":
            stem = tok[:-1]
        else:
            stem = tok
        expr = f"{stem}*"
        if expr not in seen:
            seen.append(expr)
        if len(seen) >= 8:
            break
    return " OR ".join(seen)


def _apply_recency_decay(score: float, ts: float, now: float, half_life_sec: float) -> float:
    age = max(0.0, now - float(ts or now))
    decay = 0.5 ** (age / max(1.0, half_life_sec))
    return score * (0.75 + 0.25 * decay)


FADEMEM_ACTIVE_THRESHOLD = 0.5
FADEMEM_DORMANT_THRESHOLD = 0.2
RECALL_REINFORCE_COOLDOWN_SEC = 3600.0

_DIRECT_RECALL_RE = re.compile(
    r"(?:\bпомнишь\b|\bвспомни\w*\b|\bприпомни\w*\b|\bнапомни\w*\b|\bзабыл\w*\b"
    r"|\bраньше\b|\bкогда-то\b|\bдавно\b|\bкуда\s+(?:дел\w*|пропал\w*)\b|\bгде\s+(?:был\w*|лежит|стоял\w*)\b)",
    re.IGNORECASE | re.UNICODE,
)


def is_direct_recall_query(query: str | None) -> bool:
    return bool(query and _DIRECT_RECALL_RE.search(query))


def compute_fademem_strength(
    item: Any = None,
    *,
    tier: str = "T1",
    ts: float = 0.0,
    last_accessed_ts: float = 0.0,
    importance: float = 0.6,
    protected: bool = False,
    strength: float = 1.0,
    now: float | None = None,
) -> float:
    """Weibull forgetting curve (FadeMem Eq. 4-6): SML (T2 beta=1.2, 5d) vs LML (T1 beta=0.8, 25d)."""
    if item is not None:
        if isinstance(item, dict):
            tier = str(item.get("tier") or tier)
            ts = float(item.get("ts") or ts)
            last_accessed_ts = float(item.get("last_accessed_ts") or ts)
            importance = float(item.get("importance") if item.get("importance") is not None else importance)
            protected = bool(item.get("protected"))
            strength = float(item.get("strength") if item.get("strength") is not None else strength)
        else:
            tier = str(getattr(item, "tier", tier) or tier)
            ts = float(getattr(item, "ts", ts) or ts)
            last_accessed_ts = float(getattr(item, "last_accessed_ts", ts) or ts)
            imp_val = getattr(item, "importance", importance)
            importance = float(importance if imp_val is None else imp_val)
            protected = bool(getattr(item, "protected", protected))
            str_val = getattr(item, "strength", strength)
            strength = float(strength if str_val is None else str_val)
    if protected:
        return 1.0
    base = max(0.0, min(1.0, float(strength if strength is not None else 1.0)))
    if base <= 0.0:
        return 0.0
    cur = time.time() if now is None else float(now)
    anchor = float(last_accessed_ts or ts or cur)
    age_days = max(0.0, (cur - anchor) / 86400.0)
    if age_days <= 0.0:
        return base
    is_sml = str(tier or "T1").upper() == "T2"
    beta = 1.2 if is_sml else 0.8
    half_life_days = 5.0 if is_sml else 25.0
    lam_base = math.log(2.0) / (half_life_days ** beta)
    imp = max(0.0, min(1.0, float(importance if importance is not None else 0.5)))
    lam = lam_base * max(0.35, min(2.0, math.exp(-0.5 * (imp - 0.5))))
    decayed = base * math.exp(-lam * (age_days ** beta))
    return max(0.0, min(1.0, decayed))


def classify_fademem_state(strength: float, *, protected: bool = False) -> str:
    if protected or strength >= FADEMEM_ACTIVE_THRESHOLD:
        return "active"
    if strength >= FADEMEM_DORMANT_THRESHOLD:
        return "dormant"
    return "silent"


def reinforce_fademem_strength(current_strength: float, access_count: int) -> float:
    """FadeMem spacing-effect consolidation (Eq. 7) on meaningful recall."""
    cur = max(0.0, min(1.0, float(current_strength)))
    boost = 0.35 * (1.0 - cur) * math.exp(-max(0, int(access_count)) / 8.0)
    return max(0.0, min(1.0, cur + boost))


def _rrf_fuse(
    fts_ids: list[int],
    vec_ids: list[int],
    *,
    rrf_k: int = 60,
    fts_weight: float = 1.0,
    vec_weight: float = 1.0,
) -> list[tuple[int, float]]:
    scores: dict[int, float] = {}
    for rank, doc_id in enumerate(fts_ids, 1):
        scores[doc_id] = scores.get(doc_id, 0.0) + fts_weight / (rrf_k + rank)
    for rank, doc_id in enumerate(vec_ids, 1):
        scores[doc_id] = scores.get(doc_id, 0.0) + vec_weight / (rrf_k + rank)
    return sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))


class SqliteMemoryStore:
    """Thread-safe SQLite store (WAL + FTS5 + vec0 partition keys + RRF + vision ring buffer)."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        embedding_fingerprint: str = "none:none:0",
        embedding_dims: int = 0,
        vec_enabled: bool = True,
        rrf_k: int = 60,
        frames_dir: Path | str | None = None,
        max_disk_frames: int = 50,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.frames_dir = Path(frames_dir) if frames_dir is not None else (self.db_path.parent / "vision_frames")
        self.max_disk_frames = max(1, int(max_disk_frames))
        self.rrf_k = max(1, int(rrf_k))
        self.embedding_fingerprint = embedding_fingerprint or "none:none:0"
        self.embedding_dims = max(0, int(embedding_dims))
        self._vec_requested = bool(vec_enabled) and self.embedding_dims > 0
        self._lock = threading.RLock()
        self.ready = False
        self.vec_ready = False

        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.execute("PRAGMA foreign_keys=ON")

        if self._vec_requested and SQLITE_VEC_AVAILABLE and sqlite_vec is not None:
            try:
                self._conn.enable_load_extension(True)
                sqlite_vec.load(self._conn)
                self._conn.enable_load_extension(False)
                self.vec_ready = True
            except Exception as exc:
                logger.warning("Failed to load sqlite-vec (%s) — continuing in FTS5-only mode", exc)
                self.vec_ready = False

        self._init_schema()
        self.ready = True

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass
            self.ready = False

    def journal_mode(self) -> str:
        with self._lock:
            row = self._conn.execute("PRAGMA journal_mode").fetchone()
            return str(row[0]) if row else ""

    def meta_get(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row else default

    def meta_set(self, key: str, value: str) -> None:
        with self._lock:
            with self._conn:
                self._conn.execute(
                    "INSERT INTO meta(key, value) VALUES(?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, value),
                )

    def _init_schema(self) -> None:
        with self._lock:
            with self._conn:
                self._conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS meta (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS facts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        text TEXT NOT NULL,
                        norm_key TEXT NOT NULL,
                        origin TEXT NOT NULL DEFAULT 'auto',
                        subject TEXT,
                        source_player TEXT,
                        ts REAL NOT NULL,
                        tier TEXT NOT NULL DEFAULT 'T2',
                        tag TEXT NOT NULL DEFAULT 'Факт',
                        confirmations INTEGER NOT NULL DEFAULT 1,
                        valid_at REAL NOT NULL,
                        invalid_at REAL,
                        invalidation_reason TEXT,
                        scope TEXT NOT NULL DEFAULT 'global',
                        UNIQUE(scope, norm_key)
                    );
                    CREATE INDEX IF NOT EXISTS idx_facts_scope_tier ON facts(scope, tier, invalid_at);

                    CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(
                        text, subject, tag,
                        content='facts', content_rowid='id', tokenize='unicode61'
                    );
                    CREATE TRIGGER IF NOT EXISTS facts_ai AFTER INSERT ON facts BEGIN
                        INSERT INTO facts_fts(rowid, text, subject, tag)
                        VALUES (new.id, new.text, coalesce(new.subject, ''), coalesce(new.tag, ''));
                    END;
                    CREATE TRIGGER IF NOT EXISTS facts_ad AFTER DELETE ON facts BEGIN
                        INSERT INTO facts_fts(facts_fts, rowid, text, subject, tag)
                        VALUES ('delete', old.id, old.text, coalesce(old.subject, ''), coalesce(old.tag, ''));
                    END;
                    CREATE TRIGGER IF NOT EXISTS facts_au AFTER UPDATE ON facts BEGIN
                        INSERT INTO facts_fts(facts_fts, rowid, text, subject, tag)
                        VALUES ('delete', old.id, old.text, coalesce(old.subject, ''), coalesce(old.tag, ''));
                        INSERT INTO facts_fts(rowid, text, subject, tag)
                        VALUES (new.id, new.text, coalesce(new.subject, ''), coalesce(new.tag, ''));
                    END;

                    CREATE TABLE IF NOT EXISTS history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        role TEXT NOT NULL,
                        text TEXT NOT NULL,
                        player TEXT,
                        event_type TEXT,
                        ts REAL NOT NULL,
                        scope TEXT NOT NULL DEFAULT 'global'
                    );
                    CREATE INDEX IF NOT EXISTS idx_history_scope_ts ON history(scope, ts, id);

                    CREATE VIRTUAL TABLE IF NOT EXISTS history_fts USING fts5(
                        text, player,
                        content='history', content_rowid='id', tokenize='unicode61'
                    );
                    CREATE TRIGGER IF NOT EXISTS history_ai AFTER INSERT ON history BEGIN
                        INSERT INTO history_fts(rowid, text, player)
                        VALUES (new.id, new.text, coalesce(new.player, ''));
                    END;
                    CREATE TRIGGER IF NOT EXISTS history_ad AFTER DELETE ON history BEGIN
                        INSERT INTO history_fts(history_fts, rowid, text, player)
                        VALUES ('delete', old.id, old.text, coalesce(old.player, ''));
                    END;

                    CREATE TABLE IF NOT EXISTS episodes (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        summary TEXT NOT NULL,
                        participants TEXT NOT NULL DEFAULT '[]',
                        emotion_tag TEXT NOT NULL DEFAULT 'neutral',
                        importance REAL NOT NULL DEFAULT 0.75,
                        scope TEXT NOT NULL DEFAULT 'global',
                        source_turn_ids TEXT NOT NULL DEFAULT '[]',
                        ts REAL NOT NULL,
                        last_accessed_ts REAL NOT NULL,
                        access_count INTEGER NOT NULL DEFAULT 0,
                        strength REAL NOT NULL DEFAULT 1.0,
                        invalid_at REAL,
                        invalidation_reason TEXT
                    );
                    CREATE INDEX IF NOT EXISTS idx_episodes_scope_ts ON episodes(scope, ts, invalid_at);

                    CREATE TABLE IF NOT EXISTS player_relations (
                        player_key TEXT PRIMARY KEY,
                        display_name TEXT NOT NULL,
                        respect REAL NOT NULL DEFAULT 0.5,
                        annoyance REAL NOT NULL DEFAULT 0.2,
                        trust REAL NOT NULL DEFAULT 0.5,
                        labels TEXT NOT NULL DEFAULT '[]',
                        updated_at REAL NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS story_arc (
                        arc_key TEXT PRIMARY KEY,
                        summary TEXT NOT NULL DEFAULT '',
                        updated_at REAL NOT NULL
                    );

                    CREATE VIRTUAL TABLE IF NOT EXISTS episodes_fts USING fts5(
                        summary, participants, emotion_tag,
                        content='episodes', content_rowid='id', tokenize='unicode61'
                    );
                    CREATE TRIGGER IF NOT EXISTS episodes_ai AFTER INSERT ON episodes BEGIN
                        INSERT INTO episodes_fts(rowid, summary, participants, emotion_tag)
                        VALUES (new.id, new.summary, coalesce(new.participants, '[]'), coalesce(new.emotion_tag, 'neutral'));
                    END;
                    CREATE TRIGGER IF NOT EXISTS episodes_ad AFTER DELETE ON episodes BEGIN
                        INSERT INTO episodes_fts(episodes_fts, rowid, summary, participants, emotion_tag)
                        VALUES ('delete', old.id, old.summary, coalesce(old.participants, '[]'), coalesce(old.emotion_tag, 'neutral'));
                    END;
                    CREATE TRIGGER IF NOT EXISTS episodes_au AFTER UPDATE ON episodes BEGIN
                        INSERT INTO episodes_fts(episodes_fts, rowid, summary, participants, emotion_tag)
                        VALUES ('delete', old.id, old.summary, coalesce(old.participants, '[]'), coalesce(old.emotion_tag, 'neutral'));
                        INSERT INTO episodes_fts(rowid, summary, participants, emotion_tag)
                        VALUES (new.id, new.summary, coalesce(new.participants, '[]'), coalesce(new.emotion_tag, 'neutral'));
                    END;

                    CREATE TABLE IF NOT EXISTS lore_chunks (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        chunk_id TEXT UNIQUE NOT NULL,
                        source TEXT NOT NULL,
                        title TEXT NOT NULL,
                        text TEXT NOT NULL,
                        content_hash TEXT NOT NULL
                    );

                    CREATE VIRTUAL TABLE IF NOT EXISTS lore_fts USING fts5(
                        title, text,
                        content='lore_chunks', content_rowid='id', tokenize='unicode61'
                    );
                    CREATE TRIGGER IF NOT EXISTS lore_ai AFTER INSERT ON lore_chunks BEGIN
                        INSERT INTO lore_fts(rowid, title, text)
                        VALUES (new.id, new.title, new.text);
                    END;
                    CREATE TRIGGER IF NOT EXISTS lore_ad AFTER DELETE ON lore_chunks BEGIN
                        INSERT INTO lore_fts(lore_fts, rowid, title, text)
                        VALUES ('delete', old.id, old.title, old.text);
                    END;
                    CREATE TRIGGER IF NOT EXISTS lore_au AFTER UPDATE ON lore_chunks BEGIN
                        INSERT INTO lore_fts(lore_fts, rowid, title, text)
                        VALUES ('delete', old.id, old.title, old.text);
                        INSERT INTO lore_fts(rowid, title, text)
                        VALUES (new.id, new.title, new.text);
                    END;

                    CREATE TABLE IF NOT EXISTS vision_memory (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        player TEXT NOT NULL,
                        scope TEXT NOT NULL DEFAULT 'global',
                        ts REAL NOT NULL,
                        biome TEXT,
                        pos_json TEXT,
                        looking_at TEXT,
                        caption TEXT,
                        reply_hint TEXT,
                        scene_text TEXT,
                        image_file TEXT
                    );
                    CREATE INDEX IF NOT EXISTS idx_vision_scope_ts ON vision_memory(scope, ts, id);

                    CREATE VIRTUAL TABLE IF NOT EXISTS vision_fts USING fts5(
                        looking_at, caption, reply_hint, scene_text,
                        content='vision_memory', content_rowid='id', tokenize='unicode61'
                    );

                    CREATE TABLE IF NOT EXISTS pending_interventions (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        requester TEXT NOT NULL,
                        target TEXT NOT NULL,
                        effect_id TEXT,
                        kind TEXT NOT NULL DEFAULT 'prank',
                        trigger_type TEXT NOT NULL,
                        trigger_param TEXT NOT NULL DEFAULT '',
                        fire_after_ts REAL NOT NULL,
                        created_ts REAL NOT NULL,
                        expires_ts REAL NOT NULL,
                        status TEXT NOT NULL DEFAULT 'pending',
                        reveal_requester INTEGER NOT NULL DEFAULT 0,
                        note TEXT NOT NULL DEFAULT ''
                    );
                    CREATE INDEX IF NOT EXISTS idx_pending_status_exp
                        ON pending_interventions(status, expires_ts, fire_after_ts);
                    CREATE TRIGGER IF NOT EXISTS vision_ai AFTER INSERT ON vision_memory BEGIN
                        INSERT INTO vision_fts(rowid, looking_at, caption, reply_hint, scene_text)
                        VALUES (
                            new.id,
                            coalesce(new.looking_at, ''),
                            coalesce(new.caption, ''),
                            coalesce(new.reply_hint, ''),
                            coalesce(new.scene_text, '')
                        );
                    END;
                    CREATE TRIGGER IF NOT EXISTS vision_ad AFTER DELETE ON vision_memory BEGIN
                        INSERT INTO vision_fts(vision_fts, rowid, looking_at, caption, reply_hint, scene_text)
                        VALUES (
                            'delete',
                            old.id,
                            coalesce(old.looking_at, ''),
                            coalesce(old.caption, ''),
                            coalesce(old.reply_hint, ''),
                            coalesce(old.scene_text, '')
                        );
                    END;
                    CREATE TRIGGER IF NOT EXISTS vision_au AFTER UPDATE ON vision_memory BEGIN
                        INSERT INTO vision_fts(vision_fts, rowid, looking_at, caption, reply_hint, scene_text)
                        VALUES (
                            'delete',
                            old.id,
                            coalesce(old.looking_at, ''),
                            coalesce(old.caption, ''),
                            coalesce(old.reply_hint, ''),
                            coalesce(old.scene_text, '')
                        );
                        INSERT INTO vision_fts(rowid, looking_at, caption, reply_hint, scene_text)
                        VALUES (
                            new.id,
                            coalesce(new.looking_at, ''),
                            coalesce(new.caption, ''),
                            coalesce(new.reply_hint, ''),
                            coalesce(new.scene_text, '')
                        );
                    END;
                    """
                )
            self._ensure_column_locked("facts", "access_count", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column_locked("facts", "last_accessed_ts", "REAL NOT NULL DEFAULT 0.0")
            self._ensure_column_locked("facts", "importance", "REAL NOT NULL DEFAULT 0.6")
            self._ensure_column_locked("facts", "protected", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column_locked("facts", "strength", "REAL NOT NULL DEFAULT 1.0")
            self._ensure_column_locked("facts", "source_turn_ids", "TEXT NOT NULL DEFAULT '[]'")
            self._ensure_column_locked("pending_interventions", "note", "TEXT NOT NULL DEFAULT ''")
            self._reconcile_vector_schema_locked()

    def _ensure_column_locked(self, table: str, column: str, col_def: str) -> None:
        cols = {
            str(r[1])
            for r in self._conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if column not in cols:
            with self._conn:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_def}")

    def _create_vec_tables_locked(self, dims: int) -> None:
        if not self.vec_ready or dims <= 0:
            return
        self._conn.executescript(
            f"""
            CREATE VIRTUAL TABLE IF NOT EXISTS facts_vec USING vec0(
                fact_id INTEGER PRIMARY KEY,
                scope TEXT partition key,
                embedding FLOAT[{dims}] distance_metric=cosine
            );
            CREATE VIRTUAL TABLE IF NOT EXISTS history_vec USING vec0(
                turn_id INTEGER PRIMARY KEY,
                scope TEXT partition key,
                embedding FLOAT[{dims}] distance_metric=cosine
            );
            CREATE VIRTUAL TABLE IF NOT EXISTS lore_vec USING vec0(
                chunk_rowid INTEGER PRIMARY KEY,
                embedding FLOAT[{dims}] distance_metric=cosine
            );
            CREATE VIRTUAL TABLE IF NOT EXISTS vision_vec USING vec0(
                vision_id INTEGER PRIMARY KEY,
                scope TEXT partition key,
                embedding FLOAT[{dims}] distance_metric=cosine
            );
            CREATE VIRTUAL TABLE IF NOT EXISTS episodes_vec USING vec0(
                episode_id INTEGER PRIMARY KEY,
                scope TEXT partition key,
                embedding FLOAT[{dims}] distance_metric=cosine
            );
            """
        )

    def _drop_vec_tables_locked(self) -> None:
        for tbl in ("facts_vec", "history_vec", "lore_vec", "vision_vec", "episodes_vec"):
            self._conn.execute(f"DROP TABLE IF EXISTS {tbl}")

    def _reconcile_vector_schema_locked(self) -> None:
        if not self.vec_ready or self.embedding_dims <= 0:
            return
        prev_fp = self.meta_get("embedding_fingerprint")
        prev_dims = self.meta_get("embedding_dims")
        if prev_fp and (prev_fp != self.embedding_fingerprint or prev_dims != str(self.embedding_dims)):
            logger.info(
                "Embedding config changed (%s -> %s) — rebuilding vector tables (preserving text/FTS5)",
                prev_fp,
                self.embedding_fingerprint,
            )
            with self._conn:
                self._drop_vec_tables_locked()
                self._create_vec_tables_locked(self.embedding_dims)
                self._conn.execute(
                    "INSERT INTO meta(key, value) VALUES('embedding_fingerprint', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (self.embedding_fingerprint,),
                )
                self._conn.execute(
                    "INSERT INTO meta(key, value) VALUES('embedding_dims', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (str(self.embedding_dims),),
                )
                self._conn.execute(
                    "INSERT INTO meta(key, value) VALUES('reembed_in_progress', '1') "
                    "ON CONFLICT(key) DO UPDATE SET value='1'"
                )
        else:
            with self._conn:
                self._create_vec_tables_locked(self.embedding_dims)
                if not prev_fp:
                    self._conn.execute(
                        "INSERT OR IGNORE INTO meta(key, value) VALUES('embedding_fingerprint', ?)",
                        (self.embedding_fingerprint,),
                    )
                    self._conn.execute(
                        "INSERT OR IGNORE INTO meta(key, value) VALUES('embedding_dims', ?)",
                        (str(self.embedding_dims),),
                    )
                    self._conn.execute(
                        "INSERT OR IGNORE INTO meta(key, value) VALUES('reembed_in_progress', '0')"
                    )

    def _encode_vec(self, vec: list[float] | None) -> bytes | None:
        if not vec or not self.vec_ready or serialize_float32 is None:
            return None
        if len(vec) != self.embedding_dims:
            return None
        return serialize_float32(vec)

    # --- Facts API ----------------------------------------------------------

    def upsert_fact(
        self,
        *,
        text: str,
        norm_key: str,
        origin: str,
        subject: str | None,
        source_player: str | None,
        ts: float,
        tier: str,
        tag: str,
        confirmations: int,
        valid_at: float,
        invalid_at: float | None,
        invalidation_reason: str | None,
        scope: str,
        access_count: int = 0,
        last_accessed_ts: float = 0.0,
        importance: float = 0.6,
        protected: bool | None = None,
        strength: float = 1.0,
        source_turn_ids_json: str = "[]",
        embedding: list[float] | None = None,
    ) -> int:
        blob = self._encode_vec(embedding)
        eff_access_ts = float(last_accessed_ts or ts)
        is_prot = (str(origin or "").strip().lower() == "explicit") if protected is None else bool(protected)
        prot_int = 1 if is_prot else 0
        with self._lock:
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO facts(
                        text, norm_key, origin, subject, source_player, ts, tier,
                        tag, confirmations, valid_at, invalid_at, invalidation_reason, scope,
                        access_count, last_accessed_ts, importance, protected, strength, source_turn_ids
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(scope, norm_key) DO UPDATE SET
                        text = excluded.text,
                        origin = excluded.origin,
                        subject = coalesce(excluded.subject, facts.subject),
                        source_player = coalesce(excluded.source_player, facts.source_player),
                        ts = excluded.ts,
                        tier = excluded.tier,
                        tag = excluded.tag,
                        confirmations = excluded.confirmations,
                        valid_at = excluded.valid_at,
                        invalid_at = excluded.invalid_at,
                        invalidation_reason = excluded.invalidation_reason,
                        access_count = excluded.access_count,
                        last_accessed_ts = excluded.last_accessed_ts,
                        importance = excluded.importance,
                        protected = excluded.protected,
                        strength = excluded.strength,
                        source_turn_ids = excluded.source_turn_ids
                    """,
                    (
                        text,
                        norm_key,
                        origin,
                        subject,
                        source_player,
                        ts,
                        tier,
                        tag,
                        confirmations,
                        valid_at,
                        invalid_at,
                        invalidation_reason,
                        scope,
                        int(access_count),
                        eff_access_ts,
                        float(importance),
                        prot_int,
                        float(strength),
                        source_turn_ids_json or "[]",
                    ),
                )
                row = self._conn.execute(
                    "SELECT id FROM facts WHERE scope = ? AND norm_key = ?",
                    (scope, norm_key),
                ).fetchone()
                fid = int(row["id"])
                if self.vec_ready:
                    self._conn.execute("DELETE FROM facts_vec WHERE fact_id = ?", (fid,))
                    if blob is not None and tier == "T1" and invalid_at is None:
                        self._conn.execute(
                            "INSERT INTO facts_vec(fact_id, scope, embedding) VALUES (?, ?, ?)",
                            (fid, scope, blob),
                        )
                return fid

    def set_fact_vector(self, fact_id: int, scope: str, embedding: list[float]) -> None:
        blob = self._encode_vec(embedding)
        if blob is None:
            return
        with self._lock:
            with self._conn:
                self._conn.execute("DELETE FROM facts_vec WHERE fact_id = ?", (fact_id,))
                self._conn.execute(
                    "INSERT INTO facts_vec(fact_id, scope, embedding) VALUES (?, ?, ?)",
                    (fact_id, scope, blob),
                )

    def load_all_facts(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM facts ORDER BY id ASC").fetchall()
            return [dict(r) for r in rows]

    def replace_all_facts(self, items: list[dict[str, Any]]) -> None:
        with self._lock:
            with self._conn:
                if self.vec_ready:
                    self._conn.execute("DELETE FROM facts_vec")
                self._conn.execute("DELETE FROM facts")
                for it in items:
                    ts_val = float(it.get("ts") or time.time())
                    raw_turns = it.get("source_turn_ids")
                    turns_json = (
                        raw_turns
                        if isinstance(raw_turns, str)
                        else json.dumps(list(raw_turns or []))
                    )
                    self._conn.execute(
                        """
                        INSERT INTO facts(
                            text, norm_key, origin, subject, source_player, ts, tier,
                            tag, confirmations, valid_at, invalid_at, invalidation_reason, scope,
                            access_count, last_accessed_ts, importance, protected, strength, source_turn_ids
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            it["text"],
                            it["norm_key"],
                            it.get("origin", "auto"),
                            it.get("subject"),
                            it.get("source_player"),
                            ts_val,
                            it.get("tier", "T2"),
                            it.get("tag", "Факт"),
                            int(it.get("confirmations") or 1),
                            float(it.get("valid_at") or ts_val),
                            it.get("invalid_at"),
                            it.get("invalidation_reason"),
                            it.get("scope", "global"),
                            int(it.get("access_count") or 0),
                            float(it.get("last_accessed_ts") or ts_val),
                            float(it.get("importance") if it.get("importance") is not None else 0.6),
                            1 if it.get("protected") else 0,
                            float(it.get("strength") if it.get("strength") is not None else 1.0),
                            turns_json,
                        ),
                    )

    def _vec_search_partitioned(
        self,
        table: str,
        id_col: str,
        qblob: bytes,
        allowed_scopes: set[str],
        *,
        k: int,
    ) -> list[int]:
        if not self.vec_ready or not allowed_scopes:
            return []
        merged: list[tuple[float, int]] = []
        for sc in sorted(allowed_scopes):
            rows = self._conn.execute(
                f"SELECT {id_col} AS doc_id, distance FROM {table} "
                "WHERE embedding MATCH ? AND k = ? AND scope = ?",
                (qblob, k, sc),
            ).fetchall()
            for r in rows:
                merged.append((float(r["distance"]), int(r["doc_id"])))
        merged.sort(key=lambda pair: pair[0])
        return [doc_id for _, doc_id in merged[:k]]

    def search_facts(
        self,
        query: str,
        *,
        query_vector: list[float] | None,
        allowed_scopes: set[str],
        limit: int = 8,
        include_dormant: bool = False,
        now: float | None = None,
    ) -> list[dict[str, Any]]:
        if not allowed_scopes:
            return []
        pool_k = max(limit * 3, 15)
        expr = fts5_query_expr(query)
        placeholders = ",".join("?" for _ in allowed_scopes)
        scope_args = tuple(sorted(allowed_scopes))
        cur_now = time.time() if now is None else float(now)

        with self._lock:
            fts_ids: list[int] = []
            if expr:
                rows = self._conn.execute(
                    f"""
                    SELECT f.id
                    FROM facts_fts
                    JOIN facts f ON f.id = facts_fts.rowid
                    WHERE facts_fts MATCH ?
                      AND f.invalid_at IS NULL AND f.tier = 'T1'
                      AND f.scope IN ({placeholders})
                    ORDER BY facts_fts.rank
                    LIMIT ?
                    """,
                    (expr, *scope_args, pool_k),
                ).fetchall()
                fts_ids = [int(r["id"]) for r in rows]

            qblob = self._encode_vec(query_vector)
            vec_ids = (
                self._vec_search_partitioned("facts_vec", "fact_id", qblob, allowed_scopes, k=pool_k)
                if qblob is not None
                else []
            )

            fused = _rrf_fuse(fts_ids, vec_ids, rrf_k=self.rrf_k)
            if not fused:
                return []
            ordered_ids = [fid for fid, _ in fused]
            id_ph = ",".join("?" for _ in ordered_ids)
            by_id = {
                int(r["id"]): dict(r)
                for r in self._conn.execute(
                    f"SELECT * FROM facts WHERE id IN ({id_ph}) AND invalid_at IS NULL AND tier = 'T1' "
                    f"AND scope IN ({placeholders})",
                    (*ordered_ids, *scope_args),
                ).fetchall()
            }
            scored: list[dict[str, Any]] = []
            for fid, score in fused:
                item = by_id.get(fid)
                if item is None:
                    continue
                eff = compute_fademem_strength(
                    tier=str(item.get("tier") or "T1"),
                    ts=float(item.get("ts") or 0.0),
                    last_accessed_ts=float(item.get("last_accessed_ts") or item.get("ts") or 0.0),
                    importance=float(item.get("importance") if item.get("importance") is not None else 0.6),
                    protected=bool(item.get("protected")),
                    strength=float(item.get("strength") if item.get("strength") is not None else 1.0),
                    now=cur_now,
                )
                state = classify_fademem_state(eff, protected=bool(item.get("protected")))
                if state == "silent":
                    continue
                if state == "dormant" and not include_dormant:
                    continue
                item["effective_strength"] = round(eff, 4)
                item["fademem_state"] = state
                item["rrf_score"] = round(score * (0.75 + 0.25 * eff), 6)
                scored.append(item)
            scored.sort(key=lambda it: float(it.get("rrf_score") or 0.0), reverse=True)
            return scored[:limit]

    # --- History API --------------------------------------------------------

    def add_history(
        self,
        *,
        role: str,
        text: str,
        player: str | None,
        event_type: str | None,
        ts: float,
        scope: str,
        embedding: list[float] | None = None,
    ) -> int:
        blob = self._encode_vec(embedding)
        with self._lock:
            with self._conn:
                cur = self._conn.execute(
                    "INSERT INTO history(role, text, player, event_type, ts, scope) VALUES (?, ?, ?, ?, ?, ?)",
                    (role, text, player, event_type, ts, scope),
                )
                tid = int(cur.lastrowid)
                if self.vec_ready and blob is not None:
                    self._conn.execute(
                        "INSERT INTO history_vec(turn_id, scope, embedding) VALUES (?, ?, ?)",
                        (tid, scope, blob),
                    )
                return tid

    def set_history_vector(self, turn_id: int, scope: str, embedding: list[float]) -> None:
        blob = self._encode_vec(embedding)
        if blob is None:
            return
        with self._lock:
            with self._conn:
                self._conn.execute("DELETE FROM history_vec WHERE turn_id = ?", (turn_id,))
                self._conn.execute(
                    "INSERT INTO history_vec(turn_id, scope, embedding) VALUES (?, ?, ?)",
                    (turn_id, scope, blob),
                )

    def recent_history(self, limit: int, *, scope: str | None = "global") -> list[dict[str, Any]]:
        with self._lock:
            if scope is None:
                rows = self._conn.execute(
                    "SELECT * FROM history ORDER BY ts DESC, id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM history WHERE scope = ? ORDER BY ts DESC, id DESC LIMIT ?",
                    (scope, limit),
                ).fetchall()
            return [dict(r) for r in reversed(rows)]

    def history_rows_by_ids(self, turn_ids: list[int]) -> list[dict[str, Any]]:
        clean_ids = [int(t) for t in turn_ids if isinstance(t, int) and t > 0]
        if not clean_ids:
            return []
        ph = ",".join("?" for _ in clean_ids)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM history WHERE id IN ({ph}) ORDER BY id ASC",
                tuple(clean_ids),
            ).fetchall()
            return [dict(r) for r in rows]

    # --- Episodes API -------------------------------------------------------

    def add_episode(
        self,
        *,
        summary: str,
        participants: list[str] | None = None,
        emotion_tag: str = "neutral",
        importance: float = 0.75,
        scope: str = "global",
        source_turn_ids: list[int] | None = None,
        ts: float | None = None,
        embedding: list[float] | None = None,
    ) -> int:
        now_ts = float(ts if ts is not None else time.time())
        clean_sum = (summary or "").strip()
        if not clean_sum:
            return 0
        part_json = json.dumps([str(p).strip() for p in (participants or []) if str(p).strip()], ensure_ascii=False)
        turns_json = json.dumps([int(t) for t in (source_turn_ids or []) if isinstance(t, int) and t > 0])
        blob = self._encode_vec(embedding)
        with self._lock:
            with self._conn:
                cur = self._conn.execute(
                    """
                    INSERT INTO episodes(
                        summary, participants, emotion_tag, importance, scope,
                        source_turn_ids, ts, last_accessed_ts, access_count, strength
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 1.0)
                    """,
                    (
                        clean_sum,
                        part_json,
                        (emotion_tag or "neutral").strip().lower(),
                        max(0.0, min(1.0, float(importance))),
                        scope or "global",
                        turns_json,
                        now_ts,
                        now_ts,
                    ),
                )
                eid = int(cur.lastrowid)
                if self.vec_ready and blob is not None:
                    self._conn.execute(
                        "INSERT INTO episodes_vec(episode_id, scope, embedding) VALUES (?, ?, ?)",
                        (eid, scope or "global", blob),
                    )
                return eid

    def set_episode_vector(self, episode_id: int, scope: str, embedding: list[float]) -> None:
        blob = self._encode_vec(embedding)
        if blob is None:
            return
        with self._lock:
            with self._conn:
                self._conn.execute("DELETE FROM episodes_vec WHERE episode_id = ?", (episode_id,))
                self._conn.execute(
                    "INSERT INTO episodes_vec(episode_id, scope, embedding) VALUES (?, ?, ?)",
                    (episode_id, scope, blob),
                )

    def load_episodes(
        self,
        *,
        scope: str | None = None,
        include_invalidated: bool = False,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        args: list[Any] = []
        if not include_invalidated:
            clauses.append("invalid_at IS NULL")
        if scope is not None:
            clauses.append("scope = ?")
            args.append(scope)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        args.append(max(1, int(limit)))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM episodes {where} ORDER BY ts DESC, id DESC LIMIT ?",
                tuple(args),
            ).fetchall()
            return [dict(r) for r in rows]

    def search_episodes(
        self,
        query: str,
        *,
        query_vector: list[float] | None,
        allowed_scopes: set[str],
        limit: int = 3,
        include_dormant: bool = False,
        now: float | None = None,
    ) -> list[dict[str, Any]]:
        if not allowed_scopes:
            return []
        pool_k = max(limit * 3, 12)
        expr = fts5_query_expr(query)
        placeholders = ",".join("?" for _ in allowed_scopes)
        scope_args = tuple(sorted(allowed_scopes))
        cur_now = time.time() if now is None else float(now)

        with self._lock:
            fts_ids: list[int] = []
            if expr:
                rows = self._conn.execute(
                    f"""
                    SELECT e.id
                    FROM episodes_fts
                    JOIN episodes e ON e.id = episodes_fts.rowid
                    WHERE episodes_fts MATCH ?
                      AND e.invalid_at IS NULL
                      AND e.scope IN ({placeholders})
                    ORDER BY episodes_fts.rank
                    LIMIT ?
                    """,
                    (expr, *scope_args, pool_k),
                ).fetchall()
                fts_ids = [int(r["id"]) for r in rows]

            qblob = self._encode_vec(query_vector)
            vec_ids = (
                self._vec_search_partitioned("episodes_vec", "episode_id", qblob, allowed_scopes, k=pool_k)
                if qblob is not None
                else []
            )
            fused = _rrf_fuse(fts_ids, vec_ids, rrf_k=self.rrf_k)
            if not fused:
                return []
            ordered_ids = [eid for eid, _ in fused]
            id_ph = ",".join("?" for _ in ordered_ids)
            by_id = {
                int(r["id"]): dict(r)
                for r in self._conn.execute(
                    f"SELECT * FROM episodes WHERE id IN ({id_ph}) AND invalid_at IS NULL AND scope IN ({placeholders})",
                    (*ordered_ids, *scope_args),
                ).fetchall()
            }
            scored: list[dict[str, Any]] = []
            for eid, score in fused:
                item = by_id.get(eid)
                if item is None:
                    continue
                eff = compute_fademem_strength(
                    tier="T1",
                    ts=float(item.get("ts") or 0.0),
                    last_accessed_ts=float(item.get("last_accessed_ts") or item.get("ts") or 0.0),
                    importance=float(item.get("importance") if item.get("importance") is not None else 0.75),
                    protected=False,
                    strength=float(item.get("strength") if item.get("strength") is not None else 1.0),
                    now=cur_now,
                )
                state = classify_fademem_state(eff, protected=False)
                if state == "silent":
                    continue
                if state == "dormant" and not include_dormant:
                    continue
                item["effective_strength"] = round(eff, 4)
                item["fademem_state"] = state
                item["rrf_score"] = round(score * (0.75 + 0.25 * eff), 6)
                scored.append(item)
            scored.sort(key=lambda it: float(it.get("rrf_score") or 0.0), reverse=True)
            return scored[:limit]

    def reinforce_episode(
        self,
        episode_id: int,
        *,
        now: float | None = None,
        cooldown_sec: float = RECALL_REINFORCE_COOLDOWN_SEC,
    ) -> bool:
        cur = time.time() if now is None else float(now)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM episodes WHERE id = ? AND invalid_at IS NULL",
                (int(episode_id),),
            ).fetchone()
            if row is None:
                return False
            last_acc = float(row["last_accessed_ts"] or row["ts"] or 0.0)
            if last_acc > 0 and (cur - last_acc) < cooldown_sec:
                return False
            eff = compute_fademem_strength(
                tier="T1",
                ts=float(row["ts"] or 0.0),
                last_accessed_ts=last_acc,
                importance=float(row["importance"] or 0.75),
                protected=False,
                strength=float(row["strength"] if row["strength"] is not None else 1.0),
                now=cur,
            )
            new_strength = reinforce_fademem_strength(eff, int(row["access_count"] or 0))
            with self._conn:
                self._conn.execute(
                    "UPDATE episodes SET strength = ?, access_count = access_count + 1, last_accessed_ts = ? WHERE id = ?",
                    (new_strength, cur, int(episode_id)),
                )
            return True

    def invalidate_episode(self, episode_id: int, *, reason: str, ts: float | None = None) -> bool:
        now_ts = float(ts if ts is not None else time.time())
        with self._lock:
            with self._conn:
                cur = self._conn.execute(
                    "UPDATE episodes SET invalid_at = ?, invalidation_reason = ? WHERE id = ? AND invalid_at IS NULL",
                    (now_ts, reason, int(episode_id)),
                )
                if self.vec_ready and cur.rowcount > 0:
                    self._conn.execute("DELETE FROM episodes_vec WHERE episode_id = ?", (int(episode_id),))
                return cur.rowcount > 0

    # --- Player Relations & StoryArc API ------------------------------------

    def get_player_relation(self, player_key: str) -> dict[str, Any] | None:
        key = (player_key or "").strip().lower()
        if not key:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM player_relations WHERE player_key = ?",
                (key,),
            ).fetchone()
            if row is None:
                return None
            out = dict(row)
            try:
                out["labels"] = [str(x) for x in json.loads(out.get("labels") or "[]")][:3]
            except Exception:
                out["labels"] = []
            return out

    def list_player_relations(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM player_relations ORDER BY updated_at DESC").fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                item = dict(r)
                try:
                    item["labels"] = [str(x) for x in json.loads(item.get("labels") or "[]")][:3]
                except Exception:
                    item["labels"] = []
                out.append(item)
            return out

    def upsert_player_relation(
        self,
        *,
        player_key: str,
        display_name: str,
        respect: float,
        annoyance: float,
        trust: float,
        labels: list[str] | None = None,
        updated_at: float | None = None,
    ) -> dict[str, Any]:
        key = (player_key or display_name or "").strip().lower()
        name = (display_name or key).strip()
        ts_val = float(updated_at if updated_at is not None else time.time())
        r_clamped = round(max(0.0, min(1.0, float(respect))), 4)
        a_clamped = round(max(0.0, min(1.0, float(annoyance))), 4)
        t_clamped = round(max(0.0, min(1.0, float(trust))), 4)
        clean_labels = []
        for lb in (labels or []):
            s = str(lb).strip()
            if s and s not in clean_labels:
                clean_labels.append(s)
            if len(clean_labels) >= 3:
                break
        labels_json = json.dumps(clean_labels, ensure_ascii=False)
        with self._lock:
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO player_relations(
                        player_key, display_name, respect, annoyance, trust, labels, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(player_key) DO UPDATE SET
                        display_name = excluded.display_name,
                        respect = excluded.respect,
                        annoyance = excluded.annoyance,
                        trust = excluded.trust,
                        labels = excluded.labels,
                        updated_at = excluded.updated_at
                    """,
                    (key, name, r_clamped, a_clamped, t_clamped, labels_json, ts_val),
                )
        return {
            "player_key": key,
            "display_name": name,
            "respect": r_clamped,
            "annoyance": a_clamped,
            "trust": t_clamped,
            "labels": clean_labels,
            "updated_at": ts_val,
        }

    def set_player_labels(self, player: str, labels: list[str]) -> list[str]:
        key = (player or "").strip().lower()
        if not key:
            return []
        existing = self.get_player_relation(key)
        res = self.upsert_player_relation(
            player_key=key,
            display_name=(existing["display_name"] if existing else player.strip()),
            respect=float(existing["respect"]) if existing else 0.5,
            annoyance=float(existing["annoyance"]) if existing else 0.2,
            trust=float(existing["trust"]) if existing else 0.5,
            labels=labels[:3],
        )
        return res["labels"]

    def apply_relation_baseline_decay(self, *, now: float | None = None, half_life_days: float = 14.0) -> int:
        cur = time.time() if now is None else float(now)
        hl_sec = max(86400.0, float(half_life_days) * 86400.0)
        updated = 0
        with self._lock:
            rows = self._conn.execute("SELECT * FROM player_relations").fetchall()
            with self._conn:
                for row in rows:
                    last_ts = float(row["updated_at"] or cur)
                    age = max(0.0, cur - last_ts)
                    if age < 3600.0:
                        continue
                    keep = 0.5 ** (age / hl_sec)
                    r_new = round(0.5 + (float(row["respect"]) - 0.5) * keep, 4)
                    a_new = round(0.2 + (float(row["annoyance"]) - 0.2) * keep, 4)
                    t_new = round(0.5 + (float(row["trust"]) - 0.5) * keep, 4)
                    self._conn.execute(
                        "UPDATE player_relations SET respect = ?, annoyance = ?, trust = ?, updated_at = ? "
                        "WHERE player_key = ?",
                        (r_new, a_new, t_new, cur, row["player_key"]),
                    )
                    updated += 1
        return updated

    def get_story_arc(self, arc_key: str = "main") -> str:
        with self._lock:
            row = self._conn.execute(
                "SELECT summary FROM story_arc WHERE arc_key = ?",
                (arc_key or "main",),
            ).fetchone()
            return str(row["summary"] or "").strip() if row else ""

    def set_story_arc(self, summary: str, arc_key: str = "main", ts: float | None = None) -> str:
        lines = [ln.strip() for ln in (summary or "").splitlines() if ln.strip()][:5]
        capped = "\n".join(lines)
        now_ts = float(ts if ts is not None else time.time())
        with self._lock:
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO story_arc(arc_key, summary, updated_at) VALUES (?, ?, ?)
                    ON CONFLICT(arc_key) DO UPDATE SET
                        summary = excluded.summary,
                        updated_at = excluded.updated_at
                    """,
                    (arc_key or "main", capped, now_ts),
                )
        return capped

    def history_page(
        self,
        *,
        scope: str,
        limit: int = 100,
        before_id: int | None = None,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Return paginated ascending history rows for one exact scope + has_more flag."""
        clamped = max(1, min(int(limit), 200))
        with self._lock:
            if before_id is not None and int(before_id) > 0:
                rows = self._conn.execute(
                    "SELECT * FROM history WHERE scope = ? AND id < ? ORDER BY id DESC LIMIT ?",
                    (scope, int(before_id), clamped + 1),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM history WHERE scope = ? ORDER BY id DESC LIMIT ?",
                    (scope, clamped + 1),
                ).fetchall()
        has_more = len(rows) > clamped
        trimmed = rows[:clamped]
        return [dict(r) for r in reversed(trimmed)], has_more

    def search_history(
        self,
        query: str,
        *,
        query_vector: list[float] | None,
        allowed_scopes: set[str],
        limit: int = 3,
    ) -> list[dict[str, Any]]:
        if not allowed_scopes:
            return []
        pool_k = max(limit * 3, 12)
        expr = fts5_query_expr(query)
        placeholders = ",".join("?" for _ in allowed_scopes)
        scope_args = tuple(sorted(allowed_scopes))

        with self._lock:
            fts_ids: list[int] = []
            if expr:
                rows = self._conn.execute(
                    f"""
                    SELECT h.id
                    FROM history_fts
                    JOIN history h ON h.id = history_fts.rowid
                    WHERE history_fts MATCH ? AND h.scope IN ({placeholders})
                    ORDER BY history_fts.rank
                    LIMIT ?
                    """,
                    (expr, *scope_args, pool_k),
                ).fetchall()
                fts_ids = [int(r["id"]) for r in rows]

            qblob = self._encode_vec(query_vector)
            vec_ids = (
                self._vec_search_partitioned("history_vec", "turn_id", qblob, allowed_scopes, k=pool_k)
                if qblob is not None
                else []
            )
            fused = _rrf_fuse(fts_ids, vec_ids, rrf_k=self.rrf_k)
            if not fused:
                return []
            ordered_ids = [tid for tid, _ in fused]
            id_ph = ",".join("?" for _ in ordered_ids)
            by_id = {
                int(r["id"]): dict(r)
                for r in self._conn.execute(
                    f"SELECT * FROM history WHERE id IN ({id_ph}) AND scope IN ({placeholders})",
                    (*ordered_ids, *scope_args),
                ).fetchall()
            }
            now = time.time()
            out: list[dict[str, Any]] = []
            for tid, score in fused:
                item = by_id.get(tid)
                if item is not None:
                    decayed = _apply_recency_decay(score, float(item.get("ts") or now), now, 300.0)
                    item["score"] = round(decayed, 6)
                    out.append(item)
            out.sort(key=lambda d: -d["score"])
            return out[:limit]

    # --- Lore API -----------------------------------------------------------

    def lore_count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM lore_chunks").fetchone()
            return int(row[0]) if row else 0

    def get_lore_hashes(self) -> dict[str, tuple[int, str]]:
        with self._lock:
            rows = self._conn.execute("SELECT id, chunk_id, content_hash FROM lore_chunks").fetchall()
            return {str(r["chunk_id"]): (int(r["id"]), str(r["content_hash"])) for r in rows}

    def upsert_lore_chunk(
        self,
        *,
        chunk_id: str,
        source: str,
        title: str,
        text: str,
        content_hash: str,
        embedding: list[float] | None = None,
    ) -> int:
        blob = self._encode_vec(embedding)
        with self._lock:
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO lore_chunks(chunk_id, source, title, text, content_hash)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(chunk_id) DO UPDATE SET
                        source = excluded.source,
                        title = excluded.title,
                        text = excluded.text,
                        content_hash = excluded.content_hash
                    """,
                    (chunk_id, source, title, text, content_hash),
                )
                row = self._conn.execute("SELECT id FROM lore_chunks WHERE chunk_id = ?", (chunk_id,)).fetchone()
                cid = int(row["id"])
                if self.vec_ready and blob is not None:
                    self._conn.execute("DELETE FROM lore_vec WHERE chunk_rowid = ?", (cid,))
                    self._conn.execute(
                        "INSERT INTO lore_vec(chunk_rowid, embedding) VALUES (?, ?)",
                        (cid, blob),
                    )
                return cid

    def delete_stale_lore(self, active_chunk_ids: set[str]) -> int:
        with self._lock:
            rows = self._conn.execute("SELECT id, chunk_id FROM lore_chunks").fetchall()
            stale_ids = [int(r["id"]) for r in rows if str(r["chunk_id"]) not in active_chunk_ids]
            if not stale_ids:
                return 0
            ph = ",".join("?" for _ in stale_ids)
            with self._conn:
                if self.vec_ready:
                    self._conn.execute(f"DELETE FROM lore_vec WHERE chunk_rowid IN ({ph})", stale_ids)
                self._conn.execute(f"DELETE FROM lore_chunks WHERE id IN ({ph})", stale_ids)
            return len(stale_ids)

    def search_lore(
        self,
        query: str,
        *,
        query_vector: list[float] | None,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        pool_k = max(limit * 3, 15)
        expr = fts5_query_expr(query)
        with self._lock:
            fts_ids: list[int] = []
            if expr:
                rows = self._conn.execute(
                    """
                    SELECT l.id
                    FROM lore_fts
                    JOIN lore_chunks l ON l.id = lore_fts.rowid
                    WHERE lore_fts MATCH ?
                    ORDER BY lore_fts.rank
                    LIMIT ?
                    """,
                    (expr, pool_k),
                ).fetchall()
                fts_ids = [int(r["id"]) for r in rows]

            vec_ids: list[int] = []
            qblob = self._encode_vec(query_vector)
            if self.vec_ready and qblob is not None:
                vrows = self._conn.execute(
                    "SELECT chunk_rowid AS doc_id FROM lore_vec WHERE embedding MATCH ? AND k = ?",
                    (qblob, pool_k),
                ).fetchall()
                vec_ids = [int(r["doc_id"]) for r in vrows]

            fused = _rrf_fuse(fts_ids, vec_ids, rrf_k=self.rrf_k)
            if not fused:
                return []
            ordered_ids = [cid for cid, _ in fused]
            ph = ",".join("?" for _ in ordered_ids)
            by_id = {
                int(r["id"]): dict(r)
                for r in self._conn.execute(f"SELECT * FROM lore_chunks WHERE id IN ({ph})", ordered_ids).fetchall()
            }
            out: list[dict[str, Any]] = []
            for cid, score in fused:
                item = by_id.get(cid)
                if item is not None:
                    item["score"] = round(score, 6)
                    out.append(item)
                if len(out) >= limit:
                    break
            return out

    # --- Vision Memory API (Variant A: 50-JPEG disk buffer + permanent DB) --

    def vision_count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM vision_memory").fetchone()
            return int(row[0]) if row else 0

    def add_vision(
        self,
        *,
        player: str,
        scope: str,
        ts: float,
        biome: str = "",
        pos: list[int] | None = None,
        looking_at: str = "",
        caption: str = "",
        reply_hint: str = "",
        scene_text: str = "",
        jpeg_bytes: bytes | None = None,
        embedding: list[float] | None = None,
    ) -> int:
        blob = self._encode_vec(embedding)
        pos_json = json.dumps(pos) if pos else None
        with self._lock:
            image_file: str | None = None
            with self._conn:
                cur = self._conn.execute(
                    """
                    INSERT INTO vision_memory(
                        player, scope, ts, biome, pos_json, looking_at,
                        caption, reply_hint, scene_text, image_file
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        player,
                        scope,
                        ts,
                        biome or None,
                        pos_json,
                        looking_at or None,
                        caption or None,
                        reply_hint or None,
                        scene_text or None,
                        None,
                    ),
                )
                vid = int(cur.lastrowid)
                if jpeg_bytes:
                    self.frames_dir.mkdir(parents=True, exist_ok=True)
                    fname = f"v_{vid:06d}_{int(ts * 1000)}.jpg"
                    (self.frames_dir / fname).write_bytes(jpeg_bytes)
                    image_file = fname
                    self._conn.execute(
                        "UPDATE vision_memory SET image_file = ? WHERE id = ?",
                        (image_file, vid),
                    )
                if self.vec_ready and blob is not None:
                    self._conn.execute(
                        "INSERT INTO vision_vec(vision_id, scope, embedding) VALUES (?, ?, ?)",
                        (vid, scope, blob),
                    )
                self._prune_disk_frames_locked()
                return vid

    def set_vision_vector(self, vision_id: int, scope: str, embedding: list[float]) -> None:
        blob = self._encode_vec(embedding)
        if blob is None or not self.vec_ready:
            return
        with self._lock:
            with self._conn:
                self._conn.execute("DELETE FROM vision_vec WHERE vision_id = ?", (vision_id,))
                self._conn.execute(
                    "INSERT INTO vision_vec(vision_id, scope, embedding) VALUES (?, ?, ?)",
                    (vision_id, scope, blob),
                )

    def _prune_disk_frames_locked(self) -> None:
        rows = self._conn.execute(
            "SELECT id, image_file FROM vision_memory WHERE image_file IS NOT NULL ORDER BY ts ASC, id ASC"
        ).fetchall()
        excess = len(rows) - self.max_disk_frames
        if excess <= 0:
            return
        for r in rows[:excess]:
            fname = str(r["image_file"] or "")
            if fname:
                try:
                    (self.frames_dir / fname).unlink(missing_ok=True)
                except OSError:
                    pass
            self._conn.execute("UPDATE vision_memory SET image_file = NULL WHERE id = ?", (int(r["id"]),))

    def load_vision_image_bytes(self, image_file: str | None) -> bytes | None:
        if not image_file:
            return None
        path = self.frames_dir / image_file
        try:
            return path.read_bytes() if path.exists() else None
        except OSError:
            return None

    def search_vision(
        self,
        query: str,
        *,
        query_vector: list[float] | None,
        allowed_scopes: set[str],
        limit: int = 2,
    ) -> list[dict[str, Any]]:
        if not allowed_scopes:
            return []
        pool_k = max(limit * 3, 12)
        expr = fts5_query_expr(query)
        placeholders = ",".join("?" for _ in allowed_scopes)
        scope_args = tuple(sorted(allowed_scopes))

        with self._lock:
            fts_ids: list[int] = []
            if expr:
                rows = self._conn.execute(
                    f"""
                    SELECT v.id
                    FROM vision_fts
                    JOIN vision_memory v ON v.id = vision_fts.rowid
                    WHERE vision_fts MATCH ? AND v.scope IN ({placeholders})
                    ORDER BY vision_fts.rank
                    LIMIT ?
                    """,
                    (expr, *scope_args, pool_k),
                ).fetchall()
                fts_ids = [int(r["id"]) for r in rows]

            qblob = self._encode_vec(query_vector)
            vec_ids = (
                self._vec_search_partitioned("vision_vec", "vision_id", qblob, allowed_scopes, k=pool_k)
                if qblob is not None
                else []
            )
            fused = _rrf_fuse(fts_ids, vec_ids, rrf_k=self.rrf_k)
            if not fused:
                return []
            ordered_ids = [vid for vid, _ in fused]
            ph = ",".join("?" for _ in ordered_ids)
            by_id = {
                int(r["id"]): dict(r)
                for r in self._conn.execute(
                    f"SELECT * FROM vision_memory WHERE id IN ({ph}) AND scope IN ({placeholders})",
                    (*ordered_ids, *scope_args),
                ).fetchall()
            }
            now = time.time()
            out: list[dict[str, Any]] = []
            for vid, score in fused:
                item = by_id.get(vid)
                if item is not None:
                    decayed = _apply_recency_decay(score, float(item.get("ts") or now), now, 600.0)
                    item["score"] = round(decayed, 6)
                    out.append(item)
            out.sort(key=lambda d: -d["score"])
            return out[:limit]

    def recent_vision(self, *, allowed_scopes: set[str], limit: int = 2) -> list[dict[str, Any]]:
        if not allowed_scopes:
            return []
        placeholders = ",".join("?" for _ in allowed_scopes)
        scope_args = tuple(sorted(allowed_scopes))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM vision_memory WHERE scope IN ({placeholders}) ORDER BY ts DESC, id DESC LIMIT ?",
                (*scope_args, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    # --- Resumable Backfill & Legacy JSON Migration -------------------------

    def backfill_missing_vectors(
        self,
        *,
        embed_text_fn: Callable[[list[str]], list[list[float]]],
        embed_vision_fn: Callable[[str, bytes | None], list[float]] | None = None,
        batch_size: int = 32,
    ) -> int:
        if not self.vec_ready or self.embedding_dims <= 0:
            return 0
        total = 0

        with self._lock:
            missing_facts = [
                dict(r)
                for r in self._conn.execute(
                    "SELECT id, text, scope FROM facts WHERE tier = 'T1' AND invalid_at IS NULL "
                    "AND id NOT IN (SELECT fact_id FROM facts_vec)"
                ).fetchall()
            ]
            missing_history = [
                dict(r)
                for r in self._conn.execute(
                    "SELECT id, text, scope FROM history WHERE scope = 'global' "
                    "AND id NOT IN (SELECT turn_id FROM history_vec)"
                ).fetchall()
            ]
            missing_lore = [
                dict(r)
                for r in self._conn.execute(
                    "SELECT id, text FROM lore_chunks WHERE id NOT IN (SELECT chunk_rowid FROM lore_vec)"
                ).fetchall()
            ]
            missing_vision = [
                dict(r)
                for r in self._conn.execute(
                    "SELECT id, scope, looking_at, caption, reply_hint, scene_text, image_file "
                    "FROM vision_memory WHERE id NOT IN (SELECT vision_id FROM vision_vec)"
                ).fetchall()
            ]

        for rows, tbl, id_col, has_scope in (
            (missing_facts, "facts_vec", "fact_id", True),
            (missing_history, "history_vec", "turn_id", True),
            (missing_lore, "lore_vec", "chunk_rowid", False),
        ):
            for i in range(0, len(rows), batch_size):
                chunk = rows[i : i + batch_size]
                vecs = embed_text_fn([str(r["text"]) for r in chunk])
                if len(vecs) != len(chunk):
                    continue
                with self._lock:
                    with self._conn:
                        for row, vec in zip(chunk, vecs, strict=False):
                            blob = self._encode_vec(vec)
                            if blob is None:
                                continue
                            rid = int(row["id"])
                            self._conn.execute(f"DELETE FROM {tbl} WHERE {id_col} = ?", (rid,))
                            if has_scope:
                                self._conn.execute(
                                    f"INSERT INTO {tbl}({id_col}, scope, embedding) VALUES (?, ?, ?)",
                                    (rid, str(row["scope"]), blob),
                                )
                            else:
                                self._conn.execute(
                                    f"INSERT INTO {tbl}({id_col}, embedding) VALUES (?, ?)",
                                    (rid, blob),
                                )
                            total += 1

        if embed_vision_fn is not None:
            for row in missing_vision:
                desc = " | ".join(
                    p
                    for p in (
                        row.get("caption") or "",
                        row.get("reply_hint") or "",
                        row.get("looking_at") or "",
                        row.get("scene_text") or "",
                    )
                    if p
                )
                img = self.load_vision_image_bytes(row.get("image_file"))
                vec = embed_vision_fn(desc, img)
                blob = self._encode_vec(vec)
                if blob is not None:
                    vid = int(row["id"])
                    with self._lock:
                        with self._conn:
                            self._conn.execute("DELETE FROM vision_vec WHERE vision_id = ?", (vid,))
                            self._conn.execute(
                                "INSERT INTO vision_vec(vision_id, scope, embedding) VALUES (?, ?, ?)",
                                (vid, str(row["scope"]), blob),
                            )
                            total += 1

        self.meta_set("reembed_in_progress", "0")
        return total

    def migrate_legacy_json(
        self,
        *,
        facts_json: Path | None,
        history_json: Path | None,
        norm_fn: Callable[[str], str],
        scope_fn: Callable[[str | None], str],
    ) -> dict[str, int]:
        counts = {"facts": 0, "history": 0}
        with self._lock:
            if facts_json and facts_json.exists():
                existing_f = self._conn.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
                if existing_f == 0:
                    try:
                        raw = json.loads(facts_json.read_text(encoding="utf-8"))
                    except Exception:
                        raw = []
                    for item in raw if isinstance(raw, list) else []:
                        if not isinstance(item, dict) or not str(item.get("text") or "").strip():
                            continue
                        txt = str(item["text"]).strip()
                        self.upsert_fact(
                            text=txt,
                            norm_key=norm_fn(txt),
                            origin=str(item.get("origin") or "auto"),
                            subject=item.get("subject"),
                            source_player=item.get("source_player"),
                            ts=float(item.get("ts") or time.time()),
                            tier=str(item.get("tier") or "T2"),
                            tag=str(item.get("tag") or "Факт"),
                            confirmations=int(item.get("confirmations") or 1),
                            valid_at=float(item.get("valid_at") or item.get("ts") or time.time()),
                            invalid_at=item.get("invalid_at"),
                            invalidation_reason=item.get("invalidation_reason"),
                            scope=scope_fn(item.get("scope")),
                        )
                        counts["facts"] += 1
                    bak = facts_json.with_suffix(".json.bak")
                    if not bak.exists():
                        bak.write_bytes(facts_json.read_bytes())

            if history_json and history_json.exists():
                existing_h = self._conn.execute("SELECT COUNT(*) FROM history").fetchone()[0]
                if existing_h == 0:
                    try:
                        raw_h = json.loads(history_json.read_text(encoding="utf-8"))
                    except Exception:
                        raw_h = []
                    with self._conn:
                        for item in raw_h if isinstance(raw_h, list) else []:
                            if not isinstance(item, dict) or not str(item.get("text") or "").strip():
                                continue
                            self._conn.execute(
                                "INSERT INTO history(role, text, player, event_type, ts, scope) VALUES (?, ?, ?, ?, ?, ?)",
                                (
                                    str(item.get("role") or "event"),
                                    str(item["text"]).strip(),
                                    item.get("player"),
                                    item.get("event_type"),
                                    float(item.get("ts") or time.time()),
                                    scope_fn(item.get("scope")),
                                ),
                            )
                            counts["history"] += 1
                    bak_h = history_json.with_suffix(".json.bak")
                    if not bak_h.exists():
                        bak_h.write_bytes(history_json.read_bytes())
            if self.vec_ready and (counts["facts"] > 0 or counts["history"] > 0):
                self._conn.execute(
                    "INSERT INTO meta(key, value) VALUES('reembed_in_progress', '1') "
                    "ON CONFLICT(key) DO UPDATE SET value='1'"
                )
        return counts

    # ── Pending world interventions (SkyExecutor delayed / conditional queue) ──

    def add_pending_intervention(
        self,
        *,
        requester: str,
        target: str,
        effect_id: str | None = None,
        kind: str = "prank",
        trigger_type: str = "after_time",
        trigger_param: str = "",
        fire_after_ts: float = 0.0,
        expires_ts: float = 0.0,
        reveal_requester: bool = False,
        note: str | None = None,
        max_active_per_requester: int = 2,
        now: float | None = None,
    ) -> dict[str, Any]:
        ts = float(time.time() if now is None else now)
        req_clean = (requester or "").strip()
        tgt_clean = (target or "").strip()
        if not req_clean or not tgt_clean:
            return {"ok": False, "reason": "invalid_players"}
        exp = float(expires_ts) if expires_ts > 0.0 else (ts + 7200.0)
        fire_at = float(fire_after_ts) if fire_after_ts > 0.0 else ts
        note_clean = (note or "").strip()[:220]
        with self._lock:
            self.prune_expired_pending(now=ts)
            cnt_row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM pending_interventions "
                "WHERE lower(requester) = lower(?) AND status = 'pending'",
                (req_clean,),
            ).fetchone()
            active_cnt = int(cnt_row["cnt"]) if cnt_row else 0
            if active_cnt >= max(1, int(max_active_per_requester)):
                return {"ok": False, "reason": "queue_full", "active_count": active_cnt}
            with self._conn:
                cur = self._conn.execute(
                    """
                    INSERT INTO pending_interventions(
                        requester, target, effect_id, kind, trigger_type, trigger_param,
                        fire_after_ts, created_ts, expires_ts, status, reveal_requester, note
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                    """,
                    (
                        req_clean,
                        tgt_clean,
                        (effect_id or None),
                        (kind or "prank").strip() or "prank",
                        (trigger_type or "after_time").strip() or "after_time",
                        (trigger_param or "").strip(),
                        fire_at,
                        ts,
                        exp,
                        1 if reveal_requester else 0,
                        note_clean,
                    ),
                )
                row_id = int(cur.lastrowid or 0)
            return {
                "ok": True,
                "id": row_id,
                "requester": req_clean,
                "target": tgt_clean,
                "effect_id": effect_id,
                "trigger_type": trigger_type,
                "fire_after_ts": fire_at,
                "expires_ts": exp,
            }

    def list_pending_interventions(self, *, status: str | None = "pending") -> list[dict[str, Any]]:
        with self._lock:
            if status:
                rows = self._conn.execute(
                    "SELECT * FROM pending_interventions WHERE status = ? ORDER BY created_ts ASC, id ASC",
                    (status,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM pending_interventions ORDER BY created_ts ASC, id ASC"
                ).fetchall()
            return [
                {
                    "id": int(r["id"]),
                    "requester": str(r["requester"]),
                    "target": str(r["target"]),
                    "effect_id": str(r["effect_id"]) if r["effect_id"] else None,
                    "kind": str(r["kind"]),
                    "trigger_type": str(r["trigger_type"]),
                    "trigger_param": str(r["trigger_param"] or ""),
                    "fire_after_ts": float(r["fire_after_ts"]),
                    "created_ts": float(r["created_ts"]),
                    "expires_ts": float(r["expires_ts"]),
                    "status": str(r["status"]),
                    "reveal_requester": bool(r["reveal_requester"]),
                    "note": str(r["note"] or ""),
                }
                for r in rows
            ]

    def mark_pending_status(self, row_id: int, status: str) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE pending_interventions SET status = ? WHERE id = ?",
                (str(status), int(row_id)),
            )
            return cur.rowcount > 0

    def prune_expired_pending(self, *, now: float | None = None) -> int:
        ts = float(time.time() if now is None else now)
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE pending_interventions SET status = 'expired' WHERE status = 'pending' AND expires_ts <= ?",
                (ts,),
            )
            return int(cur.rowcount or 0)

    def cancel_pending_for_requester(self, requester: str) -> int:
        req = (requester or "").strip()
        if not req:
            return 0
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE pending_interventions SET status = 'cancelled' "
                "WHERE status = 'pending' AND lower(requester) = lower(?)",
                (req,),
            )
            return int(cur.rowcount or 0)
