"""Настройки RAG и SQLite-памяти из env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


def _strip(value: str | None) -> str:
    if not value:
        return ""
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1].strip()
    return value


def _bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _default_model_and_dims(provider: str) -> tuple[str, int]:
    p = (provider or "gemini").strip().lower()
    if p == "local":
        return "intfloat/multilingual-e5-small", 384
    if p in {"azure", "openai"}:
        dep = _strip(os.getenv("AZURE_EMBEDDING_DEPLOYMENT")) or "text-embedding-3-small"
        return dep, 1536
    if p == "none":
        return "none", 0
    return "gemini-embedding-2", 768


@dataclass(frozen=True)
class RagSettings:
    enabled: bool
    lore_collection: str
    memory_collection: str
    embedding_provider: str
    embedding_model: str
    embedding_deployment: str
    embedding_dims: int
    top_k_lore: int
    top_k_memory: int
    score_threshold: float
    session_recent: int
    chunk_size: int
    chunk_overlap: int
    reindex_on_startup: bool
    knowledge_dir: Path
    memory_dir: Path
    corpus_dir: Path | None = None
    reticl_k: int = 0
    reticl_use_vectors: bool = False
    dream_enabled: bool = False
    dream_idle_minutes: float = 60.0
    dream_min_interval_hours: float = 6.0
    rrf_k: int = 60
    sqlite_vec_enabled: bool = True
    vision_max_disk_frames: int = 50


@lru_cache(maxsize=1)
def get_rag_settings() -> RagSettings:
    service_root = Path(__file__).resolve().parent.parent.parent
    knowledge = Path(
        _strip(os.getenv("RAG_KNOWLEDGE_DIR"))
        or str(service_root / "knowledge")
    )
    memory = Path(
        _strip(os.getenv("MEMORY_DIR"))
        or str(service_root / "data")
    )
    corpus_raw = _strip(os.getenv("CORPUS_DIR"))
    provider = (_strip(os.getenv("EMBEDDING_PROVIDER")) or "gemini").lower()
    if provider not in {"gemini", "local", "azure", "openai", "none"}:
        provider = "gemini"
    def_model, def_dims = _default_model_and_dims(provider)
    model = _strip(os.getenv("EMBEDDING_MODEL")) or def_model
    raw_dims = _strip(os.getenv("RAG_EMBEDDING_DIMS"))
    try:
        dims = int(raw_dims) if raw_dims else def_dims
    except ValueError:
        dims = def_dims

    return RagSettings(
        enabled=_bool("RAG_ENABLED", False),
        lore_collection=_strip(os.getenv("RAG_LORE_COLLECTION")) or "skuf_lore",
        memory_collection=_strip(os.getenv("RAG_MEMORY_COLLECTION")) or "skuf_memory",
        embedding_provider=provider,
        embedding_model=model,
        embedding_deployment=model,
        embedding_dims=max(0, dims),
        top_k_lore=int(os.getenv("RAG_TOP_K_LORE", "5")),
        top_k_memory=int(os.getenv("RAG_TOP_K_MEMORY", "3")),
        score_threshold=float(os.getenv("RAG_SCORE_THRESHOLD", "0.25")),
        session_recent=int(os.getenv("RAG_SESSION_RECENT", "12")),
        chunk_size=int(os.getenv("RAG_CHUNK_SIZE", "900")),
        chunk_overlap=int(os.getenv("RAG_CHUNK_OVERLAP", "150")),
        reindex_on_startup=_bool("RAG_REINDEX_ON_STARTUP", False),
        knowledge_dir=knowledge,
        memory_dir=memory,
        corpus_dir=Path(corpus_raw).expanduser() if corpus_raw else None,
        reticl_k=int(_strip(os.getenv("RETICL_K")) or "0"),
        reticl_use_vectors=_bool("RETICL_USE_VECTORS", False),
        dream_enabled=_bool("DREAM_ENABLED", True),
        dream_idle_minutes=float(_strip(os.getenv("DREAM_IDLE_MINUTES")) or "45"),
        dream_min_interval_hours=float(_strip(os.getenv("DREAM_MIN_INTERVAL_HOURS")) or "6"),
        rrf_k=max(1, int(_strip(os.getenv("RAG_RRF_K")) or "60")),
        sqlite_vec_enabled=_bool("SQLITE_VEC_ENABLED", True),
        vision_max_disk_frames=max(1, int(_strip(os.getenv("VISION_MAX_DISK_FRAMES")) or "50")),
    )


def embeddings_configured() -> bool:
    """True if the active EMBEDDING_PROVIDER has required keys/runtime dependencies."""
    from app.rag.embeddings import embeddings_configured as _emb_ok

    return _emb_ok()
