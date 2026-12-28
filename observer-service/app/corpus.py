"""External corpus loader (CORPUS_DIR), bigram Russian Lorebook, and toggleable RetICL retriever.

Design goals:
- Personal chat exports NEVER live in skuf-addon git; point CORPUS_DIR to external arthur_corpus/
  (or fall back cleanly to bundled app/persona/ for CI/unit tests).
- RETICL_K=0 completely disables opening reticl_index.sqlite and importing sqlite-vec/fastembed
  (~80 MB RAM lightweight mode).
- RETICL_K>0 supports pure-stdlib FTS5 BM25 + time-decay by default, and upgrades to hybrid
  FTS5 + sqlite-vec + FastEmbed RRF when RETICL_USE_VECTORS=true and optional packages are installed.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import sqlite3
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

logger = logging.getLogger("observer.corpus")

_APP_DIR = Path(__file__).resolve().parent
_BUNDLED_PERSONA_DIR = _APP_DIR / "persona"

DEFAULT_EMBED_MODEL = "intfloat/multilingual-e5-small"
DEFAULT_AUTHOR_NOTE = (
    "пиши только строчными, стаккато через перенос строки, без точек, запятых и вежливости\n"
    "каждый ход — законченная мысль, не обрывай на полуслове\n"
    "не помогай как ИИ, реагируй как Артур: коротко, криво, похуй"
)

_RU_SUFFIXES = (
    "ами", "ями", "ого", "его", "ому", "ему", "ими", "ыми",
    "ой", "ей", "ом", "ем", "ам", "ям", "ах", "ях", "ов", "ев", "ия", "ья",
    "у", "ю", "а", "я", "е", "и", "ы", "о", "ь",
)
_RU_DIMINUTIVES = ("чик", "ик", "ек", "ок")
_RU_NOM_ENDINGS = ("", "а", "я", "о", "е", "й", "ь", "ий", "ый")
_STOP_WORDS = {
    "как", "что", "где", "кто", "или", "это", "ты", "вы", "он", "она", "они", "мы",
    "про", "для", "без", "под", "над", "при", "так", "там", "тут", "вот", "уже",
    "еще", "ещё", "если", "тоже", "даже", "просто", "вообще", "ваще", "было",
    "будет", "быть", "может", "надо", "очень", "меня", "тебя", "него", "нее",
    "бог", "ска", "бля", "норм", "похуй", "такой", "такая", "такое", "такие",
}


_TRANSLIT_MULTI: tuple[tuple[str, str], ...] = (
    ("дж", "j"),
    ("щ", "shch"),
    ("ш", "sh"),
    ("ч", "ch"),
    ("ж", "zh"),
    ("х", "kh"),
    ("ц", "ts"),
    ("ю", "yu"),
    ("я", "ya"),
)
_TRANSLIT_CHAR: dict[str, str] = str.maketrans(
    {
        "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
        "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n",
        "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f",
        "ъ": "", "ы": "y", "ь": "", "э": "e",
    }
)


def translit_ru_to_lat(text: str) -> str:
    """Transliterate Cyrillic text into ASCII Latin for cross-script matching."""
    out = _norm_ru(text)
    for src, dst in _TRANSLIT_MULTI:
        out = out.replace(src, dst)
    return out.translate(_TRANSLIT_CHAR)


def phonetic_skeleton(text: str) -> str:
    """Canonical cross-script phonetic key combining RU->Lat translit and spelling equivalents."""
    s = re.sub(r"[^a-z0-9]", "", translit_ru_to_lat(text))
    if not s:
        return ""
    s = s.replace("ph", "f").replace("kh", "h").replace("qu", "kv").replace("sch", "shch")
    s = re.sub(r"c(?!h)", "k", s)
    s = s.replace("w", "v").replace("x", "ks").replace("y", "i").replace("j", "i")
    return re.sub(r"([a-z])\1+", r"\1", s)


def _norm_ru(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower().replace("ё", "е"))


def _ru_lemma_candidates(word: str) -> list[str]:
    """Generate nominative stem candidates for a single Russian inflected token."""
    w = _norm_ru(word)
    if not w:
        return []
    out = [w]
    seen = {w}
    for suf in _RU_SUFFIXES:
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            stem = w[: -len(suf)]
            for end in _RU_NOM_ENDINGS:
                cand = stem + end
                if cand not in seen:
                    seen.add(cand)
                    out.append(cand)
            for dim in _RU_DIMINUTIVES:
                if stem.endswith(dim) and len(stem) - len(dim) >= 4:
                    dstem = stem[: -len(dim)]
                    if dstem not in seen:
                        seen.add(dstem)
                        out.append(dstem)
    return out


class LorebookResolver:
    """Resolves 1/2/3-word Russian inflected entity mentions + Minecraft nicknames into Lorebook snippets."""

    def __init__(
        self,
        entities_path: Path | None = None,
        nicknames_path: Path | None = None,
        *,
        entities_data: dict[str, Any] | None = None,
        nicknames_data: dict[str, str] | None = None,
    ) -> None:
        self.entities: dict[str, dict[str, Any]] = {}
        self.alias_map: dict[str, str] = {}
        self.nickname_map: dict[str, str] = {}
        self.meme_triggers: list[tuple[str, str]] = []

        raw_entities = entities_data
        if raw_entities is None and entities_path and entities_path.exists():
            try:
                raw_entities = json.loads(entities_path.read_text(encoding="utf-8"))
            except Exception:
                logger.exception("Failed to read entities file %s", entities_path)
                raw_entities = {}

        if isinstance(raw_entities, dict):
            ent_map = raw_entities.get("entities", raw_entities)
            if isinstance(ent_map, dict):
                self.entities = {k: v for k, v in ent_map.items() if isinstance(v, dict)}
                for canon, info in self.entities.items():
                    self._register_alias(canon, canon)
                    for alias in info.get("aliases") or []:
                        if alias:
                            self._register_alias(str(alias), canon)
                    for trig in info.get("triggers") or []:
                        t_norm = _norm_ru(str(trig))
                        if t_norm and len(t_norm) >= 3:
                            self.meme_triggers.append((t_norm, canon))
                # Match longer distinctive phrases before shorter sub-phrases
                self.meme_triggers.sort(key=lambda pair: len(pair[0]), reverse=True)

        if nicknames_data is not None:
            for mc_nick, canon in nicknames_data.items():
                if mc_nick and canon:
                    self.nickname_map[mc_nick.strip().lower()] = str(canon).strip()
        elif nicknames_path and nicknames_path.exists():
            try:
                nraw = json.loads(nicknames_path.read_text(encoding="utf-8"))
                nmap = nraw.get("nicknames", nraw) if isinstance(nraw, dict) else {}
                for mc_nick, canon in (nmap or {}).items():
                    if mc_nick and canon:
                        self.nickname_map[str(mc_nick).strip().lower()] = str(canon).strip()
            except Exception:
                logger.exception("Failed to read nicknames file %s", nicknames_path)

    def _register_alias(self, alias: str, canon: str) -> None:
        key = _norm_ru(alias)
        if not key:
            return
        self.alias_map.setdefault(key, canon)
        # Also index distinctive surname / second word for 2-word person names (e.g. "Дмитрий Сивков" -> "сивков")
        parts = key.split()
        if len(parts) == 2 and self.entities.get(canon, {}).get("type") == "person":
            surname = parts[1]
            if len(surname) >= 5 and surname not in _STOP_WORDS and not surname.isdigit():
                self.alias_map.setdefault(surname, canon)

    def resolve_nickname(self, mc_nick: str) -> str:
        return self.nickname_map.get((mc_nick or "").strip().lower(), mc_nick)

    def resolve_to_online(self, token: str, online_players: list[str] | tuple[str, ...]) -> str | None:
        """Resolve an inflected Russian name/alias back to an active MC nickname in online_players."""
        tok_norm = _norm_ru(token)
        if not tok_norm or not online_players:
            return None
        canon_to_online: dict[str, str] = {}
        for pl in online_players:
            pl_clean = (pl or "").strip()
            if not pl_clean:
                continue
            canon_to_online.setdefault(_norm_ru(pl_clean), pl_clean)
            mapped = self.resolve_nickname(pl_clean)
            if mapped:
                canon_to_online.setdefault(_norm_ru(mapped), pl_clean)
        for cand in _ru_lemma_candidates(tok_norm):
            if cand in canon_to_online:
                return canon_to_online[cand]
            mapped_canon = self.alias_map.get(cand)
            if mapped_canon:
                pl_hit = canon_to_online.get(_norm_ru(mapped_canon))
                if pl_hit:
                    return pl_hit
        return None

    def detect_entities(
        self,
        text: str,
        *,
        players: list[str] | None = None,
        scope_mode: str | None = None,
    ) -> list[str]:
        found: list[str] = []
        seen: set[str] = set()

        def _allowed(canon: str) -> bool:
            if scope_mode != "group":
                return True
            info = self.entities.get(canon) or {}
            return str(info.get("dyad_scope") or "").strip().lower() != "dm_only"

        def _add(canon: str) -> None:
            if canon in self.entities and canon not in seen and _allowed(canon):
                seen.add(canon)
                found.append(canon)

        # 0. Explicit phrase triggers (memes / catchphrases) before single-word matching
        norm_text = _norm_ru(text)
        if norm_text and self.meme_triggers:
            for trig, canon in self.meme_triggers:
                if " " in trig or len(trig) >= 7:
                    if trig in norm_text:
                        _add(canon)
                elif re.search(rf"(?<![a-zа-я0-9]){re.escape(trig)}(?![a-zа-я0-9])", norm_text):
                    _add(canon)

        # 1. Explicit players / MC nicknames
        for pl in players or []:
            if not pl:
                continue
            mapped = self.resolve_nickname(pl)
            key = _norm_ru(mapped)
            if key in self.alias_map:
                _add(self.alias_map[key])

        # 2. Tokenize words (keep digits for aliases like "мадина 2")
        tokens = [_norm_ru(t) for t in re.findall(r"[A-Za-zА-ЯЁа-яё0-9_-]+", text or "")]
        if not tokens:
            return found

        # 3. Trigram & bigram matching first (handles "Дмитрий Сивков", "Димас Бушуев", "Саня Картошка", "Мадина 2")
        n = len(tokens)
        for span in (3, 2):
            for i in range(0, n - span + 1):
                window = tokens[i : i + span]
                phrase = " ".join(window)
                if phrase in self.alias_map:
                    _add(self.alias_map[phrase])
                    continue
                # Inflect last token (e.g., "Дмитрия Сивкова" -> "дмитрий сивков", "Сане Картошке" -> "саня картошка")
                first_cands = _ru_lemma_candidates(window[0])[:6] if span == 2 else [window[0]]
                last_cands = _ru_lemma_candidates(window[-1])[:8]
                mid = window[1:-1]
                matched = False
                for fc in first_cands:
                    for lc in last_cands:
                        cand_phrase = " ".join([fc, *mid, lc])
                        if cand_phrase in self.alias_map:
                            _add(self.alias_map[cand_phrase])
                            matched = True
                            break
                    if matched:
                        break

        # 4. Unigram matching with Russian morphology & MC nickname map
        for w in tokens:
            if len(w) < 3 or w in _STOP_WORDS:
                continue
            if w in self.nickname_map:
                _add(self.nickname_map[w])
                continue
            for cand in _ru_lemma_candidates(w):
                if cand in self.alias_map:
                    _add(self.alias_map[cand])
                    break

        return found

    def build_lorebook_block(
        self,
        text: str,
        *,
        players: list[str] | None = None,
        max_entities: int = 3,
        max_facts_per_entity: int = 4,
        scope_mode: str | None = None,
        token_budget_chars: int = 0,
    ) -> tuple[str, list[str]]:
        """Return (formatted_block, matched_entity_names)."""
        names = self.detect_entities(text, players=players, scope_mode=scope_mode)[:max_entities]
        if not names:
            return "", []
        query_words = {
            _norm_ru(w)
            for w in re.findall(r"[А-ЯЁа-яёA-Za-z]{3,}", text or "")
            if _norm_ru(w) not in _STOP_WORDS
        }
        lines: list[str] = []
        emitted_names: list[str] = []
        used_chars = 0
        for name in names:
            info = self.entities[name]
            desc = str(info.get("description") or "").strip()
            attitude = str(info.get("arthur_attitude") or "").strip()
            usage_hint = str(info.get("usage_hint") or "").strip()
            freshness = str(info.get("freshness") or "").strip().lower()

            # Prefer active bitemporal_facts when present; fall back to flat facts list
            bt = info.get("bitemporal_facts")
            if isinstance(bt, list) and bt:
                active_bt = [f for f in bt if isinstance(f, dict) and f.get("status") != "outdated" and f.get("text")]
                if not active_bt and not freshness:
                    freshness = "outdated"
                if freshness == "outdated":
                    pool_bt = [f for f in bt if isinstance(f, dict) and f.get("text")]
                else:
                    pool_bt = active_bt
                pool_bt.sort(
                    key=lambda f: (
                        sum(1 for kw in query_words if kw in _norm_ru(str(f["text"]))),
                        str(f.get("last_seen") or ""),
                    ),
                    reverse=True,
                )
                chosen = [
                    (f"[{f['tag']}] {str(f['text']).strip()}" if f.get("tag") else str(f["text"]).strip())
                    for f in pool_bt[:max_facts_per_entity]
                ]
            else:
                facts = [str(f).strip() for f in (info.get("facts") or []) if str(f).strip()]
                facts.sort(
                    key=lambda f: sum(1 for kw in query_words if kw in _norm_ru(f)),
                    reverse=True,
                )
                chosen = facts[:max_facts_per_entity]

            header = f"- {name}" + (f" ({desc})" if desc else "")
            if freshness == "outdated":
                header += " [старый мем — можно подколоть за древность]"
            elif attitude:
                header += f" [отношение Артура: {attitude}]"
            if usage_hint and freshness != "outdated":
                header += f" [как юзать: {usage_hint}]"
            line = header + (": " + "; ".join(chosen) if chosen else "")
            if token_budget_chars > 0 and lines and (used_chars + len(line) + 1 > token_budget_chars):
                break
            lines.append(line)
            emitted_names.append(name)
            used_chars += len(line) + 1
        return "\n".join(lines), emitted_names


# --- Optional RetICL Retriever (SQLite FTS5 + optional sqlite-vec/FastEmbed) -

@dataclass
class RetICLHit:
    pair_id: str
    setup: str
    arthur: str
    date: str
    score: float
    window_text: str = ""
    scope: str = ""
    speakers: str = ""


class RetICLProtocol(Protocol):
    def search(self, query: str, *, top_k: int = 3, source_filter: str | None = None) -> list[RetICLHit]: ...
    @property
    def ready(self) -> bool: ...
    @property
    def vectors_enabled(self) -> bool: ...


def _fts_query(text: str) -> str:
    tokens = [t.lower() for t in re.findall(r"[A-Za-zА-ЯЁа-яё0-9]{2,}", text or "")][:12]
    if not tokens:
        return ""
    return " OR ".join(f'"{t}"' for t in tokens)


def _normalize_scope_filter(raw: str | None) -> str | None:
    val = (raw or "").strip().lower()
    if val in {"group", "group_safe"}:
        return "group_safe"
    if val in {"dm", "dm_only"}:
        return "dm_only"
    if val == "unknown":
        return "unknown"
    return None


def _unpack_float32(blob: bytes) -> list[float]:
    if not blob or len(blob) % 4 != 0:
        return []
    return list(struct.unpack(f"<{len(blob) // 4}f", blob))


def _cosine_sim(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na > 0.0 and nb > 0.0 else 0.0


def _jaccard_sim(a: str, b: str) -> float:
    sa = set(re.findall(r"[a-zа-яё0-9]{2,}", a.lower()))
    sb = set(re.findall(r"[a-zа-яё0-9]{2,}", b.lower()))
    return len(sa & sb) / len(sa | sb) if sa and sb else 0.0


def _serialize_float32(vec: list[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


def _mmr_select(hits: list[RetICLHit], *, top_k: int, lam: float) -> list[RetICLHit]:
    """Greedy Maximal Marginal Relevance over candidate hits using token Jaccard diversity."""
    if len(hits) <= 1 or top_k <= 0:
        return hits[:top_k]
    max_score = max(h.score for h in hits) or 1.0
    tok_sets = [
        set(re.findall(r"[a-zа-яё0-9]{2,}", f"{h.setup} {h.arthur}".lower()))
        for h in hits
    ]
    selected_idx: list[int] = [0]
    remaining = list(range(1, len(hits)))
    while len(selected_idx) < top_k and remaining:
        best_pos = 0
        best_val = -1e9
        for pos, idx in enumerate(remaining):
            rel = hits[idx].score / max_score
            max_sim = 0.0
            a = tok_sets[idx]
            if a:
                for sidx in selected_idx:
                    b = tok_sets[sidx]
                    if b:
                        sim = len(a & b) / len(a | b)
                        if sim > max_sim:
                            max_sim = sim
            mmr = lam * rel - (1.0 - lam) * max_sim
            if mmr > best_val:
                best_val = mmr
                best_pos = pos
        selected_idx.append(remaining.pop(best_pos))
    return [hits[i] for i in selected_idx]


class SqliteRetICLRetriever:
    """FTS5 BM25 + optional sqlite-vec/FastEmbed hybrid with configurable decay, MMR & order."""

    def __init__(
        self,
        db_path: Path,
        *,
        use_vectors: bool = False,
        embed_model: str = DEFAULT_EMBED_MODEL,
        rrf_k: int = 60,
        recency_boost: float = 0.20,
        half_life_days: float = 180.0,
        vector_weight: float = 0.7,
        text_weight: float = 0.3,
        decay_mode: str = "additive",
        bm25_bypass_threshold: float = 2.0,
        mmr_lambda: float | None = None,
        ascending_order: bool = False,
        min_cosine: float = 0.0,
        dedup_cosine: float | None = None,
        embedder: Any = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.rrf_k = rrf_k
        self.recency_boost = recency_boost
        self.half_life_days = half_life_days
        self.vector_weight = vector_weight
        self.text_weight = text_weight
        self.decay_mode = decay_mode
        self.bm25_bypass_threshold = bm25_bypass_threshold
        self.mmr_lambda = mmr_lambda
        self.ascending_order = ascending_order
        self.min_cosine = float(min_cosine)
        self.dedup_cosine = dedup_cosine
        self._embedder: Any = embedder
        self._vec_module: Any = None
        self._ready = self.db_path.exists()
        self._vectors_enabled = False

        if self._ready and use_vectors:
            if embedder is not None:
                try:
                    import sqlite_vec  # type: ignore[import-not-found]

                    self._vec_module = sqlite_vec
                    self._vectors_enabled = True
                except Exception:
                    self._vectors_enabled = False
            else:
                self._init_vectors(embed_model)

    def _init_vectors(self, embed_model: str) -> None:
        try:
            import sqlite_vec  # type: ignore[import-not-found]
            from fastembed import TextEmbedding  # type: ignore[import-not-found]

            self._vec_module = sqlite_vec
            try:
                self._embedder = TextEmbedding(model_name=embed_model)
            except ValueError:
                if embed_model == DEFAULT_EMBED_MODEL:
                    from fastembed.common.model_description import (  # type: ignore[import-not-found]
                        ModelSource,
                        PoolingType,
                    )

                    TextEmbedding.add_custom_model(
                        model=embed_model,
                        pooling=PoolingType.MEAN,
                        normalization=True,
                        sources=ModelSource(hf=embed_model),
                        dim=384,
                        model_file="onnx/model.onnx",
                    )
                    self._embedder = TextEmbedding(model_name=embed_model)
                else:
                    raise
            self._vectors_enabled = True
            logger.info("RetICL vector hybrid enabled (%s)", embed_model)
        except Exception as exc:
            logger.warning(
                "RetICL vector packages unavailable (%s) — falling back to pure FTS5 BM25",
                type(exc).__name__,
            )
            self._vectors_enabled = False

    @property
    def ready(self) -> bool:
        return self._ready

    @property
    def vectors_enabled(self) -> bool:
        return self._vectors_enabled

    def _open_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        if self._vectors_enabled and self._vec_module is not None:
            conn.enable_load_extension(True)
            self._vec_module.load(conn)
            conn.enable_load_extension(False)
        return conn

    def _embed_query(self, text: str) -> list[float]:
        if hasattr(self._embedder, "query_embed"):
            return next(iter(self._embedder.query_embed([text]))).tolist()
        if hasattr(self._embedder, "embed_query"):
            res = self._embedder.embed_query(text)
            return res.tolist() if hasattr(res, "tolist") else list(res)
        return next(iter(self._embedder.embed([f"query: {text}"]))).tolist()

    def search(self, query: str, *, top_k: int = 3, source_filter: str | None = None) -> list[RetICLHit]:
        if not self._ready or top_k <= 0 or not (query or "").strip():
            return []
        norm_scope = _normalize_scope_filter(source_filter)
        conn = self._open_conn()
        try:
            meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
            cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(reticl_docs)").fetchall()}
            has_source = "source" in cols
            has_scope = "scope" in cols
            has_window = "window_text" in cols
            has_speakers = "speakers" in cols
            vec_ready = self._vectors_enabled and meta.get("vectors_enabled") == "true"
            max_ts = int(meta.get("max_ts") or 0) or int(time.time())
            pool = max(top_k * 5, 24)
            scores: dict[int, float] = {}
            bm25_raw: dict[int, float] = {}

            w_txt = self.text_weight if vec_ready else 1.0
            w_vec = self.vector_weight if vec_ready else 0.0

            q_fts = _fts_query(query)
            if q_fts:
                if norm_scope and has_scope:
                    rows = conn.execute(
                        "SELECT reticl_fts.rowid, bm25(reticl_fts) AS rank "
                        "FROM reticl_fts JOIN reticl_docs d ON d.id = reticl_fts.rowid "
                        "WHERE reticl_fts MATCH ? AND d.scope = ? ORDER BY rank LIMIT ?",
                        (q_fts, norm_scope, pool),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT rowid, bm25(reticl_fts) AS rank FROM reticl_fts "
                        "WHERE reticl_fts MATCH ? ORDER BY rank LIMIT ?",
                        (q_fts, pool),
                    ).fetchall()
                for idx, row in enumerate(rows, start=1):
                    rid = int(row["rowid"])
                    bm25_raw[rid] = abs(float(row["rank"] or 0.0))
                    scores[rid] = scores.get(rid, 0.0) + w_txt / (self.rrf_k + idx)

            if vec_ready and self._embedder is not None:
                q_vec = _serialize_float32(self._embed_query(query))
                if norm_scope and has_scope:
                    vrows = conn.execute(
                        "SELECT rowid, distance FROM reticl_vec "
                        "WHERE embedding MATCH ? AND k = ? AND scope = ? ORDER BY distance",
                        (q_vec, pool, norm_scope),
                    ).fetchall()
                else:
                    vrows = conn.execute(
                        "SELECT rowid, distance FROM reticl_vec WHERE embedding MATCH ? AND k = ? ORDER BY distance",
                        (q_vec, pool),
                    ).fetchall()
                rank_idx = 0
                for row in vrows:
                    cos_sim = 1.0 - float(row["distance"])
                    if self.min_cosine > 0.0 and cos_sim < self.min_cosine:
                        continue
                    rank_idx += 1
                    rid = int(row["rowid"])
                    scores[rid] = scores.get(rid, 0.0) + w_vec / (self.rrf_k + rank_idx)

            if not scores:
                return []

            ph = ",".join("?" for _ in scores)
            sel_cols = ["id", "pair_id", "setup", "arthur", "date", "ts"]
            if has_source:
                sel_cols.append("source")
            if has_scope:
                sel_cols.append("scope")
            if has_window:
                sel_cols.append("window_text")
            if has_speakers:
                sel_cols.append("speakers")
            docs = conn.execute(
                f"SELECT {', '.join(sel_cols)} FROM reticl_docs WHERE id IN ({ph})",
                list(scores.keys()),
            ).fetchall()

            def _score_doc(d: sqlite3.Row) -> tuple[int, RetICLHit]:
                rid = int(d["id"])
                base = scores[rid]
                ts = int(d["ts"] or 0)
                if self.decay_mode == "exp_bypass":
                    # MemTier rule: strong exact lexical hit bypasses recency penalty.
                    if bm25_raw.get(rid, 0.0) >= self.bm25_bypass_threshold:
                        score = base
                    elif ts > 0:
                        age_days = max(0.0, (max_ts - ts) / 86400.0)
                        decay = math.exp(-math.log(2.0) * age_days / max(1.0, self.half_life_days))
                        score = base * max(0.15, decay)
                    else:
                        score = base * 0.5
                elif ts > 0 and self.recency_boost > 0:
                    age_days = max(0.0, (max_ts - ts) / 86400.0)
                    decay = math.pow(0.5, age_days / max(1.0, self.half_life_days))
                    score = base * (1.0 + self.recency_boost * decay)
                else:
                    score = base
                return (
                    rid,
                    RetICLHit(
                        pair_id=str(d["pair_id"]),
                        setup=str(d["setup"]),
                        arthur=str(d["arthur"]),
                        date=str(d["date"]),
                        score=score,
                        window_text=str(d["window_text"]) if has_window else "",
                        scope=str(d["scope"]) if has_scope else "",
                        speakers=str(d["speakers"]) if has_speakers else "",
                    ),
                )

            # Fail-closed filtering: never fall back to unfiltered DM rows when group hits are sparse.
            if norm_scope and has_scope:
                filtered_docs = [d for d in docs if str(d["scope"] or "") == norm_scope]
            elif source_filter in {"dm", "group"} and has_source:
                filtered_docs = [
                    d
                    for d in docs
                    if (str(d["source"] or "").startswith("discord_group") if source_filter == "group" else not str(d["source"] or "").startswith("discord_group"))
                ]
            else:
                filtered_docs = list(docs)

            ranked = [_score_doc(d) for d in filtered_docs]
            ranked.sort(key=lambda item: item[1].score, reverse=True)

            if self.dedup_cosine is not None and ranked:
                vec_map: dict[int, list[float]] = {}
                if vec_ready:
                    cids = [rid for rid, _ in ranked]
                    vph = ",".join("?" for _ in cids)
                    for row in conn.execute(
                        f"SELECT rowid, embedding FROM reticl_vec WHERE rowid IN ({vph})",
                        cids,
                    ).fetchall():
                        vec_map[int(row["rowid"])] = _unpack_float32(row["embedding"])
                deduped: list[RetICLHit] = []
                sel_vecs: list[list[float]] = []
                for rid, hit in ranked:
                    cvec = vec_map.get(rid)
                    if cvec:
                        if any(_cosine_sim(cvec, pv) >= self.dedup_cosine for pv in sel_vecs):
                            continue
                        sel_vecs.append(cvec)
                    else:
                        ctxt = hit.window_text or f"{hit.setup} {hit.arthur}"
                        if any(_jaccard_sim(ctxt, phit.window_text or f"{phit.setup} {phit.arthur}") >= self.dedup_cosine for phit in deduped):
                            continue
                    deduped.append(hit)
                hits = deduped
            else:
                hits = [h for _, h in ranked]

            if self.mmr_lambda is not None and 0.0 <= self.mmr_lambda <= 1.0:
                chosen = _mmr_select(hits, top_k=top_k, lam=self.mmr_lambda)
            else:
                chosen = hits[:top_k]
            if self.ascending_order and len(chosen) > 1:
                chosen = list(reversed(chosen))
            return chosen
        except Exception:
            logger.exception("RetICL search failed")
            return []
        finally:
            conn.close()


# --- Corpus Bundle Loader ---------------------------------------------------

@dataclass
class CorpusBundle:
    corpus_dir: Path | None
    soul_text: str
    soul_source: str
    author_note: str
    fewshots: list[dict[str, str]]
    lorebook: LorebookResolver
    reticl: RetICLProtocol | None
    reticl_k: int
    chat_reticl_k: int = 0
    author_notes: dict[str, str] = field(default_factory=dict)
    fewshots_by_mode: dict[str, list[dict[str, str]]] = field(default_factory=dict)


def _strip_env(name: str, default: str = "") -> str:
    val = (os.getenv(name) or default).strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
        return val[1:-1].strip()
    return val


def load_corpus(
    corpus_dir: Path | str | None = None,
    *,
    reticl_k: int | None = None,
    use_vectors: bool | None = None,
    entities_override: Path | str | None = None,
    fewshots_override: Path | str | None = None,
    author_notes_override: dict[str, str] | None = None,
    decay_mode: str | None = None,
    half_life_days: float | None = None,
    recency_boost: float | None = None,
    vector_weight: float | None = None,
    text_weight: float | None = None,
    mmr_lambda: float | None = None,
    ascending_order: bool | None = None,
    min_cosine: float | None = None,
    dedup_cosine: float | None = None,
    chat_reticl_k: int | None = None,
) -> CorpusBundle:
    """Load SOUL.md, author_note, fewshots, Lorebook, and optional RetICL from CORPUS_DIR or bundled fallback."""
    env_dir = _strip_env("CORPUS_DIR")
    resolved_dir: Path | None = None
    if corpus_dir is not None and str(corpus_dir).strip():
        cand = Path(corpus_dir).expanduser()
        if cand.exists():
            resolved_dir = cand
    elif env_dir:
        cand = Path(env_dir).expanduser()
        if cand.exists():
            resolved_dir = cand
        else:
            logger.warning("CORPUS_DIR=%s does not exist — using bundled app/persona/", cand)

    search_dirs: list[Path] = []
    if resolved_dir is not None:
        if (resolved_dir / "knowledge").is_dir():
            search_dirs.append(resolved_dir / "knowledge")
        search_dirs.append(resolved_dir)
    search_dirs.append(_BUNDLED_PERSONA_DIR)

    # 1. SOUL.md -> system_prompt.txt
    soul_text = ""
    soul_source = "fallback"
    for d in search_dirs:
        for fname in ("SOUL.md", "system_prompt.txt"):
            p = d / fname
            if p.exists():
                soul_text = p.read_text(encoding="utf-8").strip()
                soul_source = str(p)
                break
        if soul_text:
            break

    # 2. author_note.txt (+ optional channel-specific dm/group notes)
    author_note = DEFAULT_AUTHOR_NOTE
    for d in search_dirs:
        p = d / "author_note.txt"
        if p.exists():
            txt = p.read_text(encoding="utf-8").strip()
            if txt:
                author_note = txt
                break
    author_notes: dict[str, str] = {}
    for ch in ("dm", "group"):
        for d in search_dirs:
            p = d / f"author_note_{ch}.txt"
            if p.exists():
                txt = p.read_text(encoding="utf-8").strip()
                if txt:
                    author_notes[ch] = txt
                    break
    if author_notes_override:
        author_notes.update({k: v for k, v in author_notes_override.items() if v})

    # 3. fewshots.json (or explicit override)
    fewshots: list[dict[str, str]] = []
    fewshots_by_mode: dict[str, list[dict[str, str]]] = {}
    fs_candidates: list[Path] = []
    if fewshots_override:
        fs_candidates.append(Path(fewshots_override))
    fs_candidates.extend(d / "fewshots.json" for d in search_dirs)
    for p in fs_candidates:
        if p.exists():
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    for x in raw:
                        if isinstance(x, dict) and x.get("setup") and x.get("arthur"):
                            item = {"setup": str(x["setup"]), "arthur": str(x["arthur"])}
                            mode = str(x.get("mode") or "").strip().lower()
                            if mode:
                                item["mode"] = mode
                            fewshots.append(item)
                            if mode in {"dm", "group"}:
                                fewshots_by_mode.setdefault(mode, []).append(item)
                            elif mode in {"game", "banter", "abstention"}:
                                fewshots_by_mode.setdefault("group", []).append(item)
                    break
            except Exception:
                logger.exception("Failed to read fewshots from %s", p)

    # 4. entities.json (or explicit override) + config/player_nicknames.json
    entities_path: Path | None = None
    if entities_override:
        ep = Path(entities_override)
        if ep.exists():
            entities_path = ep
    if entities_path is None:
        for d in search_dirs:
            p = d / "entities.json"
            if p.exists():
                entities_path = p
                break

    nicknames_path: Path | None = None
    if resolved_dir is not None:
        for rel in ("config/player_nicknames.json", "player_nicknames.json"):
            p = resolved_dir / rel
            if p.exists():
                nicknames_path = p
                break

    lorebook = LorebookResolver(entities_path=entities_path, nicknames_path=nicknames_path)

    # 5. Optional RetICL (strictly gated by RETICL_K > 0)
    effective_k = reticl_k if reticl_k is not None else int(_strip_env("RETICL_K", "0") or "0")
    effective_vec = (
        use_vectors
        if use_vectors is not None
        else _strip_env("RETICL_USE_VECTORS", "false").lower() in {"1", "true", "yes", "on"}
    )
    eff_decay_mode = decay_mode or _strip_env("RETICL_DECAY_MODE", "additive")
    eff_half_life = half_life_days if half_life_days is not None else float(_strip_env("RETICL_HALF_LIFE_DAYS", "180") or "180")
    eff_boost = recency_boost if recency_boost is not None else float(_strip_env("RETICL_RECENCY_BOOST", "0.20") or "0.20")
    eff_vw = vector_weight if vector_weight is not None else float(_strip_env("RETICL_VECTOR_WEIGHT", "0.7") or "0.7")
    eff_tw = text_weight if text_weight is not None else float(_strip_env("RETICL_TEXT_WEIGHT", "0.3") or "0.3")
    raw_mmr = _strip_env("RETICL_MMR_LAMBDA", "")
    eff_mmr = mmr_lambda if mmr_lambda is not None else (float(raw_mmr) if raw_mmr else None)
    eff_asc = (
        ascending_order
        if ascending_order is not None
        else _strip_env("RETICL_ASCENDING", "false").lower() in {"1", "true", "yes", "on"}
    )
    eff_min_cos = (
        min_cosine
        if min_cosine is not None
        else float(_strip_env("RETICL_MIN_COSINE", "0.0") or "0.0")
    )
    raw_dedup = _strip_env("RETICL_DEDUP_COSINE", "")
    eff_dedup_cos = dedup_cosine if dedup_cosine is not None else (float(raw_dedup) if raw_dedup else None)
    eff_chat_k = (
        chat_reticl_k
        if chat_reticl_k is not None
        else int(_strip_env("CHAT_RETICL_K", "0") or "0")
    )
    reticl: RetICLProtocol | None = None
    if (effective_k > 0 or eff_chat_k > 0) and resolved_dir is not None:
        for rel in ("cleaned/reticl_index.sqlite", "reticl_index.sqlite"):
            db_p = resolved_dir / rel
            if db_p.exists():
                reticl = SqliteRetICLRetriever(
                    db_p,
                    use_vectors=effective_vec,
                    recency_boost=eff_boost,
                    half_life_days=eff_half_life,
                    vector_weight=eff_vw,
                    text_weight=eff_tw,
                    decay_mode=eff_decay_mode,
                    mmr_lambda=eff_mmr,
                    ascending_order=eff_asc,
                    min_cosine=eff_min_cos,
                    dedup_cosine=eff_dedup_cos,
                )
                logger.info(
                    "RetICL loaded: db=%s k=%s chat_k=%s vectors=%s decay=%s(hl=%.0fd) min_cos=%.2f dedup=%s mmr=%s asc=%s",
                    db_p.name,
                    effective_k,
                    eff_chat_k,
                    reticl.vectors_enabled,
                    eff_decay_mode,
                    eff_half_life,
                    eff_min_cos,
                    eff_dedup_cos,
                    eff_mmr,
                    eff_asc,
                )
                break
        if reticl is None:
            logger.warning("RETICL_K=%s requested but reticl_index.sqlite not found in %s", effective_k, resolved_dir)

    logger.info(
        "Corpus loaded: source=%s fewshots=%s lore_entities=%s meme_triggers=%s reticl_k=%s",
        soul_source,
        len(fewshots),
        len(lorebook.entities),
        len(lorebook.meme_triggers),
        effective_k,
    )
    return CorpusBundle(
        corpus_dir=resolved_dir,
        soul_text=soul_text,
        soul_source=soul_source,
        author_note=author_note,
        fewshots=fewshots,
        lorebook=lorebook,
        reticl=reticl,
        reticl_k=effective_k,
        chat_reticl_k=eff_chat_k,
        author_notes=author_notes,
        fewshots_by_mode=fewshots_by_mode,
    )
