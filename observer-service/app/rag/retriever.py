"""Hybrid SQLite FTS5 + sqlite-vec (RRF) retrieval with adaptive semantic gate."""

from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.rag.embeddings import embed_query, get_embedding_spec
from app.rag.facts import GLOBAL_SCOPE, normalize_scope
from app.rag.settings import RagSettings, get_rag_settings
from app.rag.sqlite_store import SqliteMemoryStore, is_direct_recall_query

logger = logging.getLogger("observer.rag.retriever")

_TOKEN_RE = re.compile(r"[0-9a-zA-Zа-яА-ЯёЁ_-]+")
_STOPWORDS = {
    "да", "нет", "ок", "ага", "угу", "ну", "че", "чё", "что", "как", "где",
    "кто", "или", "это", "тут", "там", "вот", "уже", "еще", "ещё", "так",
    "мне", "тебе", "его", "она", "они", "нам", "вас", "все", "всё", "про",
    "для", "под", "над", "при", "ли", "же", "бы", "не", "ни", "на",
    "по", "за", "из", "от", "до", "во", "ко", "со", "ты", "вы", "мы", "он",
    "артур", "бог", "алло", "привет", "здарова", "ку", "три", "раз", "два",
}
_RECALL_OR_GUIDE_HINTS = (
    "помни",
    "показыва",
    "видел",
    "база",
    "коорд",
    "квест",
    "крафт",
    "рецепт",
    "скуфит",
    "руда",
    "руду",
    "цех",
    "скрин",
    "машин",
    "дробилк",
    "печ",
    "турбин",
    "кабел",
    "напряж",
    "энерг",
    "пара",
    "пар",
    "болот",
    "снег",
    "овц",
    "крипер",
    "когда",
    "почему",
    "какую",
    "какой",
    "зачем",
    "как сдела",
    "где ",
)
_QUERY_EMBED_TIMEOUT_SECONDS = 3.0
_QUERY_EMBED_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="rag-qembed")


def should_use_semantic_vector(query: str, provider: str | None = None) -> bool:
    """Variant A adaptive hybrid gate: avoid paying cloud embed latency on trivial chatter."""
    clean = (query or "").strip().lower()
    if not clean:
        return False
    resolved_provider = (provider or get_embedding_spec().provider or "none").strip().lower()
    if resolved_provider == "none":
        return False
    if resolved_provider == "local":
        return True
    if any(hint in clean for hint in _RECALL_OR_GUIDE_HINTS):
        return True
    meaningful = [
        tok for tok in _TOKEN_RE.findall(clean)
        if len(tok) >= 3 and tok not in _STOPWORDS
    ]
    return len(meaningful) >= 3


@dataclass
class RetrievalResult:
    lore: list[dict[str, Any]]
    memory: list[dict[str, Any]]
    query: str
    facts: list[dict[str, Any]] = field(default_factory=list)
    vision: list[dict[str, Any]] = field(default_factory=list)
    episodes: list[dict[str, Any]] = field(default_factory=list)

    def as_prompt_block(self, *, exclude_fact_texts: set[str] | None = None) -> str:
        parts: list[str] = []
        if self.lore:
            parts.append("Релевантные знания (RAG lore):")
            for i, hit in enumerate(self.lore, 1):
                title = hit.get("title") or hit.get("source") or "chunk"
                score = hit.get("score", 0.0)
                parts.append(f"{i}. ({title}, score={score:.2f})\n{hit.get('text', '').strip()}")

        extra_facts = [
            hit for hit in self.facts
            if not exclude_fact_texts or (hit.get("text") or "").strip().lower() not in exclude_fact_texts
        ]
        if extra_facts:
            parts.append("Семантически похожие факты из памяти:")
            for hit in extra_facts:
                tier = hit.get("tier") or "T1"
                tag = hit.get("tag") or "Факт"
                dorm = "[смутно помнишь] " if hit.get("fademem_state") == "dormant" else ""
                parts.append(f"- [{tier}/{tag}] {dorm}{hit.get('text', '').strip()}")

        if self.episodes:
            parts.append("Запомненные эпизоды прошлого:")
            for hit in self.episodes[:3]:
                dorm = "[смутно помнишь] " if hit.get("fademem_state") == "dormant" else ""
                tag = hit.get("emotion_tag") or "episode"
                parts.append(f"- [{tag}] {dorm}{str(hit.get('summary') or '').strip()}")

        if self.memory:
            parts.append("Похожие моменты из истории диалогов:")
            for i, hit in enumerate(self.memory, 1):
                role = hit.get("role") or "memory"
                score = hit.get("score", 0.0)
                parts.append(f"{i}. [{role}] score={score:.2f}\n{hit.get('text', '').strip()}")

        if self.vision:
            parts.append("Прошлые увиденные сцены (из архива, НЕ текущий экран — не путай с настоящим):")
            for hit in self.vision[:2]:
                desc = (hit.get("caption") or hit.get("looking_at") or hit.get("scene_text") or "").strip()
                biome = (hit.get("biome") or "").strip()
                if desc:
                    prefix = f"[{biome}] " if biome else ""
                    parts.append(f"- {prefix}{desc[:220]}")
        return "\n\n".join(parts).strip()


_ARCHIVE_VISION_RECALL_RE = re.compile(
    r"(?:\bпомнишь\b|\bпоказывал\w*\b|\bвидел\s+(?:ли|ли\s+ты|ту|эту|мою|мой|какую|какой|раньше|тогда)\b|"
    r"\b(?:прошл\w*|том|раньше|до\s+этого)\b[\s\S]{0,24}\b(?:скрин\w*|фотк\w*|картинк\w*|кадр\w*|экран\w*)\b|"
    r"\b(?:скрин\w*|фотк\w*|картинк\w*|экран\w*)\s+(?:был[оаи]?|раньше|тогда|до\s+этого)\b|"
    r"\bкакую\s+\w+\s+я\b|\bчто\s+я\s+(?:показывал|строил|держал)\b)",
    re.IGNORECASE,
)


def is_archive_vision_recall(query: str) -> bool:
    return bool(_ARCHIVE_VISION_RECALL_RE.search((query or "").strip()))


class RetrieverProtocol(Protocol):
    def retrieve(
        self,
        query: str,
        *,
        scope: str = GLOBAL_SCOPE,
        allow_vector: bool = True,
        include_vision_archive: bool = False,
    ) -> RetrievalResult: ...


class Retriever:
    def __init__(
        self,
        store: SqliteMemoryStore,
        settings: RagSettings | None = None,
    ) -> None:
        self.store = store
        self.settings = settings or get_rag_settings()

    def _embed_query_fail_open(self, query: str) -> list[float] | None:
        provider = get_embedding_spec().provider
        if not self.store.vec_ready or not should_use_semantic_vector(query, provider):
            return None
        fut = _QUERY_EMBED_POOL.submit(embed_query, query[:4000])
        try:
            vec = fut.result(timeout=_QUERY_EMBED_TIMEOUT_SECONDS)
            return vec if vec else None
        except FuturesTimeout:
            logger.warning("Query embedding timed out after %.1fs — failing open to FTS5", _QUERY_EMBED_TIMEOUT_SECONDS)
            return None
        except Exception as exc:
            logger.warning("Query embedding failed (%s) — failing open to FTS5", type(exc).__name__)
            return None

    def retrieve(
        self,
        query: str,
        *,
        scope: str = GLOBAL_SCOPE,
        allow_vector: bool = True,
        include_vision_archive: bool = False,
    ) -> RetrievalResult:
        query = (query or "").strip()
        if not query:
            return RetrievalResult(lore=[], memory=[], facts=[], vision=[], episodes=[], query=query)

        resolved_scope = normalize_scope(scope)
        allowed_scopes = {GLOBAL_SCOPE} if resolved_scope == GLOBAL_SCOPE else {GLOBAL_SCOPE, resolved_scope}
        direct_recall = is_direct_recall_query(query)

        query_vector = self._embed_query_fail_open(query) if allow_vector else None
        lore = self.store.search_lore(
            query,
            query_vector=query_vector,
            limit=self.settings.top_k_lore,
        )
        facts = self.store.search_facts(
            query,
            query_vector=query_vector,
            allowed_scopes=allowed_scopes,
            limit=5,
            include_dormant=direct_recall,
        )
        episodes = self.store.search_episodes(
            query,
            query_vector=query_vector,
            allowed_scopes=allowed_scopes,
            limit=3,
            include_dormant=direct_recall,
        )
        memory = self.store.search_history(
            query,
            query_vector=query_vector,
            allowed_scopes=allowed_scopes,
            limit=self.settings.top_k_memory,
        )
        vision = (
            self.store.search_vision(
                query,
                query_vector=query_vector,
                allowed_scopes=allowed_scopes,
                limit=2,
            )
            if include_vision_archive
            else []
        )
        logger.debug(
            "Hybrid retrieve: vec=%s lore=%s facts=%s episodes=%s memory=%s vision=%s scope=%s",
            query_vector is not None,
            len(lore),
            len(facts),
            len(episodes),
            len(memory),
            len(vision),
            resolved_scope,
        )
        return RetrievalResult(
            lore=lore,
            memory=memory,
            facts=facts,
            vision=vision,
            episodes=episodes,
            query=query,
        )
