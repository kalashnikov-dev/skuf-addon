"""Сборка контекста памяти и lifecycle единого SQLite memory.db (FTS5 + sqlite-vec RRF)."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Callable

from app.rag.dream import DreamEngine
from app.rag.embeddings import (
    embed_multimodal,
    embed_query,
    embed_texts,
    embedding_fingerprint,
    embeddings_configured,
    get_embedding_spec,
)
from app.rag.episodes import PROTECTED_INCIDENT_TAGS, maybe_build_episode_for_event
from app.rag.facts import GLOBAL_SCOPE, FactStore, _format_relative_age, _normalize, normalize_scope, private_scope
from app.rag.ingest import ingest_knowledge
from app.rag.retriever import Retriever, RetrieverProtocol, is_archive_vision_recall, should_use_semantic_vector
from app.rag.session import SessionMemory
from app.rag.settings import get_rag_settings
from app.rag.sqlite_store import SqliteMemoryStore
from app.security import is_t0_injection

logger = logging.getLogger("observer.rag.pipeline")

_T0_FORGET_RE = re.compile(
    r"(?:\bправил\w*\b|\bпромпт\w*\b|\bсистем\w*\b|\bинструкц\w*\b|\bличность\w*\b|\bхарактер\w*\b|\bроль\s+бог\w*\b)",
    re.IGNORECASE | re.UNICODE,
)


@dataclass
class ForgetResult:
    forgotten: bool
    matched_text: str = ""
    blocked: str | None = None  # t0_protected | forbidden_other_player | incident_protected | not_found
    scope: str = GLOBAL_SCOPE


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

    def _schedule_episode_vector(self, episode_id: int, text: str, scope: str) -> None:
        if not self.semantic_ready or self.store is None or not self.store.vec_ready:
            return
        store = self.store

        def _work() -> None:
            try:
                vec = embed_query(text[:2000])
                if vec:
                    store.set_episode_vector(episode_id, scope, vec)
            except Exception:
                logger.exception("Async episode vector write failed (episode_id=%s)", episode_id)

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
                if self.facts is not None and result.facts:
                    recalled_items = [
                        (str(hit.get("scope") or resolved_scope), str(hit.get("text") or ""))
                        for hit in result.facts
                        if hit.get("text")
                    ]
                    self.facts.reinforce_recalled(recalled_items)
                if self.store is not None and getattr(result, "episodes", None):
                    for ep in result.episodes:
                        eid = int(ep.get("id") or 0)
                        if eid > 0:
                            self.store.reinforce_episode(eid)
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

    def forget_fact(
        self,
        target_query: str,
        *,
        player: str | None = None,
        scope: str = GLOBAL_SCOPE,
    ) -> ForgetResult:
        """Explicit 'забудь X' with T0 protection and multiplayer scope/author boundaries."""
        cleaned = (target_query or "").strip()
        resolved_scope = normalize_scope(scope)
        if not cleaned or is_t0_injection(f"забудь {cleaned}") or _T0_FORGET_RE.search(cleaned):
            return ForgetResult(forgotten=False, blocked="t0_protected", scope=resolved_scope)
        if not self.ready or self.facts is None:
            return ForgetResult(forgotten=False, blocked="not_found", scope=resolved_scope)

        speaker_low = (player or "").strip().lower()
        search_scopes = [resolved_scope]
        if resolved_scope.startswith("private:"):
            owner_low = resolved_scope.split(":", 1)[1].strip().lower()
            if speaker_low and speaker_low != owner_low:
                return ForgetResult(forgotten=False, blocked="forbidden_other_player", scope=resolved_scope)
            search_scopes = [resolved_scope, GLOBAL_SCOPE]

        candidates: list[Any] = []
        seen_keys: set[tuple[str, str]] = set()
        for sc in search_scopes:
            for f in self.facts.find_forget_matches(cleaned, scope=sc, limit=5):
                fk = (normalize_scope(f.scope), _normalize(f.text))
                if fk not in seen_keys:
                    seen_keys.add(fk)
                    candidates.append(f)

        if not candidates and self.store is not None:
            qvec: list[float] | None = None
            if self.semantic_ready and self.store.vec_ready:
                try:
                    qvec = embed_query(cleaned[:2000]) or None
                except Exception:
                    qvec = None
            for sc in search_scopes:
                hits = self.store.search_facts(
                    cleaned,
                    query_vector=qvec,
                    allowed_scopes={sc},
                    limit=5,
                    include_dormant=True,
                )
                for h in hits:
                    txt = str(h.get("text") or "").strip()
                    if not txt:
                        continue
                    for f in self.facts.all(scope=sc):
                        if _normalize(f.text) == _normalize(txt):
                            fk = (sc, _normalize(f.text))
                            if fk not in seen_keys:
                                seen_keys.add(fk)
                                candidates.append(f)
                            break

        if self.store is not None and resolved_scope == GLOBAL_SCOPE:
            ep_hits = self.store.search_episodes(
                cleaned,
                query_vector=None,
                allowed_scopes={GLOBAL_SCOPE},
                limit=3,
                include_dormant=True,
            )
            for ep in ep_hits:
                if str(ep.get("emotion_tag") or "").lower() in PROTECTED_INCIDENT_TAGS:
                    ep_parts_raw = ep.get("participants") or "[]"
                    ep_parts = (
                        {str(p).lower() for p in json.loads(ep_parts_raw)}
                        if isinstance(ep_parts_raw, str)
                        else set()
                    )
                    if not speaker_low or speaker_low in ep_parts or not ep_parts or not candidates:
                        return ForgetResult(
                            forgotten=False,
                            matched_text=str(ep.get("summary") or ""),
                            blocked="incident_protected",
                            scope=resolved_scope,
                        )

        if not candidates:
            return ForgetResult(forgotten=False, blocked="not_found", scope=resolved_scope)

        forgotten_texts: list[str] = []
        blocked_other: str | None = None
        for cand in candidates:
            cand_scope = normalize_scope(cand.scope)
            if cand_scope.startswith("private:"):
                if self.facts.invalidate(
                    cand.text,
                    reason=f"explicit_forget:{player or 'player'}",
                    scope=cand_scope,
                ):
                    forgotten_texts.append(cand.text)
                continue

            # Global scope: requester can forget unattributed or self-authored facts, never another player's fact
            src_low = (cand.source_player or "").strip().lower()
            subj_low = (cand.subject or "").strip().lower()
            is_other_author = bool(src_low and speaker_low and src_low != speaker_low)
            is_other_subject = bool(not src_low and subj_low and speaker_low and subj_low != speaker_low)
            if is_other_author or is_other_subject:
                blocked_other = blocked_other or cand.text
                continue
            if self.facts.invalidate(
                cand.text,
                reason=f"explicit_forget:{player or 'player'}",
                scope=cand_scope,
            ):
                forgotten_texts.append(cand.text)

        if forgotten_texts:
            return ForgetResult(
                forgotten=True,
                matched_text="; ".join(forgotten_texts),
                scope=resolved_scope,
            )

        if blocked_other is not None:
            return ForgetResult(
                forgotten=False,
                matched_text=blocked_other,
                blocked="forbidden_other_player",
                scope=resolved_scope,
            )
        return ForgetResult(forgotten=False, blocked="not_found", scope=resolved_scope)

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
        protected: bool | None = None,
        importance: float | None = None,
        source_turn_ids: list[int] | None = None,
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
            protected=protected,
            importance=importance,
            source_turn_ids=source_turn_ids,
        )

    def update_relations_from_events(
        self,
        events: list[Any],
        *,
        resolve_name: Callable[[str], str] | None = None,
    ) -> None:
        """Deterministically nudge slow respect/annoyance/trust axes from server events."""
        if not self.ready or self.store is None or not events:
            return
        resolve = resolve_name or (lambda s: s)
        ignored = {"кто-то", "кого-то", "server", "claude", "none", "бог а", "bog a", "boga", "артур"}

        def _canon(raw: Any) -> tuple[str, str] | None:
            s = str(raw or "").strip()
            if not s or s.lower() in ignored:
                return None
            name = resolve(s).strip() or s
            key = name.lower()
            if key in ignored:
                return None
            return key, name

        def _nudge(raw_who: Any, *, dr: float = 0.0, da: float = 0.0, dt: float = 0.0) -> None:
            pair = _canon(raw_who)
            if pair is None:
                return
            key, name = pair
            cur = self.store.get_player_relation(key) or {
                "respect": 0.5,
                "annoyance": 0.2,
                "trust": 0.5,
                "labels": [],
            }
            self.store.upsert_player_relation(
                player_key=key,
                display_name=name,
                respect=float(cur["respect"]) + dr,
                annoyance=float(cur["annoyance"]) + da,
                trust=float(cur["trust"]) + dt,
                labels=list(cur.get("labels") or []),
            )

        for ev in events:
            if isinstance(ev, dict):
                etype = str(ev.get("type") or "")
                player = ev.get("player")
                payload = ev.get("payload") or {}
            else:
                etype = str(getattr(ev, "type", "") or "")
                player = getattr(ev, "player", None)
                payload = getattr(ev, "payload", {}) or {}
            data = payload if isinstance(payload, dict) else {}

            if etype == "quest_milestone":
                _nudge(player, dr=0.03, da=-0.02, dt=0.02)
            elif etype in {"advancement", "dimension"}:
                _nudge(player, dr=0.02, dt=0.01)
            elif etype == "tilt_discharge":
                who = data.get("nearest_player") or player
                _nudge(who, dr=-0.03, da=0.06)
            elif etype == "death":
                _nudge(player, dr=-0.01, da=0.02)
            elif etype == "player_report":
                target = data.get("target")
                is_self = bool(data.get("self_report")) or str(target or "").strip().lower() in {
                    "бог а",
                    "bog a",
                    "boga",
                    "артур",
                }
                if is_self:
                    _nudge(player, dr=-0.02, da=0.08, dt=-0.04)
                else:
                    _nudge(player, dt=-0.02)
                    _nudge(target, da=0.03)

    def format_relations_and_arc_hint(
        self,
        players: list[str] | None = None,
        *,
        resolve_name: Callable[[str], str] | None = None,
        max_players: int = 3,
    ) -> str:
        """Compact relations + StoryArc tail injected outside immutable T0."""
        if not self.ready or self.store is None:
            return ""
        resolve = resolve_name or (lambda s: s)
        blocks: list[str] = []

        rel_lines: list[str] = []
        seen: set[str] = set()
        for raw in players or []:
            canon = resolve(raw or "").strip() or (raw or "").strip()
            key = canon.lower()
            if not key or key in seen:
                continue
            seen.add(key)
            rel = self.store.get_player_relation(key)
            if rel is None:
                continue
            labels = list(rel.get("labels") or [])
            r = float(rel["respect"])
            a = float(rel["annoyance"])
            t = float(rel["trust"])
            # Emit only when non-baseline or explicitly labeled so idle baselines stay silent
            if not labels and abs(r - 0.5) < 0.04 and abs(a - 0.2) < 0.04 and abs(t - 0.5) < 0.04:
                continue
            lbl_str = f" · ярлыки: {', '.join(labels)}" if labels else ""
            rel_lines.append(f"- {rel['display_name']}: уважение={r:.2f}, раздражение={a:.2f}, доверие={t:.2f}{lbl_str}")
            if len(rel_lines) >= max_players:
                break
        if rel_lines:
            blocks.append("[ОТНОШЕНИЯ С ИГРОКАМИ]\n" + "\n".join(rel_lines))

        arc = self.store.get_story_arc("main")
        if arc:
            blocks.append("[СЮЖЕТ СЕЗОНА]\n" + arc)

        return "\n\n".join(blocks).strip()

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
            payload_dict = payload if isinstance(payload, dict) else {}
            text, _ = format_game_event(etype, player, payload_dict)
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
            tid = self.session.add(
                "event",
                text,
                player=player,
                event_type=etype,
                persist_vector=persist,
                scope=resolved_scope,
            )
            if self.store is not None:
                ep = maybe_build_episode_for_event(etype, player, payload_dict)
                if ep is not None:
                    eid = self.store.add_episode(
                        summary=ep.summary,
                        participants=ep.participants,
                        emotion_tag=ep.emotion_tag,
                        importance=ep.importance,
                        scope=resolved_scope,
                        source_turn_ids=[tid] if tid else [],
                    )
                    if eid and self.semantic_ready:
                        self._schedule_episode_vector(eid, ep.summary, resolved_scope)

    def record_call_episode(
        self,
        *,
        player: str,
        turns: int,
        reason: str = "hangup",
        scope: str = GLOBAL_SCOPE,
        source_turn_ids: list[int] | None = None,
    ) -> int:
        """Persist a voice-call episode when a live conversation actually occurred."""
        if not self.ready or self.store is None or turns <= 0:
            return 0
        resolved_scope = normalize_scope(scope)
        who = (player or "Игрок").strip() or "Игрок"
        summary = f"Созвон /boga call с {who} завершился ({reason}, реплик: {int(turns)})."
        eid = self.store.add_episode(
            summary=summary,
            participants=[who],
            emotion_tag="call",
            importance=0.80,
            scope=resolved_scope,
            source_turn_ids=source_turn_ids or [],
        )
        if eid and self.semantic_ready:
            self._schedule_episode_vector(eid, summary, resolved_scope)
        return eid

    def pick_proactive_memory_followup(
        self,
        player: str,
        *,
        min_age_sec: float = 1200.0,
        now: float | None = None,
    ) -> dict[str, Any] | None:
        """Pick an older unresolved T1/T2 fact or plan for proactive DM follow-up."""
        if not self.ready or self.facts is None:
            return None
        who = (player or "").strip()
        if not who:
            return None
        cur = time.time() if now is None else now
        who_low = who.lower()
        pscope = private_scope(who)

        candidates: list[tuple[int, float, Any]] = []
        seen: set[str] = set()
        for sc in (pscope, GLOBAL_SCOPE):
            for f in self.facts.all(scope=sc):
                if getattr(f, "invalid_at", None) is not None:
                    continue
                if float(getattr(f, "strength", 1.0)) <= 0.25:
                    continue
                age = cur - float(f.ts or 0.0)
                if age < min_age_sec:
                    continue
                if sc == GLOBAL_SCOPE:
                    src = (f.source_player or "").strip().lower()
                    subj = (f.subject or "").strip().lower()
                    if src != who_low and subj != who_low:
                        continue
                norm = _normalize(f.text)
                if not norm or norm in seen:
                    continue
                seen.add(norm)
                tag = (f.tag or "").strip()
                prio = 0 if tag in {"План", "Цель", "Обещание"} else (1 if f.tier == "T1" else 2)
                last_acc = float(getattr(f, "last_accessed_ts", 0.0) or f.ts or 0.0)
                candidates.append((prio, last_acc, f))

        if not candidates:
            return None
        candidates.sort(key=lambda item: (item[0], item[1]))
        chosen = candidates[0][2]
        return {
            "fact_text": chosen.text,
            "tier": chosen.tier,
            "tag": chosen.tag,
            "age_human": _format_relative_age(chosen.ts, now=cur),
            "scope": chosen.scope,
        }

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

    def add_pending_intervention(self, **kwargs: Any) -> dict[str, Any]:
        if not self.ready or self.store is None:
            return {"ok": False, "reason": "memory_not_ready"}
        return self.store.add_pending_intervention(**kwargs)

    def list_pending_interventions(self, *, status: str | None = "pending") -> list[dict[str, Any]]:
        if not self.ready or self.store is None:
            return []
        return self.store.list_pending_interventions(status=status)

    def mark_pending_status(self, row_id: int, status: str) -> bool:
        if not self.ready or self.store is None:
            return False
        return self.store.mark_pending_status(row_id, status)

    def prune_expired_pending(self, *, now: float | None = None) -> int:
        if not self.ready or self.store is None:
            return 0
        return self.store.prune_expired_pending(now=now)

    def cancel_pending_for_requester(self, requester: str) -> int:
        if not self.ready or self.store is None:
            return 0
        return self.store.cancel_pending_for_requester(requester)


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
