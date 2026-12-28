"""Isolated synthetic tests for SKU-107 Lorebook, RetICL v2, and BogA channel split."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace

from app.bog_a import BogA
from app.corpus import CorpusBundle, LorebookResolver, RetICLHit, SqliteRetICLRetriever, load_corpus
from app.router import RouteResult, RouteSpec


class _StubRouter:
    def __init__(self, reply: str = "ну лан") -> None:
        self.routes = [RouteSpec("stub", "test-model")]
        self.breaker = SimpleNamespace(is_open=lambda _k: False, record_success=lambda _k: None, record_failure=lambda _k, **_kw: False)
        self.reply = reply
        self.last_messages: list[dict] = []

    @property
    def ready(self) -> bool:
        return True

    @property
    def primary_route(self) -> RouteSpec:
        return self.routes[0]

    def call_route(self, route: RouteSpec, messages: list[dict], **_kw) -> RouteResult:
        self.last_messages = messages
        return RouteResult(
            content=self.reply,
            route_key=route.key,
            provider=route.provider,
            model_used=route.key,
            latency_ms=10,
        )


def _make_reticl_db(path: Path) -> int:
    now_ts = int(time.time())
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute(
        "CREATE TABLE reticl_docs ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, pair_id TEXT NOT NULL, content_hash TEXT NOT NULL UNIQUE, "
        "setup TEXT NOT NULL, arthur TEXT NOT NULL, date TEXT NOT NULL, ts INTEGER NOT NULL, source TEXT NOT NULL)"
    )
    conn.execute(
        "CREATE VIRTUAL TABLE reticl_fts USING fts5("
        "setup, arthur, content='reticl_docs', content_rowid='id', tokenize='unicode61')"
    )
    rows = [
        # Very fresh DM reply about factory/chill
        ("p_fresh_dm", "h1", "че по заводу сегодня", "да ваще свободно чиллю", "2026-12-10", now_ts - 2 * 86400, "raw"),
        # Old DM duplicate about factory
        ("p_old_dm", "h2", "че по заводу сегодня", "да ваще свободно чиллю ща", "2022-01-10", now_ts - 1400 * 86400, "raw"),
        # Distinct fresh group reply about factory
        ("p_fresh_grp", "h3", "завод сгорел кабель", "ну типичный арсен", "2026-12-11", now_ts - 1 * 86400, "discord_group:main"),
        # Old rare exact quote (should bypass decay when queried with exact unique tokens)
        ("p_rare_old", "h4", "мегаредкийартефакт синхрофазотрон", "ахах древний прикол", "2021-05-01", now_ts - 1800 * 86400, "raw"),
    ]
    for r in rows:
        cur = conn.execute(
            "INSERT INTO reticl_docs (pair_id, content_hash, setup, arthur, date, ts, source) VALUES (?,?,?,?,?,?,?)",
            r,
        )
        conn.execute(
            "INSERT INTO reticl_fts (rowid, setup, arthur) VALUES (?,?,?)",
            (cur.lastrowid, r[2], r[3]),
        )
    conn.executemany(
        "INSERT INTO meta (key, value) VALUES (?,?)",
        [("schema", "pam-reticl-v1"), ("vectors_enabled", "false"), ("max_ts", str(now_ts))],
    )
    conn.commit()
    conn.close()
    return now_ts


def test_lorebook_triggers_dyad_scope_outdated_and_budget() -> None:
    entities = {
        "schema_version": "2.1-bitemporal-memes",
        "entities": {
            "Свободный чилл": {
                "type": "meme",
                "triggers": ["свободно максимально", "максимально свободно"],
                "description": "Мем про беззаботный чилл.",
                "usage_hint": "Подколоть за лень.",
                "freshness": "active",
                "dyad_scope": "group_safe",
                "facts": ["Мем про беззаботный чилл."],
            },
            "Личный секрет": {
                "type": "meme",
                "triggers": ["тайныйкод"],
                "description": "Локальная шутка только 1-на-1.",
                "freshness": "active",
                "dyad_scope": "dm_only",
                "facts": ["Только в ЛС."],
            },
            "Древний мем": {
                "type": "meme",
                "triggers": ["динозавр2022"],
                "description": "Мем из 2022.",
                "freshness": "outdated",
                "dyad_scope": "group_safe",
                "facts": ["Мем из 2022."],
                "bitemporal_facts": [{"tag": "Мем", "text": "Мем из 2022.", "status": "outdated"}],
            },
        },
    }
    lb = LorebookResolver(entities_data=entities)

    # Active meme fires via phrase trigger
    block_dm, names_dm = lb.build_lorebook_block("живу максимально свободно сегодня", scope_mode="dm")
    assert "Свободный чилл" in names_dm
    assert "Подколоть за лень" in block_dm

    # dm_only meme blocked in group, allowed in dm
    _, names_grp = lb.build_lorebook_block("помнишь тайныйкод", scope_mode="group")
    assert "Личный секрет" not in names_grp
    _, names_dm2 = lb.build_lorebook_block("помнишь тайныйкод", scope_mode="dm")
    assert "Личный секрет" in names_dm2

    # outdated meme emits warning tag on direct trigger
    block_old, names_old = lb.build_lorebook_block("а динозавр2022 еще в теме", scope_mode="group")
    assert "Древний мем" in names_old
    assert "старый мем" in block_old

    # Budget caps additional entries after the first
    block_cap, names_cap = lb.build_lorebook_block(
        "свободно максимально и тайныйкод и динозавр2022",
        scope_mode="dm",
        max_entities=3,
        token_budget_chars=80,
    )
    assert len(names_cap) == 1
    assert block_cap


def test_reticl_exp_bypass_mmr_source_filter_and_ascending(tmp_path: Path) -> None:
    db_path = tmp_path / "reticl_index.sqlite"
    _make_reticl_db(db_path)

    # Exp decay puts fresh DM ahead of old duplicate; MMR suppresses near-duplicate old DM
    ret = SqliteRetICLRetriever(
        db_path,
        use_vectors=False,
        decay_mode="exp_bypass",
        half_life_days=90.0,
        mmr_lambda=0.7,
        ascending_order=True,
    )
    hits = ret.search("заводу сегодня", top_k=2)
    assert len(hits) == 2
    # ascending_order -> best/freshest hit must be LAST
    assert hits[-1].pair_id == "p_fresh_dm"
    assert hits[0].score <= hits[-1].score

    # source_filter='group' selects group entry first when available
    grp_hits = ret.search("завод", top_k=1, source_filter="group")
    assert len(grp_hits) == 1
    assert grp_hits[0].pair_id == "p_fresh_grp"

    # Strong rare lexical hit still surfaces even though from 2021
    rare_hits = ret.search("мегаредкийартефакт синхрофазотрон", top_k=1)
    assert rare_hits and rare_hits[0].pair_id == "p_rare_old"


def test_reticl_v2_fail_closed_never_leaks_dm_min_cosine_and_dedup(tmp_path: Path) -> None:
    import math
    import struct

    # 1. Legacy v1 DB: requesting top_k=3 with source_filter='group' MUST NOT leak DM rows
    v1_db = tmp_path / "reticl_v1.sqlite"
    _make_reticl_db(v1_db)
    v1_ret = SqliteRetICLRetriever(v1_db, use_vectors=False)
    v1_grp = v1_ret.search("завод", top_k=3, source_filter="group")
    assert [h.pair_id for h in v1_grp] == ["p_fresh_grp"]

    # 2. v2 DB with vec0 partition key, min_cosine, dedup_cosine, window_text
    class _OrthoEmb:
        def _v(self, text: str) -> list[float]:
            low = text.lower()
            if "почти" in low:
                # cos_sim ~= 0.985 with [1, 0, 0, 0]
                return [0.985, 0.172, 0.0, 0.0]
            if "завод" in low or "кабель" in low:
                return [1.0, 0.0, 0.0, 0.0]
            return [0.0, 0.0, 1.0, 0.0]

        def query_embed(self, texts: list[str]):
            for t in texts:
                v = self._v(t)
                yield SimpleNamespace(tolist=lambda vv=v: vv)

        def pass_vec(self, text: str) -> bytes:
            v = self._v(text)
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            v = [x / n for x in v]
            return struct.pack(f"<{len(v)}f", *v)

    import sqlite_vec

    v2_db = tmp_path / "reticl_v2.sqlite"
    now_ts = int(time.time())
    conn = sqlite3.connect(str(v2_db))
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)
    conn.executescript(
        """
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE reticl_docs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pair_id TEXT NOT NULL,
            content_hash TEXT NOT NULL UNIQUE,
            setup TEXT NOT NULL,
            arthur TEXT NOT NULL,
            window_text TEXT NOT NULL DEFAULT '',
            date TEXT NOT NULL,
            ts INTEGER NOT NULL,
            source TEXT NOT NULL,
            scope TEXT NOT NULL DEFAULT 'unknown',
            split TEXT NOT NULL DEFAULT 'train',
            speakers TEXT NOT NULL DEFAULT ''
        );
        CREATE VIRTUAL TABLE reticl_fts USING fts5(
            setup, arthur, content='reticl_docs', content_rowid='id', tokenize='unicode61'
        );
        CREATE VIRTUAL TABLE reticl_vec USING vec0(
            scope TEXT partition key,
            split TEXT,
            embedding float[4] distance_metric=cosine
        );
        """
    )
    emb = _OrthoEmb()
    rows = [
        ("dm_1", "h1", "завод кабель", "личный ответ", "u: завод кабель\nартур: личный ответ", "2026-12-10", now_ts, "telegram", "dm_only", "train", "u,артур"),
        ("unk_1", "h2", "завод кабель", "неизвестно", "u: завод кабель\nартур: неизвестно", "2026-12-10", now_ts, "other", "unknown", "train", "u,артур"),
        ("grp_1", "h3", "завод кабель бабах", "классика", "p1: привет\np2: завод кабель бабах\nартур: классика", "2026-12-11", now_ts, "discord", "group_safe", "train", "p1,p2,артур"),
        ("grp_dup", "h4", "почти завод", "опять", "p1: почти завод\nартур: опять", "2026-12-10", now_ts - 86400, "discord", "group_safe", "train", "p1,артур"),
        ("grp_far", "h5", "погода дождь", "мокро", "p1: погода дождь\nартур: мокро", "2026-12-10", now_ts, "discord", "group_safe", "train", "p1,артур"),
    ]
    for r in rows:
        cur = conn.execute(
            "INSERT INTO reticl_docs (pair_id, content_hash, setup, arthur, window_text, date, ts, source, scope, split, speakers) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            r,
        )
        rid = cur.lastrowid
        conn.execute("INSERT INTO reticl_fts (rowid, setup, arthur) VALUES (?,?,?)", (rid, r[2], r[3]))
        conn.execute(
            "INSERT INTO reticl_vec (rowid, scope, split, embedding) VALUES (?,?,?,?)",
            (rid, r[8], r[9], emb.pass_vec(r[4])),
        )
    conn.executemany(
        "INSERT INTO meta (key, value) VALUES (?,?)",
        [("schema", "pam-reticl-v2"), ("vectors_enabled", "true"), ("max_ts", str(now_ts))],
    )
    conn.commit()
    conn.close()

    v2_ret = SqliteRetICLRetriever(
        v2_db,
        use_vectors=True,
        min_cosine=0.80,
        dedup_cosine=0.92,
        embedder=emb,
    )
    hits = v2_ret.search("завод кабель", top_k=5, source_filter="group")
    assert len(hits) == 1
    assert hits[0].pair_id == "grp_1"
    assert hits[0].scope == "group_safe"
    assert "p1: привет" in hits[0].window_text
    assert all(h.pair_id not in {"dm_1", "unk_1", "grp_far"} for h in hits)


def test_boga_channel_split_and_scan_history(tmp_path: Path) -> None:
    (tmp_path / "SOUL.md").write_text("Ты Артур.", encoding="utf-8")
    (tmp_path / "author_note_dm.txt").write_text("DM_NOTE_TAG", encoding="utf-8")
    (tmp_path / "author_note_group.txt").write_text("GROUP_NOTE_TAG", encoding="utf-8")
    (tmp_path / "fewshots.json").write_text(
        json.dumps(
            [
                {"setup": "dm_q1", "arthur": "dm_a1", "mode": "dm"},
                {"setup": "grp_q1", "arthur": "grp_a1", "mode": "group"},
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (tmp_path / "entities.json").write_text(
        json.dumps(
            {
                "entities": {
                    "ЧиллМем": {
                        "type": "meme",
                        "triggers": ["свободно максимально"],
                        "description": "тестовый мем",
                        "freshness": "active",
                        "dyad_scope": "group_safe",
                    },
                    "ЛичкаМем": {
                        "type": "meme",
                        "triggers": ["личныйтриггер"],
                        "description": "только в лс",
                        "freshness": "active",
                        "dyad_scope": "dm_only",
                    },
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    bundle: CorpusBundle = load_corpus(tmp_path, reticl_k=0)
    router = _StubRouter()
    boga = BogA(router=router, corpus=bundle, n_fewshots=6, scan_depth=3)

    # DM turn picks DM anchors & note + finds meme from scan_history
    res_dm = boga.observe_detailed(
        [{"type": "chat", "player": "Dev", "payload": {"message": "ну да"}}],
        channel="dm",
        scan_history=["я живу свободно максимально", "личныйтриггер"],
    )
    assert "ЧиллМем" in res_dm.lorebook_entities
    assert "ЛичкаМем" in res_dm.lorebook_entities
    assert any(m.get("content") == "dm_a1" for m in router.last_messages)
    assert "DM_NOTE_TAG" in str(router.last_messages[-1]["content"])

    # Group turn picks group anchors & note and blocks dm_only meme
    res_grp = boga.observe_detailed(
        [{"type": "chat", "player": "Dev", "payload": {"message": "личныйтриггер тут"}}],
        channel="group",
    )
    assert "ЛичкаМем" not in res_grp.lorebook_entities
    assert any(m.get("content") == "grp_a1" for m in router.last_messages)
    assert "GROUP_NOTE_TAG" in str(router.last_messages[-1]["content"])


def test_boga_reticl_hit_count_matches_fake() -> None:
    fake_ret = SimpleNamespace(
        ready=True,
        vectors_enabled=False,
        search=lambda _q, top_k=3, source_filter=None: [
            RetICLHit(pair_id="1", setup="s", arthur="a", date="2026-12-01", score=1.0)
        ][:top_k],
    )
    bundle = CorpusBundle(
        corpus_dir=None,
        soul_text="Ты Артур.",
        soul_source="mem",
        author_note="NOTE",
        fewshots=[{"setup": "u", "arthur": "a"}],
        lorebook=LorebookResolver(),
        reticl=fake_ret,
        reticl_k=3,
    )
    boga = BogA(router=_StubRouter(), corpus=bundle)
    res = boga.observe_detailed([{"type": "chat", "player": "Dev", "payload": {"message": "тест"}}])
    assert res.reticl_hits == 1
