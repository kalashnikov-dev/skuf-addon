"""RAG: T1/T2 memory, CORE extraction, Dreaming, and unified SQLite FTS5 + sqlite-vec (RRF) layer."""

from app.rag.dream import DreamEngine, DreamReport, IdleDreamDaemon
from app.rag.extract import (
    FactCandidate,
    MemoryGateDecision,
    auto_extraction_enabled,
    extract_core_candidates,
    extract_facts,
    validate_explicit_memory,
)
from app.rag.facts import Fact, FactStore
from app.rag.pipeline import RagPipeline, get_pipeline, rag_status
from app.rag.retriever import RetrieverProtocol

__all__ = [
    "RagPipeline",
    "get_pipeline",
    "rag_status",
    "FactStore",
    "Fact",
    "FactCandidate",
    "MemoryGateDecision",
    "extract_facts",
    "extract_core_candidates",
    "validate_explicit_memory",
    "auto_extraction_enabled",
    "DreamEngine",
    "DreamReport",
    "IdleDreamDaemon",
    "RetrieverProtocol",
]
