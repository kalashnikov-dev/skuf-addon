"""Инкрементальная индексация knowledge/*.md в SQLite (FTS5 + sqlite-vec)."""

from __future__ import annotations

import hashlib
import logging

from app.rag.chunking import load_knowledge_chunks
from app.rag.embeddings import embed_texts, embeddings_configured
from app.rag.settings import RagSettings, get_rag_settings
from app.rag.sqlite_store import SqliteMemoryStore

logger = logging.getLogger("observer.rag.ingest")


def _chunk_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]


def ingest_knowledge(
    store: SqliteMemoryStore | None = None,
    settings: RagSettings | None = None,
    *,
    force: bool = False,
    embed_enabled: bool = True,
) -> dict:
    settings = settings or get_rag_settings()
    owns_store = store is None
    if store is None:
        from app.rag.embeddings import embedding_fingerprint, get_embedding_spec

        spec = get_embedding_spec()
        store = SqliteMemoryStore(
            settings.memory_dir / "memory.db",
            embedding_fingerprint=embedding_fingerprint(),
            embedding_dims=spec.dims,
            vec_enabled=settings.enabled and settings.sqlite_vec_enabled and embeddings_configured(),
            rrf_k=settings.rrf_k,
            frames_dir=settings.memory_dir / "vision_frames",
            max_disk_frames=settings.vision_max_disk_frames,
        )

    try:
        chunks = load_knowledge_chunks(
            settings.knowledge_dir,
            chunk_size=settings.chunk_size,
            chunk_overlap=settings.chunk_overlap,
        )
        if not chunks:
            logger.warning("No knowledge chunks in %s", settings.knowledge_dir)
            return {"status": "empty", "lore_chunks": 0, "chunks_upserted": 0}

        existing = store.get_lore_hashes()
        active_ids = {c.chunk_id for c in chunks}
        deleted = store.delete_stale_lore(active_ids)

        pending: list[tuple[Any, str]] = []
        for chunk in chunks:
            chash = _chunk_hash(chunk.text)
            prev = existing.get(chunk.chunk_id)
            if force or prev is None or prev[1] != chash:
                pending.append((chunk, chash))

        if not pending:
            logger.info("Lore chunks unchanged (%s total) — skip ingest", len(chunks))
            return {
                "status": "skipped",
                "lore_chunks": store.lore_count(),
                "chunks_upserted": 0,
                "chunks_deleted": deleted,
            }

        can_embed = bool(embed_enabled and store.vec_ready and embeddings_configured())
        batch_size = 16
        upserted = 0
        for i in range(0, len(pending), batch_size):
            batch = pending[i : i + batch_size]
            vectors: list[list[float]] | None = None
            if can_embed:
                try:
                    vectors = embed_texts([c.text for c, _ in batch])
                except Exception:
                    logger.exception("Lore embedding batch failed — storing text/FTS5 only")
                    vectors = None
            for idx, (chunk, chash) in enumerate(batch):
                vec = vectors[idx] if vectors and idx < len(vectors) else None
                store.upsert_lore_chunk(
                    chunk_id=chunk.chunk_id,
                    source=chunk.source,
                    title=chunk.title,
                    text=chunk.text,
                    content_hash=chash,
                    embedding=vec,
                )
                upserted += 1

        logger.info(
            "Lore ingest complete: upserted=%s deleted=%s total=%s vec=%s",
            upserted,
            deleted,
            store.lore_count(),
            can_embed,
        )
        return {
            "status": "ok",
            "lore_chunks": store.lore_count(),
            "chunks_upserted": upserted,
            "chunks_deleted": deleted,
        }
    finally:
        if owns_store:
            store.close()


if __name__ == "__main__":
    import sys
    from pathlib import Path
    from typing import Any  # noqa: F401
    from dotenv import load_dotenv

    logging.basicConfig(level=logging.INFO)
    root = Path(__file__).resolve().parent.parent.parent
    load_dotenv(root / ".env")
    sys.exit(0 if ingest_knowledge(force=True) else 1)
