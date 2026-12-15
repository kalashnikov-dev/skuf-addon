"""RAG: T1/T2 memory, CORE extraction, Dreaming, and optional Qdrant semantic layer."""

from app.rag.dream import DreamEngine, DreamReport, IdleDreamDaemon
from app.rag.extract import FactCandidate, auto_extraction_enabled, extract_core_candidates, extract_facts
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
    "extract_facts",
    "extract_core_candidates",
    "auto_extraction_enabled",
    "DreamEngine",
    "DreamReport",
    "IdleDreamDaemon",
    "RetrieverProtocol",
]
