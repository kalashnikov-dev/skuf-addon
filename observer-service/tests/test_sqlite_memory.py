"""TDD suite for Block 4a: embeddings, SqliteMemoryStore (FTS5+vec RRF), migration, and vision_memory."""

from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import Any

import pytest

from app.rag.settings import get_rag_settings


def test_embeddings_gemini_multimodal_lru_cache_and_local_custom_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.rag import embeddings as emb

    monkeypatch.setenv("EMBEDDING_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "fake-gem-key")
    monkeypatch.delenv("EMBEDDING_MODEL", raising=False)
    monkeypatch.delenv("RAG_EMBEDDING_DIMS", raising=False)
    get_rag_settings.cache_clear()
    emb.clear_embedding_cache()

    spec = emb.get_embedding_spec()
    assert spec.provider == "gemini"
    assert spec.model == "gemini-embedding-2"
    assert spec.dims == 768
    assert emb.embeddings_configured() is True

    embed_calls: list[dict[str, Any]] = []

    class FakeModels:
        def embed_content(self, *, model: str, contents: Any, config: Any = None) -> SimpleNamespace:
            embed_calls.append({"model": model, "contents": contents, "config": config})
            if isinstance(contents, list) and contents and getattr(contents[0], "parts", None) is not None:
                n = len(contents)
            elif isinstance(contents, list) and contents and isinstance(contents[0], str):
                n = len(contents)
            else:
                n = 1
            return SimpleNamespace(
                embeddings=[SimpleNamespace(values=[0.1] * 768) for _ in range(n)]
            )

    monkeypatch.setattr(emb, "_get_gemini_client", lambda: SimpleNamespace(models=FakeModels()))

    # 1. embed_query uses RETRIEVAL_QUERY + 64-entry LRU cache (2nd identical query hits cache)
    v1 = emb.embed_query("где база у болота")
    v2 = emb.embed_query("где база у болота")
    assert len(v1) == 768 and v1 == v2
    assert len(embed_calls) == 1
    assert embed_calls[0]["config"]["task_type"] == "RETRIEVAL_QUERY"
    assert embed_calls[0]["config"]["output_dimensionality"] == 768

    # 2. embed_texts uses RETRIEVAL_DOCUMENT
    docs = emb.embed_texts(["База у болота", "Скуфит на Y=16"])
    assert len(docs) == 2 and len(docs[0]) == 768
    assert embed_calls[-1]["config"]["task_type"] == "RETRIEVAL_DOCUMENT"

    # 3. embed_multimodal combines text + image bytes for gemini-embedding-2
    mm = emb.embed_multimodal("Снег и крипер", image_bytes=b"\xff\xd8\xff\xe0abc", mime_type="image/jpeg")
    assert len(mm) == 768
    assert embed_calls[-1]["model"] == "gemini-embedding-2"

    # 4. Local fastembed provider registers intfloat/multilingual-e5-small (384d) and adds query:/passage: prefixes
    monkeypatch.setenv("EMBEDDING_PROVIDER", "local")
    get_rag_settings.cache_clear()
    emb.clear_embedding_cache()
    loc_spec = emb.get_embedding_spec()
    assert loc_spec.provider == "local"
    assert loc_spec.model == "intfloat/multilingual-e5-small"
    assert loc_spec.dims == 384

    custom_reg: list[dict[str, Any]] = []
    fe_inputs: list[list[str]] = []

    class FakeTextEmbedding:
        def __init__(self, model_name: str, **kwargs: Any) -> None:
            self.model_name = model_name

        @classmethod
        def list_supported_models(cls) -> list[dict[str, Any]]:
            return [{"model": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"}]

        @classmethod
        def add_custom_model(cls, **kwargs: Any) -> None:
            custom_reg.append(kwargs)

        def embed(self, texts: list[str]) -> list[list[float]]:
            fe_inputs.append(list(texts))
            return [[0.25] * 384 for _ in texts]

    fake_fe_mod = SimpleNamespace(TextEmbedding=FakeTextEmbedding)
    fake_desc_mod = SimpleNamespace(
        PoolingType=SimpleNamespace(MEAN="MEAN"),
        ModelSource=lambda **kw: kw,
    )
    monkeypatch.setitem(sys.modules, "fastembed", fake_fe_mod)
    monkeypatch.setitem(sys.modules, "fastembed.common", SimpleNamespace(model_description=fake_desc_mod))
    monkeypatch.setitem(sys.modules, "fastembed.common.model_description", fake_desc_mod)

    q_loc = emb.embed_query("крипер в снегу")
    d_loc = emb.embed_texts(["Снежный биом"])
    assert len(q_loc) == 384 and len(d_loc[0]) == 384
    assert custom_reg and custom_reg[0]["model"] == "intfloat/multilingual-e5-small"
    assert fe_inputs[0][0].startswith("query: ")
    assert fe_inputs[1][0].startswith("passage: ")

    # 5. Disabled provider
    monkeypatch.setenv("EMBEDDING_PROVIDER", "none")
    get_rag_settings.cache_clear()
    emb.clear_embedding_cache()
    assert emb.embeddings_configured() is False
    get_rag_settings.cache_clear()


def _unit_vec(dim: int, hot_idx: int) -> list[float]:
    v = [0.01] * dim
    v[hot_idx] = 1.0
    return v


def test_sqlite_store_hybrid_rrf_scope_isolation_reembed_migration_and_vision_ring(tmp_path: Any) -> None:
    from app.rag.facts import GLOBAL_SCOPE, private_scope
    from app.rag.sqlite_store import SqliteMemoryStore, fts5_query_expr

    # Safe FTS5 sanitization
    assert "болот" in fts5_query_expr("где база у «болота»?! -1000:500")
    assert fts5_query_expr("?!...") == ""

    db_path = tmp_path / "memory.db"
    frames_dir = tmp_path / "vision_frames"
    store = SqliteMemoryStore(
        db_path,
        embedding_fingerprint="gemini:gemini-embedding-2:8",
        embedding_dims=8,
        vec_enabled=True,
        frames_dir=frames_dir,
        max_disk_frames=50,
    )
    assert store.ready is True
    assert store.vec_ready is True
    assert store.journal_mode().lower() == "wal"

    # Insert 3 facts: f1 matches keyword+vector, f2 matches vector only, f3 matches private:dev
    id1 = store.upsert_fact(
        text="База Костяна у болота на координатах -1000 500",
        norm_key="база костяна у болота на координатах -1000 500",
        origin="explicit",
        subject="База",
        source_player="Dev",
        ts=100.0,
        tier="T1",
        tag="Факт",
        confirmations=1,
        valid_at=100.0,
        invalid_at=None,
        invalidation_reason=None,
        scope=GLOBAL_SCOPE,
        embedding=_unit_vec(8, 0),
    )
    store.upsert_fact(
        text="Запасной генератор стоит в лесу",
        norm_key="запасной генератор стоит в лесу",
        origin="explicit",
        subject="Генератор",
        source_player="Dev",
        ts=101.0,
        tier="T1",
        tag="Факт",
        confirmations=1,
        valid_at=101.0,
        invalid_at=None,
        invalidation_reason=None,
        scope=GLOBAL_SCOPE,
        embedding=_unit_vec(8, 0),
    )
    store.upsert_fact(
        text="Секретный схрон у болота принадлежит Dev",
        norm_key="секретный схрон у болота принадлежит dev",
        origin="explicit",
        subject="Схрон",
        source_player="Dev",
        ts=102.0,
        tier="T1",
        tag="Факт",
        confirmations=1,
        valid_at=102.0,
        invalid_at=None,
        invalidation_reason=None,
        scope=private_scope("Dev"),
        embedding=_unit_vec(8, 0),
    )

    # Hybrid RRF ranks f1 #1 (both FTS+vec hit), never leaks private:dev to global or private:arsen
    hits_global = store.search_facts(
        "болота",
        query_vector=_unit_vec(8, 0),
        allowed_scopes={GLOBAL_SCOPE},
        limit=5,
    )
    assert [h["id"] for h in hits_global][0] == id1
    assert all("схрон" not in h["text"].lower() for h in hits_global)

    hits_arsen = store.search_facts(
        "схрон болота",
        query_vector=_unit_vec(8, 0),
        allowed_scopes={GLOBAL_SCOPE, private_scope("Arsen")},
        limit=5,
    )
    assert all("схрон" not in h["text"].lower() for h in hits_arsen)

    hits_dev = store.search_facts(
        "схрон",
        query_vector=_unit_vec(8, 0),
        allowed_scopes={GLOBAL_SCOPE, private_scope("Dev")},
        limit=5,
    )
    assert any("схрон" in h["text"].lower() for h in hits_dev)

    # FTS5-only fallback when query_vector is None
    fts_only = store.search_facts("болота", query_vector=None, allowed_scopes={GLOBAL_SCOPE}, limit=5)
    assert fts_only and fts_only[0]["id"] == id1

    # Store 52 vision frames -> oldest 2 JPEG files pruned on disk, all 52 rows stay searchable in SQLite
    for i in range(52):
        store.add_vision(
            player="Dev",
            scope=GLOBAL_SCOPE,
            ts=200.0 + i,
            biome="minecraft:snowy_plains",
            pos=[i, 64, i],
            looking_at="Розовая овца" if i == 5 else f"Блок {i}",
            caption=f"Кадр {i}: розовая овца" if i == 5 else f"Кадр {i}: снег",
            reply_hint="",
            scene_text=f"биом snowy_plains кадр {i}",
            jpeg_bytes=b"\xff\xd8\xff\xe0" + bytes([i % 250]) * 16 + b"\xff\xd9",
            embedding=_unit_vec(8, 1),
        )
    assert len(list(frames_dir.glob("*.jpg"))) == 50
    assert store.vision_count() == 52
    vis_hits = store.search_vision("овца", query_vector=_unit_vec(8, 1), allowed_scopes={GLOBAL_SCOPE}, limit=3)
    assert vis_hits and "овца" in (vis_hits[0]["caption"] or "").lower()
    store.close()

    # Re-open with DIFFERENT embedding model/dim -> rebuilds ONLY *_vec tables, preserves text, backfills cleanly
    store2 = SqliteMemoryStore(
        db_path,
        embedding_fingerprint="local:intfloat/multilingual-e5-small:4",
        embedding_dims=4,
        vec_enabled=True,
        frames_dir=frames_dir,
        max_disk_frames=50,
    )
    assert store2.meta_get("embedding_fingerprint") == "local:intfloat/multilingual-e5-small:4"
    assert store2.meta_get("reembed_in_progress") == "1"
    # Text + FTS5 still intact immediately before re-embed!
    assert len(store2.search_facts("болота", query_vector=None, allowed_scopes={GLOBAL_SCOPE}, limit=5)) >= 1
    assert store2.vision_count() == 52

    reembedded = store2.backfill_missing_vectors(
        embed_text_fn=lambda texts: [_unit_vec(4, 2) for _ in texts],
        embed_vision_fn=lambda text, img: _unit_vec(4, 3),
    )
    assert reembedded >= 3
    assert store2.meta_get("reembed_in_progress") == "0"
    post_hits = store2.search_facts("болота", query_vector=_unit_vec(4, 2), allowed_scopes={GLOBAL_SCOPE}, limit=5)
    assert any("Костяна" in h["text"] for h in post_hits)
    store2.close()


def test_pipeline_migrates_legacy_json_supports_dream_rollback_and_exposes_sqlite_status(
    tmp_path: Any, monkeypatch: Any
) -> None:
    import json
    from app.rag.pipeline import get_pipeline, rag_status
    from app.rag.settings import get_rag_settings

    # Reset cached singleton cleanly
    get_pipeline.cache_clear()
    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("RAG_ENABLED", "false")
    monkeypatch.setenv("EMBEDDING_PROVIDER", "none")
    get_rag_settings.cache_clear()

    # Create legacy facts.json (T1 + T2 + private scope) and history.json (list format)
    (tmp_path / "facts.json").write_text(
        json.dumps(
            [
                {
                    "text": "Старая база у болота на коордах -1000 500",
                    "origin": "explicit",
                    "subject": "База",
                    "source_player": "Dev",
                    "ts": 100.0,
                    "tier": "T1",
                    "tag": "Факт",
                    "confirmations": 2,
                    "valid_at": 100.0,
                    "scope": "global",
                },
                {
                    "text": "Dev ноет про кабель",
                    "origin": "core_observer",
                    "subject": "Dev",
                    "source_player": "Dev",
                    "ts": 110.0,
                    "tier": "T2",
                    "tag": "Привычка",
                    "confirmations": 1,
                    "valid_at": 110.0,
                    "scope": "global",
                },
                {
                    "text": "Личный тайник у берёз",
                    "origin": "explicit",
                    "subject": "Тайник",
                    "source_player": "Dev",
                    "ts": 120.0,
                    "tier": "T1",
                    "tag": "Секрет",
                    "confirmations": 1,
                    "valid_at": 120.0,
                    "scope": "private:dev",
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (tmp_path / "history.json").write_text(
        json.dumps(
            [
                {"role": "player", "text": "привет Артур", "player": "Dev", "event_type": "chat", "ts": 10.0, "scope": "global"},
                {"role": "observer", "text": "иди копай", "player": "Dev", "event_type": "chat", "ts": 11.0, "scope": "global"},
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    pipe = get_pipeline()
    pipe.startup()

    assert (tmp_path / "memory.db").exists()
    assert (tmp_path / "facts.json.bak").exists()
    assert (tmp_path / "history.json.bak").exists()
    assert pipe.facts is not None and pipe.facts.count() == 3
    assert pipe.facts.count(tier="T1") == 2
    assert pipe.facts.count(tier="T2") == 1
    assert pipe.session is not None and len(pipe.session.recent(10)) == 2

    status = rag_status()
    assert status["sqlite_ready"] is True
    assert "qdrant_ok" not in status and "qdrant_url" not in status
    assert status["embedding_provider"] == "none"

    # DreamEngine rollback still works with SQLite-backed FactStore
    assert pipe.dream_engine is not None
    # Seed cluster for Dream promote/merge + rollback
    pipe.facts.remember("Костян часто жжёт кабель в цеху", origin="core_observer", tier="T2", player="Костян", subject="Костян")
    pipe.facts.remember("Костян опять сжёг оловянный кабель", origin="core_observer", tier="T2", player="Костян", subject="Костян")
    before = pipe.facts.count()
    snap = pipe.facts.snapshot()
    pipe.facts.invalidate("Dev ноет про кабель", reason="test")
    assert any(f.invalid_at is not None for f in pipe.facts.all(include_invalidated=True))
    pipe.facts.restore_snapshot(snap)
    assert pipe.facts.count() == before
    assert all(f.invalid_at is None for f in pipe.facts.all())

    pipe.shutdown()
    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()


def test_adaptive_hybrid_gate_and_long_term_vision_memory_recall(tmp_path: Any, monkeypatch: Any) -> None:
    import base64
    from app.guide import GameGuide
    from app.rag.retriever import should_use_semantic_vector
    from app.rag.sqlite_store import SqliteMemoryStore
    import app.main as main_mod
    from app.rag.pipeline import get_pipeline
    from app.rag.settings import get_rag_settings

    # Adaptive query gate (Variant A)
    assert should_use_semantic_vector("ок", "gemini") is False
    assert should_use_semantic_vector("три", "gemini") is False
    assert should_use_semantic_vector("привет", "gemini") is False
    assert should_use_semantic_vector("где моя база у болота", "gemini") is True
    assert should_use_semantic_vector("помнишь что я показывал", "gemini") is True
    assert should_use_semantic_vector("привет", "local") is True

    # New Java guide snapshot scene telemetry formatting
    g = GameGuide.__new__(GameGuide)
    g.chapters = []
    ctx = g.build_guide_context(
        "что вокруг",
        {
            "pos": [120, 64, -45],
            "biome": "minecraft:snowy_taiga",
            "time_of_day": "night",
            "weather": "snow",
            "entity_in_sight": {"id": "minecraft:sheep", "name": "Овца", "dist": 4, "color": "pink"},
            "nearby_entities": ["Скелет", "Волк"],
            "nearby_machines": ["Паровая дробилка"],
        },
    )
    assert "minecraft:snowy_taiga" in ctx
    assert "Овца" in ctx and "pink" in ctx
    assert "Паровая дробилка" in ctx

    # Long-term SQLite vision_memory fallback when RAM VisionMemoryCache is empty
    get_pipeline.cache_clear()
    monkeypatch.setenv("MEMORY_DIR", str(tmp_path))
    monkeypatch.setenv("RAG_ENABLED", "false")
    monkeypatch.setenv("EMBEDDING_PROVIDER", "none")
    get_rag_settings.cache_clear()

    pipe = get_pipeline()
    pipe.startup()
    monkeypatch.setattr(main_mod, "_vision_cache", None)

    jpeg = b"\xff\xd8\xff\xe0" + b"\x11\x22\x33" * 20 + b"\xff\xd9"
    assert isinstance(pipe.store, SqliteMemoryStore)
    pipe.store.add_vision(
        player="Dev",
        scope="global",
        ts=1000.0,
        biome="minecraft:snowy_plains",
        pos=[12, 65, -80],
        looking_at="Розовая овца",
        caption="Розовая овца стоит в снегу возле паровой дробилки",
        scene_text="биом minecraft:snowy_plains смотрю на Розовая овца (pink) рядом Паровая дробилка",
        jpeg_bytes=jpeg,
        embedding=None,
    )

    # Assert set_vision_vector & remember_vision work together cleanly
    assert pipe.store.vec_ready is False
    pipe.store.set_vision_vector(1, "global", [0.1, 0.2])

    img_b64, mime, hint = main_mod._resolve_vision_lookback("Dev", "global", "помнишь какую овцу я показывал?")
    assert img_b64 == base64.b64encode(jpeg).decode("ascii")
    assert mime == "image/jpeg"
    assert "Розовая овца" in hint and "snowy_plains" in hint

    # Regular non-vision query must NOT re-attach JPEG
    img2, _, _ = main_mod._resolve_vision_lookback("Dev", "global", "сколько руды надо на плавку?")
    assert img2 is None

    pipe.shutdown()
    get_pipeline.cache_clear()
    get_rag_settings.cache_clear()


