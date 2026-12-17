"""Provider-agnostic embeddings: Gemini Embedding 2 (multimodal), local fastembed (E5-small), or Azure/OpenAI."""

from __future__ import annotations

import importlib.util
import logging
import os
import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Sequence

from app.rag.settings import _strip, get_rag_settings

logger = logging.getLogger("observer.rag.embeddings")

_QUERY_CACHE_MAX = 64
_QUERY_CACHE_LOCK = threading.Lock()
_QUERY_CACHE: OrderedDict[tuple[str, str], list[float]] = OrderedDict()

_LOCAL_MODEL_LOCK = threading.Lock()
_LOCAL_EMBEDDERS: dict[str, Any] = {}
_CUSTOM_MODELS_REGISTERED: set[str] = set()
_GEMINI_CLIENTS: dict[str, Any] = {}


@dataclass(frozen=True)
class EmbeddingSpec:
    provider: str
    model: str
    dims: int

    @property
    def fingerprint(self) -> str:
        return f"{self.provider}:{self.model}:{self.dims}"


def get_embedding_spec() -> EmbeddingSpec:
    st = get_rag_settings()
    return EmbeddingSpec(
        provider=st.embedding_provider,
        model=st.embedding_model,
        dims=st.embedding_dims,
    )


def embedding_fingerprint() -> str:
    return get_embedding_spec().fingerprint


def clear_embedding_cache() -> None:
    with _QUERY_CACHE_LOCK:
        _QUERY_CACHE.clear()
    with _LOCAL_MODEL_LOCK:
        _LOCAL_EMBEDDERS.clear()
        _CUSTOM_MODELS_REGISTERED.clear()
        _GEMINI_CLIENTS.clear()


def embeddings_configured() -> bool:
    spec = get_embedding_spec()
    if spec.provider == "none" or spec.dims <= 0:
        return False
    if spec.provider == "gemini":
        return bool(_strip(os.getenv("GEMINI_API_KEY"))) and (importlib.util.find_spec("google.genai") is not None)
    if spec.provider == "local":
        return importlib.util.find_spec("fastembed") is not None
    if spec.provider == "azure":
        return bool(_strip(os.getenv("AZURE_OPENAI_ENDPOINT")) and _strip(os.getenv("AZURE_OPENAI_API_KEY")))
    if spec.provider == "openai":
        return bool(_strip(os.getenv("OPENAI_API_KEY")))
    return False


def _get_gemini_client() -> Any:
    api_key = _strip(os.getenv("GEMINI_API_KEY"))
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set")
    with _LOCAL_MODEL_LOCK:
        client = _GEMINI_CLIENTS.get(api_key)
        if client is None:
            from google import genai

            client = genai.Client(api_key=api_key, http_options={"timeout": 3000})
            _GEMINI_CLIENTS[api_key] = client
        return client


def _get_local_embedder(model_name: str, dims: int) -> Any:
    with _LOCAL_MODEL_LOCK:
        inst = _LOCAL_EMBEDDERS.get(model_name)
        if inst is not None:
            return inst
        from fastembed import TextEmbedding
        from fastembed.common.model_description import ModelSource, PoolingType

        supported = {str(m.get("model") or "") for m in TextEmbedding.list_supported_models()}
        if model_name not in supported and model_name not in _CUSTOM_MODELS_REGISTERED:
            if model_name == "intfloat/multilingual-e5-small":
                TextEmbedding.add_custom_model(
                    model="intfloat/multilingual-e5-small",
                    pooling=PoolingType.MEAN,
                    normalization=True,
                    sources=ModelSource(hf="intfloat/multilingual-e5-small"),
                    dim=dims or 384,
                    model_file="onnx/model.onnx",
                    size_in_gb=0.47,
                )
            _CUSTOM_MODELS_REGISTERED.add(model_name)
        inst = TextEmbedding(model_name=model_name)
        _LOCAL_EMBEDDERS[model_name] = inst
        return inst


def _embed_gemini_batch(
    texts: list[str],
    *,
    model: str,
    dims: int,
    task_type: str,
) -> list[list[float]]:
    from google.genai import types

    client = _get_gemini_client()
    cfg: dict[str, Any] = {"task_type": task_type}
    if dims > 0:
        cfg["output_dimensionality"] = dims
    # Wrap each string as its own Content so gemini-embedding-2 returns 1 embedding per text, not 1 merged vector
    contents = [types.Content(parts=[types.Part.from_text(text=t)]) for t in texts]
    resp = client.models.embed_content(model=model, contents=contents, config=cfg)
    return [list(item.values) for item in resp.embeddings]


def embed_texts(
    texts: Sequence[str],
    *,
    task_type: str = "RETRIEVAL_DOCUMENT",
) -> list[list[float]]:
    """Embed text strings using the configured provider. Empty input returns []."""
    cleaned = [t.strip() for t in texts if t and t.strip()]
    if not cleaned:
        return []
    spec = get_embedding_spec()
    if spec.provider == "none":
        return []
    if spec.provider == "gemini":
        return _embed_gemini_batch(cleaned, model=spec.model, dims=spec.dims, task_type=task_type)
    if spec.provider == "local":
        embedder = _get_local_embedder(spec.model, spec.dims)
        if "e5" in spec.model.lower():
            prefix = "query: " if task_type == "RETRIEVAL_QUERY" else "passage: "
            prepared = [f"{prefix}{t}" for t in cleaned]
        else:
            prepared = cleaned
        return [list(map(float, vec)) for vec in embedder.embed(prepared)]

    from app.foundry import get_foundry_client

    client = get_foundry_client()
    response = client.embeddings.create(model=spec.model, input=cleaned)
    by_index = sorted(response.data, key=lambda d: d.index)
    vectors = [list(d.embedding) for d in by_index]
    if len(vectors) != len(cleaned):
        raise RuntimeError(f"embedding count mismatch: got {len(vectors)} expected {len(cleaned)}")
    return vectors


def embed_query(text: str) -> list[float]:
    cleaned = (text or "").strip()
    if not cleaned:
        return []
    fp = embedding_fingerprint()
    cache_key = (fp, cleaned[:2000])
    with _QUERY_CACHE_LOCK:
        cached = _QUERY_CACHE.get(cache_key)
        if cached is not None:
            _QUERY_CACHE.move_to_end(cache_key)
            return list(cached)

    vectors = embed_texts([cleaned], task_type="RETRIEVAL_QUERY")
    vec = vectors[0] if vectors else []
    if vec:
        with _QUERY_CACHE_LOCK:
            _QUERY_CACHE[cache_key] = list(vec)
            if len(_QUERY_CACHE) > _QUERY_CACHE_MAX:
                _QUERY_CACHE.popitem(last=False)
    return vec


def embed_multimodal(
    text: str,
    *,
    image_bytes: bytes | None = None,
    mime_type: str = "image/jpeg",
) -> list[float]:
    """Embed text + optional image into a single unified vector (multimodal via gemini-embedding-2)."""
    cleaned = (text or "").strip()
    spec = get_embedding_spec()
    if spec.provider == "none" or (not cleaned and not image_bytes):
        return []
    if spec.provider == "gemini" and image_bytes:
        from google.genai import types

        client = _get_gemini_client()
        parts: list[Any] = []
        if cleaned:
            parts.append(types.Part.from_text(text=cleaned))
        parts.append(types.Part.from_bytes(data=image_bytes, mime_type=mime_type or "image/jpeg"))
        cfg: dict[str, Any] = {}
        if spec.dims > 0:
            cfg["output_dimensionality"] = spec.dims
        resp = client.models.embed_content(
            model=spec.model,
            contents=[types.Content(parts=parts)],
            config=cfg,
        )
        return list(resp.embeddings[0].values) if getattr(resp, "embeddings", None) else []

    if not cleaned:
        return []
    res = embed_texts([cleaned], task_type="RETRIEVAL_DOCUMENT")
    return res[0] if res else []
