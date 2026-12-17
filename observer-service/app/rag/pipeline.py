"""Сборка контекста памяти и lifecycle единого SQLite memory.db (FTS5 + sqlite-vec RRF)."""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from app.rag.dream import DreamEngine
from app.rag.embeddings import (
    embed_multimodal,
    embed_query,
    embed_texts,
    embedding_fingerprint,
    embeddings_configured,
    get_embedding_spec,
)
from app.rag.facts import GLOBAL_SCOPE, FactStore, _normalize, normalize_scope
from app.rag.ingest import ingest_knowledge
from app.rag.retriever import Retriever, RetrieverProtocol, is_archive_vision_recall, should_use_semantic_vector
from app.rag.session import SessionMemory
from app.rag.settings import get_rag_settings
from app.rag.sqlite_store import SqliteMemoryStore

logger = logging.getLogger("observer.rag.pipeline")


@dataclass
class RagContext:
    enabled: bool
    block: str
    lore_hits: int
    memory_hits: int
    fact_count: int


class RagPipeline:
    def __init__(self) -> None:
        self.settings = get_rag_settings()
        self.store: SqliteMemoryStore | None = None
        self.facts: FactStore | None = None
        self.session: SessionMemory | None = None
        self.retriever: RetrieverProtocol | None = None
        self.dream_engine: DreamEngine | None = None
        self.last_activity_ts: float = 0.0
        self.ready = False
        self.semantic_ready = False
        self.last_error: str | None = None
        self._vec_executor: ThreadPoolExecutor | None = None
        self._backfill_thread: threading.Thread | None = None

    def _ensure_vec_executor(self) -> ThreadPoolExecutor:
        if self._vec_executor is None:
            self._vec_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rag-vec-write")
        return self._vec_executor

    def _schedule_fact_vector(self, fact_id: int, text: str, scope: str) -> None:
        if not self.semantic_ready or self.store is None or not self.store.vec_ready:
            return
        store = self.store

        def _work() -> None:
            try:
                vec = embed_query(text[:2000])
                if vec:
                    store.set_fact_vector(fact_id, scope, vec)
            except Exception:
                logger.exception("Async fact vector write failed (fact_id=%s)", fact_id)

        self._ensure_vec_executor().submit(_work)

    def _schedule_history_vector(self, turn_id: int, text: str, scope: str) -> None:
        if not self.semantic_ready or self.store is None or not self.store.vec_ready:
            return
        store = self.store

        def _work() -> None:
            try:
                vec = embed_query(text[:2000])
                if vec:
                    store.set_history_vector(turn_id, scope, vec)
            except Exception:
                logger.exception("Async history vector write failed (turn_id=%s)", turn_id)

        self._ensure_vec_executor().submit(_work)

    def _schedule_vision_vector(
        self,
        vision_id: int,
        scope: str,
        embed_text: str,
        jpeg_bytes: bytes | None,
    ) -> None:
        if not self.semantic_ready or self.store is None or not self.store.vec_ready:
            return
        store = self.store

        def _work() -> None:
            vec: list[float] = []
            try:
                vec = embed_multimodal(embed_text, image_bytes=jpeg_bytes)
            except Exception:
                logger.warning("Multimodal vision embed failed (vision_id=%s) — falling back to text embedding", vision_id)
                if embed_text.strip():
                    try:
                        vec = embed_query(embed_text[:2000])
                    except Exception:
                        logger.exception("Fallback text vision vector write failed (vision_id=%s)", vision_id)
                        return
            if vec:
                try:
                    store.set_vision_vector(vision_id, scope, vec)
                except Exception:
                    logger.exception("Failed saving vision vector (vision_id=%s)", vision_id)

        self._ensure_vec_executor().submit(_work)

    def _start_backfill_async(self) -> None:
        if not self.semantic_ready or self.store is None or not self.store.vec_ready:
            return
        store = self.store
        if self._backfill_thread is not None and self._backfill_thread.is_alive():
            return

        def _runner() -> None:
            try:
                updated = store.backfill_missing_vectors(
                    embed_text_fn=lambda texts: embed_texts(texts),
                    embed_vision_fn=lambda text, img: embed_multimodal(text, image_bytes=img),
                )
                logger.info("Background vector backfill complete: updated=%s", updated)
            except Exception:
                logger.exception("Background vector backfill failed")

        self._backfill_thread = threading.Thread(
            target=_runner,
            name="rag-backfill",
            daemon=True,
        )
        self._backfill_thread.start()

    def startup(self, *, dream_router: Any = None) -> None:
        self.settings = get_rag_settings()
        mem_dir = self.settings.memory_dir
        mem_dir.mkdir(parents=True, exist_ok=True)

        spec = get_embedding_spec()
        want_vec = bool(
            self.settings.enabled
            and self.settings.sqlite_vec_enabled
            and embeddings_configured()
            and spec.provider != "none"
            and spec.dims > 0
        )

        try:
            store = SqliteMemoryStore(
                mem_dir / "memory.db",
                embedding_fingerprint=embedding_fingerprint(),
                embedding_dims=spec.dims if want_vec else 0,
                vec_enabled=want_vec,
                rrf_k=self.settings.rrf_k,
                frames_dir=mem_dir / "vision_frames",
                max_disk_frames=self.settings.vision_max_disk_frames,
            )
            store.migrate_legacy_json(
                facts_json=mem_dir / "facts.json",
                history_json=mem_dir / "history.json",
                norm_fn=_normalize,
                scope_fn=normalize_scope,
            )
            self.store = store
            self.semantic_ready = bool(want_vec and store.vec_ready)
            self.facts = FactStore(
                mem_dir / "facts.json",
                store=store,
                settings=self.settings,
                on_vector_write=self._schedule_fact_vector,
            )
            self.session = SessionMemory(
                store=store,
                settings=self.settings,
                persist_path=mem_dir / "history.json",
                on_vector_write=self._schedule_history_vector,
            )
            self.dream_engine = DreamEngine(
                self.facts,
                mem_dir / "dream_history",
                router=dream_router,
            )
            self.retriever = Retriever(store, self.settings)
            self.ready = True
            self.last_error = None
            logger.info(
                "Memory ready (SQLite WAL): facts=%s vec=%s provider=%s dir=%s",
                self.facts.count(),
                self.semantic_ready,
                spec.provider,
                mem_dir,
            )
        except Exception as exc:
            self.ready = False
            self.semantic_ready = False
            self.last_error = f"sqlite memory: {type(exc).__name__}: {exc}"
            logger.exception("SQLite memory startup failed")
            return

        # Index knowledge/*.md (FTS5 always; vectors only if semantic_ready)
        try:
            ingest_knowledge(
                self.store,
                self.settings,
                force=self.settings.reindex_on_startup,
                embed_enabled=self.semantic_ready,
            )
        except Exception as exc:
            self.last_error = f"lore ingest: {type(exc).__name__}: {exc}"
            logger.exception("Lore ingest failed — FTS5/facts remain active")

        if self.semantic_ready and self.store.meta_get("reembed_in_progress") == "1":
            self._start_backfill_async()

    def shutdown(self) -> None:
        if self._vec_executor is not None:
            self._vec_executor.shutdown(wait=True, cancel_futures=False)
            self._vec_executor = None
        if self.store is not None:
            self.store.close()
            self.store = None
        self.ready = False
        self.semantic_ready = False

    def build_context(self, query: str, *, scope: str = GLOBAL_SCOPE) -> RagContext:
        if not self.ready:
            return RagContext(enabled=False, block="", lore_hits=0, memory_hits=0, fact_count=0)

        resolved_scope = normalize_scope(scope)
        allowed_scopes = {GLOBAL_SCOPE} if resolved_scope == GLOBAL_SCOPE else {GLOBAL_SCOPE, resolved_scope}

        parts: list[str] = []
        lore_hits = 0
        memory_hits = 0
        fact_count = 0
        rendered_fact_texts: set[str] = set()

        # 1) Active durable T1 facts (keyword/stem + strict scope filter + private priority)
        if self.facts is not None:
            fact_count = self.facts.count()
            selected_facts = self.facts.select_for_prompt(query=query, allowed_scopes=allowed_scopes)
            fact_block = self.facts.as_prompt_block(query=query, allowed_scopes=allowed_scopes)
            if fact_block:
                parts.append(fact_block)
            for f in selected_facts:
                rendered_fact_texts.add(f.text.strip().lower())

        # 2) Unified SQLite FTS5 (+ optional sqlite-vec RRF when semantic_ready & adaptive gate)
        if self.retriever is not None:
            try:
                result = self.retriever.retrieve(
                    query,
                    scope=resolved_scope,
                    allow_vector=self.semantic_ready,
                    include_vision_archive=is_archive_vision_recall(query),
                )
                lore_hits = len(result.lore)
                memory_hits = len(result.memory)
                retrieved = result.as_prompt_block(exclude_fact_texts=rendered_fact_texts)
                if retrieved:
                    parts.append(retrieved)
            except Exception:
                logger.exception("Hybrid SQLite retrieve failed")

        # 3) Rolling session history (isolated by scope)
        if self.session is not None:
            recent = self.session.as_prompt_block(scope=resolved_scope)
            if recent:
                parts.append(recent)
            observer_lines = self.session.recent_observer_lines(5, scope=resolved_scope)
            if observer_lines:
                joined = " | ".join(observer_lines)
                parts.append(
                    "Твои недавние реплики (не повторяй формулировки и ритм):\n" + joined
                )

        return RagContext(
            enabled=True,
            block="\n\n".join(parts).strip(),
            lore_hits=lore_hits,
            memory_hits=memory_hits,
            fact_count=fact_count,
        )

    def find_similar_facts(self, text: str, *, scope: str = GLOBAL_SCOPE, limit: int = 3) -> list[str]:
        """Find top active T1 facts in exact scope for write-time conflict detection."""
        if not self.ready or self.facts is None or limit <= 0:
            return []
        resolved_scope = normalize_scope(scope)
        out: list[str] = []
        seen: set[str] = set()
        if self.store is not None:
            qvec: list[float] | None = None
            if self.semantic_ready and self.store.vec_ready:
                try:
                    qvec = embed_query((text or "")[:2000]) or None
                except Exception:
                    qvec = None
            try:
                hits = self.store.search_facts(
                    text,
                    query_vector=qvec,
                    allowed_scopes={resolved_scope},
                    limit=limit,
                )
                for hit in hits:
                    ft = str(hit.get("text") or "").strip()
                    if ft and ft not in seen:
                        seen.add(ft)
                        out.append(ft)
            except Exception:
                logger.exception("store.search_facts failed during conflict lookup")

        for f in self.facts.find_similar_active(text, scope=resolved_scope, limit=limit):
            if f.text and f.text not in seen:
                seen.add(f.text)
                out.append(f.text)
            if len(out) >= limit:
                break
        return out[:limit]

    def invalidate_fact(self, text: str, *, reason: str = "superseded", scope: str = GLOBAL_SCOPE) -> bool:
        if not self.ready or self.facts is None:
            return False
        return self.facts.invalidate(text, reason=reason, scope=scope)

    def touch_activity(self) -> None:
        self.last_activity_ts = time.time()

    def remember_fact(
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
        if not self.ready or self.facts is None:
            return False
        self.touch_activity()
        return self.facts.remember(
            text,
            origin=origin,
            subject=subject,
            player=player,
            tier=tier,
            tag=tag,
            scope=scope,
        )

    def remember_events(self, events: list[Any], *, scope: str = GLOBAL_SCOPE) -> None:
        if not self.ready or self.session is None:
            return
        from app.bog_a import format_game_event

        resolved_scope = normalize_scope(scope)
        self.touch_activity()
        for ev in events:
            etype = getattr(ev, "type", "?")
            player = getattr(ev, "player", None)
            payload = getattr(ev, "payload", {}) or {}
            text, _ = format_game_event(etype, player, payload if isinstance(payload, dict) else {})
            persist = (
                self.semantic_ready
                and etype
                in {
                    "chat",
                    "death",
                    "advancement",
                    "dimension",
                    "player_report",
                    "tilt_discharge",
                    "quest_milestone",
                }
            )
            self.session.add(
                "event",
                text,
                player=player,
                event_type=etype,
                persist_vector=persist,
                scope=resolved_scope,
            )

    def remember_observer_reply(self, comment: str, *, scope: str = GLOBAL_SCOPE) -> None:
        if not self.ready or self.session is None:
            return
        resolved_scope = normalize_scope(scope)
        self.session.add(
            "observer",
            comment,
            persist_vector=self.semantic_ready,
            scope=resolved_scope,
        )

    def remember_vision(
        self,
        *,
        player: str,
        scope: str = GLOBAL_SCOPE,
        biome: str = "",
        pos: Any = None,
        looking_at: str = "",
        caption: str = "",
        reply_hint: str = "",
        scene_text: str = "",
        jpeg_bytes: bytes | None = None,
    ) -> int:
        if not self.ready or self.store is None:
            return 0
        resolved_scope = normalize_scope(scope)
        self.touch_activity()
        vision_id = self.store.add_vision(
            player=player,
            scope=resolved_scope,
            ts=time.time(),
            biome=biome,
            pos=pos,
            looking_at=looking_at,
            caption=caption,
            reply_hint=reply_hint,
            scene_text=scene_text,
            jpeg_bytes=jpeg_bytes,
            embedding=None,
        )
        if vision_id and self.semantic_ready and self.store.vec_ready:
            embed_text = "\n".join(p for p in (caption, looking_at, scene_text) if p).strip()
            self._schedule_vision_vector(vision_id, resolved_scope, embed_text, jpeg_bytes)
        return vision_id

    def search_vision_memory(
        self,
        query: str,
        *,
        scope: str = GLOBAL_SCOPE,
        limit: int = 2,
    ) -> list[dict[str, Any]]:
        if not self.ready or self.store is None:
            return []
        resolved_scope = normalize_scope(scope)
        allowed_scopes = {GLOBAL_SCOPE} if resolved_scope == GLOBAL_SCOPE else {GLOBAL_SCOPE, resolved_scope}
        query_vector: list[float] | None = None
        if self.semantic_ready and self.store.vec_ready:
            spec = get_embedding_spec()
            if should_use_semantic_vector(query, spec.provider):
                try:
                    query_vector = embed_query(query[:2000]) or None
                except Exception:
                    logger.warning("Vision recall embed_query failed — failing open to FTS5")
        hits = self.store.search_vision(
            query,
            query_vector=query_vector,
            allowed_scopes=allowed_scopes,
            limit=limit,
        )
        if not hits and hasattr(self.store, "recent_vision"):
            return self.store.recent_vision(allowed_scopes=allowed_scopes, limit=limit)
        return hits


@lru_cache(maxsize=1)
def get_pipeline() -> RagPipeline:
    return RagPipeline()


def rag_status() -> dict:
    settings = get_rag_settings()
    pipe = get_pipeline()
    spec = get_embedding_spec()
    store = pipe.store
    sqlite_ready = bool(store is not None and store.ready)
    vec_ready = bool(store is not None and store.vec_ready)
    return {
        "memory_ready": pipe.ready,
        "sqlite_ready": sqlite_ready,
        "vec_ready": vec_ready,
        "fact_count": pipe.facts.count() if pipe.facts else 0,
        "t1_count": pipe.facts.count(tier="T1") if pipe.facts else 0,
        "t2_count": pipe.facts.count(tier="T2") if pipe.facts else 0,
        "dream_enabled": settings.dream_enabled,
        "dream_history_count": len(pipe.dream_engine.list_history()) if pipe.dream_engine else 0,
        "rag_enabled": settings.enabled,
        "semantic_ready": pipe.semantic_ready,
        "embeddings_configured": embeddings_configured(),
        "embedding_provider": spec.provider,
        "embedding_model": spec.model,
        "embedding_dims": spec.dims,
        "lore_chunks": store.lore_count() if sqlite_ready else 0,
        "vision_count": store.vision_count() if sqlite_ready else 0,
        "reembed_in_progress": bool(sqlite_ready and store.meta_get("reembed_in_progress") == "1"),
        "last_error": pipe.last_error,
    }
