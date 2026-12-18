"""Sleep-time memory consolidation v2 (NREM + frontier-only REM) with soft invalidation and rollback.

Responsibilities:
1. NREM (deterministic + provenance verification, 0 LLM calls):
   - Recalculate FadeMem Weibull strength for active facts/episodes and baseline decay for player_relations.
   - Verify source_turn_ids provenance against history; softly invalidate non-explicit records with missing turns.
   - Promote T2 -> T1 at >= min_confirmations without aggressive summarization.
   - Convert stale unfulfilled promises/plans (>= stale_plan_days) into missed-plan roasts.
2. REM (strictly frontier models via deny-pattern guard on DREAM_ROUTES, DREAM_REASONING_EFFORT=high):
   - Optional semantic T2 merge & contradiction check, plus StoryArc (<=5 lines) & player_relations labels (<=3).
   - Never downgrades to weak/lite models: skips REM (rem_skipped_reason="no_frontier_route") if none available.
3. Full snapshot diff persisted to MEMORY_DIR/dream_history/<dream_id>.json for rollback(dream_id).
4. IdleDreamDaemon: background asyncio loop triggered only during idle windows.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from app.rag.facts import GLOBAL_SCOPE, FactStore, _content_stems, _normalize, _parse_turn_ids, normalize_scope
from app.rag.sqlite_store import compute_fademem_strength
from app.security import strip_think_and_html

logger = logging.getLogger("observer.rag.dream")

# Deny-pattern ONLY (never blocks :free frontier models; no hardcoded model allowlist).
_WEAK_REM_MODEL_DENY_RE = re.compile(
    r"(?:^|[-_:/])(?:flash[-_]?lite|nano|mini|haiku|tiny|small|8b|7b|3b|1b)(?:$|[-_:/])",
    re.IGNORECASE,
)

_PLAN_PROMISE_RE = re.compile(
    r"(?:\bобеща\w*\b|\bсобира\w*\b|\bпланиру\w*\b|\bклянусь\b|\bдо\s+завтра\b|\bдо\s+утра\b|\bпострою\b|\bсделаю\b)",
    re.IGNORECASE | re.UNICODE,
)

_DREAM_T2_MERGE_SYSTEM = (
    "Ты — ночной консолидатор памяти (Dreaming) для ИИ-наблюдателя.\n"
    "Тебе передан список активных T2-фактов (кандидатов из чата).\n"
    "Найди и сгруппируй ТОЛЬКО семантически эквивалентные или взаимоподтверждающие перефразы "
    "ОДНОГО И ТОГО ЖЕ факта (например, про одну роль человека или одно место/событие).\n"
    "СТРОГО ЗАПРЕЩЕНО объединять:\n"
    "- факты с разными/конфликтующими числами или координатами;\n"
    "- разные, не связанные между собой факты об одном и том же человеке.\n"
    "Верни СТРОГО JSON:\n"
    '{"clusters": [{"source_texts": ["точный текст 1", "точный текст 2"], '
    '"canonical": "короткая чистая формулировка", "subject": "имя или null", "tag": "Факт|Мем"}]}\n'
    'Если объединять нечего — верни {"clusters": []}.'
)

_DREAM_CONTRADICTION_SYSTEM = (
    "Ты — ночной консолидатор памяти (Dreaming) для ИИ-наблюдателя.\n"
    "Тебе передан список активных T1-фактов с их временными метками (ts).\n"
    "Найди ТОЛЬКО явные противоречия, где БОЛЕЕ НОВЫЙ факт напрямую опровергает или "
    "делает устаревшим БОЛЕЕ СТАРЫЙ факт (например, человек сменил работу/город/игру).\n"
    "НЕ трогай шутки/мемы и НЕ объединяй разные факты без явного противоречия.\n"
    'Верни строго JSON: {"invalidate": [{"text": "точный текст старого факта", "reason": "кратко почему устарел"}]}\n'
    'Если противоречий нет — верни {"invalidate": []}.'
)

_DREAM_REM_REFLECT_SYSTEM = (
    "Ты — REM-фаза ночного сна Бога А (Артура) в Minecraft.\n"
    "На основе фактов, эпизодов, отношений и текущего StoryArc обнови:\n"
    "1. Краткий StoryArc сезона (строго 1..5 коротких строк по факту без воды).\n"
    "2. Короткие ярлыки/обиды на игроков (до 3 штук на игрока, только по реальным событиям).\n"
    "НЕ придумывай несуществующих событий. Верни СТРОГО JSON:\n"
    '{"story_arc": "строка 1\\nстрока 2", "relation_labels": {"player_key": ["ярлык1", "ярлык2"]}}'
)


def is_frontier_rem_route(route_or_model: Any) -> bool:
    """True unless route/model matches weak-tier deny pattern (allows paid & :free frontier models)."""
    if route_or_model is None:
        return False
    model_id = getattr(route_or_model, "model_id", None)
    if not model_id:
        s = str(route_or_model).strip()
        if ":" in s and not s.startswith(":"):
            model_id = s.split(":", 1)[1]
        else:
            model_id = s
    cleaned = str(model_id or "").strip()
    if not cleaned:
        return False
    return not bool(_WEAK_REM_MODEL_DENY_RE.search(cleaned))


@dataclass
class DreamReport:
    dream_id: str
    dry_run: bool
    promoted: list[str] = field(default_factory=list)
    merged: list[dict[str, Any]] = field(default_factory=list)
    invalidated: list[dict[str, str]] = field(default_factory=list)
    t1_after: int = 0
    t2_after: int = 0
    used_llm: bool = False
    ts: float = 0.0
    fademem_decayed: int = 0
    provenance_flagged: list[str] = field(default_factory=list)
    stale_plans_roasted: list[str] = field(default_factory=list)
    rem_ran: bool = False
    rem_skipped_reason: str | None = None
    relation_labels_updated: dict[str, list[str]] = field(default_factory=dict)
    story_arc_updated: bool = False


class DreamEngine:
    """Two-phase NREM/REM sleep engine over SQLite memory.db with full rollback support."""

    def __init__(
        self,
        fact_store: FactStore,
        history_dir: Path,
        *,
        router: Any = None,
        stale_plan_days: float = 2.0,
    ) -> None:
        self.facts = fact_store
        self.history_dir = Path(history_dir)
        self.router = router
        self.stale_plan_days = max(0.5, float(stale_plan_days))

    def _has_frontier_rem_route(self) -> tuple[bool, str | None]:
        if self.router is None or not getattr(self.router, "ready", False):
            return False, "router_unavailable"
        routes = getattr(self.router, "routes", None)
        if isinstance(routes, list):
            eligible = [r for r in routes if is_frontier_rem_route(r)]
            if not eligible:
                return False, "no_frontier_route"
            return True, None
        # Test stub without .routes attribute: check optional model_id hint if present
        mid = getattr(self.router, "model_id", None)
        if mid and not is_frontier_rem_route(mid):
            return False, "no_frontier_route"
        return True, None

    def _complete_frontier(self, messages: list[dict[str, Any]], *, effort: str) -> Any:
        routes = getattr(self.router, "routes", None)
        if isinstance(routes, list):
            return self.router.complete(
                messages,
                temperature=0.0,
                max_tokens=None,
                reasoning_effort=effort,
                response_format={"type": "json_object"},
                route_filter=is_frontier_rem_route,
            )
        return self.router.complete(
            messages,
            temperature=0.0,
            max_tokens=None,
            reasoning_effort=effort,
            response_format={"type": "json_object"},
        )

    def _consolidate_t2_llm(self, *, scope: str = GLOBAL_SCOPE) -> list[dict[str, Any]]:
        ok, _ = self._has_frontier_rem_route()
        if not ok:
            return []
        t2 = self.facts.by_tier("T2", scope=scope)
        if len(t2) < 2:
            return []
        active_by_norm = {_normalize(f.text): f.text for f in t2}
        payload = [
            {
                "text": f.text,
                "tag": f.tag,
                "subject": f.subject,
                "player": f.source_player,
                "confirmations": f.confirmations,
                "ts": int(f.ts),
            }
            for f in t2[-50:]
        ]
        try:
            effort = (os.getenv("DREAM_REASONING_EFFORT") or "high").strip().lower()
            res = self._complete_frontier(
                [
                    {"role": "system", "content": _DREAM_T2_MERGE_SYSTEM},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
                ],
                effort=effort,
            )
            cleaned = strip_think_and_html(res.content)
            m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
            if not m:
                return []
            parsed = json.loads(m.group(0))
            raw_clusters = parsed.get("clusters") or []
            out: list[dict[str, Any]] = []
            used_norms: set[str] = set()
            for cl in raw_clusters:
                if not isinstance(cl, dict):
                    continue
                canonical = str(cl.get("canonical") or "").strip()
                raw_sources = cl.get("source_texts")
                if not canonical or not isinstance(raw_sources, list):
                    continue
                valid_sources: list[str] = []
                cluster_norms: set[str] = set()
                for s in raw_sources:
                    sn = _normalize(str(s or ""))
                    if sn in active_by_norm and sn not in used_norms and sn not in cluster_norms:
                        valid_sources.append(active_by_norm[sn])
                        cluster_norms.add(sn)
                if len(valid_sources) < 2:
                    continue
                used_norms.update(cluster_norms)
                subj = cl.get("subject")
                out.append(
                    {
                        "source_texts": valid_sources,
                        "canonical": canonical,
                        "subject": str(subj).strip() if subj else None,
                        "tag": str(cl.get("tag") or "Факт").strip() or "Факт",
                    }
                )
            return out
        except Exception:
            logger.exception("Dream LLM T2 consolidation check failed — continuing")
            return []

    def _find_contradictions_llm(self, *, scope: str = GLOBAL_SCOPE) -> list[dict[str, str]]:
        ok, _ = self._has_frontier_rem_route()
        if not ok:
            return []
        t1 = self.facts.by_tier("T1", scope=scope)
        if len(t1) < 2:
            return []
        by_norm = {_normalize(f.text): f for f in t1}
        payload = [
            {"text": f.text, "tag": f.tag, "ts": int(f.ts), "player": f.source_player}
            for f in t1[-60:]
        ]
        try:
            effort = (os.getenv("DREAM_REASONING_EFFORT") or "high").strip().lower()
            res = self._complete_frontier(
                [
                    {"role": "system", "content": _DREAM_CONTRADICTION_SYSTEM},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
                ],
                effort=effort,
            )
            cleaned = strip_think_and_html(res.content)
            m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
            if not m:
                return []
            parsed = json.loads(m.group(0))
            items = parsed.get("invalidate") or []
            out: list[dict[str, str]] = []
            for it in items:
                if isinstance(it, dict) and str(it.get("text") or "").strip():
                    txt = str(it["text"]).strip()
                    target_fact = by_norm.get(_normalize(txt))
                    if target_fact is not None and target_fact.protected:
                        # Protected explicit/coord facts cannot be dropped by ungrounded LLM hallucination:
                        # require another active T1 fact with overlapping stems and newer timestamp.
                        t_stems = _content_stems(target_fact.text)
                        has_newer_related = any(
                            other is not target_fact
                            and float(other.ts) >= float(target_fact.ts)
                            and len(t_stems & _content_stems(other.text)) >= 1
                            for other in t1
                        )
                        if not has_newer_related:
                            continue
                    out.append(
                        {
                            "text": txt,
                            "reason": str(it.get("reason") or "superseded").strip(),
                        }
                    )
            return out
        except Exception:
            logger.exception("Dream LLM contradiction check failed — NREM pass still applied")
            return []

    def _reflect_relations_and_arc_llm(self) -> tuple[dict[str, list[str]], str | None]:
        """Frontier REM reflection updating player_relations labels (<=3) and StoryArc (<=5 lines)."""
        store = self.facts.store
        relations = store.list_player_relations() if hasattr(store, "list_player_relations") else []
        # Strictly GLOBAL_SCOPE only so private DM secrets never leak into global StoryArc
        t1 = self.facts.by_tier("T1", scope=GLOBAL_SCOPE)[-30:]
        eps = store.load_episodes(scope=GLOBAL_SCOPE, limit=15) if hasattr(store, "load_episodes") else []
        cur_arc = store.get_story_arc("main") if hasattr(store, "get_story_arc") else ""
        if not t1 and not eps and not relations:
            return {}, None

        known_player_keys: set[str] = {
            str(r.get("player_key") or "").strip().lower()
            for r in relations
            if str(r.get("player_key") or "").strip()
        }
        for f in t1:
            for nm in (f.source_player, f.subject):
                s = str(nm or "").strip().lower()
                if s:
                    known_player_keys.add(s)
        for ep in eps:
            raw_parts = ep.get("participants") or "[]"
            try:
                plist = json.loads(raw_parts) if isinstance(raw_parts, str) else raw_parts
            except Exception:
                plist = []
            for p in plist if isinstance(plist, list) else []:
                s = str(p or "").strip().lower()
                if s:
                    known_player_keys.add(s)

        payload = {
            "story_arc": cur_arc,
            "relations": [
                {
                    "player_key": r["player_key"],
                    "display_name": r["display_name"],
                    "respect": r["respect"],
                    "annoyance": r["annoyance"],
                    "trust": r["trust"],
                    "labels": r["labels"],
                }
                for r in relations[:10]
            ],
            "facts": [{"text": f.text, "tag": f.tag, "player": f.source_player} for f in t1],
            "episodes": [{"summary": e.get("summary"), "tag": e.get("emotion_tag")} for e in eps],
        }
        try:
            effort = (os.getenv("DREAM_REASONING_EFFORT") or "high").strip().lower()
            res = self._complete_frontier(
                [
                    {"role": "system", "content": _DREAM_REM_REFLECT_SYSTEM},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
                ],
                effort=effort,
            )
            cleaned = strip_think_and_html(res.content)
            m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
            if not m:
                return {}, None
            parsed = json.loads(m.group(0))
            if not isinstance(parsed, dict):
                return {}, None
            raw_labels = parsed.get("relation_labels")
            labels_out: dict[str, list[str]] = {}
            if isinstance(raw_labels, dict):
                for k, v in raw_labels.items():
                    pk = str(k or "").strip().lower()
                    if pk and pk in known_player_keys and isinstance(v, list):
                        clean_lbs = [str(x).strip() for x in v if str(x).strip()][:3]
                        if clean_lbs:
                            labels_out[pk] = clean_lbs
            arc_val = parsed.get("story_arc")
            arc_out = str(arc_val).strip() if isinstance(arc_val, str) and arc_val.strip() else None
            return labels_out, arc_out
        except Exception:
            logger.exception("Dream REM reflection failed")
            return {}, None

    def _run_nrem_pass(self, *, now: float, dry_run: bool) -> dict[str, Any]:
        """Deterministic NREM: FadeMem recalculation, provenance checks, stale-plan roasts, baseline decay."""
        store = self.facts.store
        decayed_count = 0
        provenance_flagged: list[str] = []
        stale_roasted: list[str] = []
        stale_cutoff = self.stale_plan_days * 86400.0

        active_facts = self.facts.all()
        for f in active_facts:
            # 1) Provenance verification on non-explicit facts carrying source_turn_ids
            turns = _parse_turn_ids(f.source_turn_ids)
            if turns and f.origin != "explicit" and hasattr(store, "history_rows_by_ids"):
                rows = store.history_rows_by_ids(turns)
                if not rows:
                    provenance_flagged.append(f.text)
                    if not dry_run:
                        self.facts.invalidate(f.text, reason="missing_provenance", scope=normalize_scope(f.scope))
                    continue

            # 2) FadeMem decay recalculation
            eff = compute_fademem_strength(f, now=now)
            if abs(eff - float(f.strength)) >= 0.02:
                decayed_count += 1
                if not dry_run:
                    f.strength = round(eff, 4)
                    self.facts._sync_fact(f)

            # 3) Stale unfulfilled plan -> missed-plan roast
            age = max(0.0, now - float(f.ts or now))
            if (
                age >= stale_cutoff
                and f.tag != "Провал"
                and "так и не сделал" not in f.text.lower()
                and _PLAN_PROMISE_RE.search(f.text)
            ):
                who = (f.subject or f.source_player or "Игрок").strip()
                roast_text = f"Протухшее обещание {who}: «{f.text}» — так и не сделал"
                stale_roasted.append(f.text)
                if not dry_run:
                    sc = normalize_scope(f.scope)
                    self.facts.invalidate(f.text, reason="stale_plan_roasted", scope=sc)
                    self.facts.remember(
                        roast_text,
                        origin="dream",
                        subject=who,
                        player=f.source_player,
                        tier="T1",
                        tag="Провал",
                        scope=sc,
                        protected=False,
                        importance=0.75,
                    )

        # Also update FadeMem strength on episodes & relation baseline decay
        if hasattr(store, "load_episodes"):
            for ep in store.load_episodes(limit=200):
                ep_turns = _parse_turn_ids(ep.get("source_turn_ids"))
                if ep_turns and hasattr(store, "history_rows_by_ids"):
                    if not store.history_rows_by_ids(ep_turns):
                        provenance_flagged.append(str(ep.get("summary") or ""))
                        if not dry_run:
                            store.invalidate_episode(int(ep["id"]), reason="missing_provenance", ts=now)
                        continue
                eff_ep = compute_fademem_strength(
                    tier="T1",
                    ts=float(ep.get("ts") or now),
                    last_accessed_ts=float(ep.get("last_accessed_ts") or ep.get("ts") or now),
                    importance=float(ep.get("importance") or 0.75),
                    protected=False,
                    strength=float(ep.get("strength") if ep.get("strength") is not None else 1.0),
                    now=now,
                )
                if abs(eff_ep - float(ep.get("strength") or 1.0)) >= 0.02:
                    decayed_count += 1
                    if not dry_run:
                        with store._lock, store._conn:
                            store._conn.execute(
                                "UPDATE episodes SET strength = ? WHERE id = ?",
                                (round(eff_ep, 4), int(ep["id"])),
                            )

        if not dry_run and hasattr(store, "apply_relation_baseline_decay"):
            store.apply_relation_baseline_decay(now=now)

        return {
            "fademem_decayed": decayed_count,
            "provenance_flagged": provenance_flagged,
            "stale_plans_roasted": stale_roasted,
        }

    def run(
        self,
        *,
        dry_run: bool = False,
        min_confirmations: int = 2,
        use_llm: bool = True,
    ) -> DreamReport:
        now = time.time()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        dream_id = f"dream_{stamp}_{secrets.token_hex(3)}"

        store = self.facts.store
        pre_snapshot = self.facts.snapshot()
        rel_snapshot = store.list_player_relations() if hasattr(store, "list_player_relations") else []
        arc_snapshot = store.get_story_arc("main") if hasattr(store, "get_story_arc") else ""

        nrem_res = self._run_nrem_pass(now=now, dry_run=dry_run)
        active_scopes = sorted({normalize_scope(f.scope) for f in self.facts.all()}) or [GLOBAL_SCOPE]

        rem_eligible, skip_reason = self._has_frontier_rem_route() if use_llm else (False, "llm_disabled")
        t2_clusters_by_scope: list[tuple[str, list[dict[str, Any]]]] = []
        if rem_eligible:
            for sc in active_scopes:
                cl_list = self._consolidate_t2_llm(scope=sc)
                if cl_list:
                    t2_clusters_by_scope.append((sc, cl_list))

        promoted: list[str] = []
        merged: list[dict[str, Any]] = []
        invalidated: list[dict[str, str]] = []
        labels_updated: dict[str, list[str]] = {}
        arc_updated = False
        rem_ran = False

        if dry_run:
            candidates = [
                f.text
                for f in self.facts.by_tier("T2")
                if f.confirmations >= max(1, min_confirmations)
            ]
            contradictions: list[dict[str, str]] = []
            if rem_eligible:
                for sc in active_scopes:
                    contradictions.extend(self._find_contradictions_llm(scope=sc))
                rem_ran = True
            return DreamReport(
                dream_id=dream_id,
                dry_run=True,
                promoted=candidates,
                merged=[cl for _, cl_list in t2_clusters_by_scope for cl in cl_list],
                invalidated=contradictions,
                t1_after=self.facts.count(tier="T1"),
                t2_after=self.facts.count(tier="T2"),
                used_llm=rem_ran,
                ts=now,
                fademem_decayed=nrem_res["fademem_decayed"],
                provenance_flagged=nrem_res["provenance_flagged"],
                stale_plans_roasted=nrem_res["stale_plans_roasted"],
                rem_ran=rem_ran,
                rem_skipped_reason=None if rem_eligible else skip_reason,
            )

        for sc, cl_list in t2_clusters_by_scope:
            for cl in cl_list:
                merged_ok, promoted_ok = self.facts.merge_t2_cluster(
                    cl["source_texts"],
                    cl["canonical"],
                    tag=cl["tag"],
                    subject=cl["subject"],
                    promote_if_at_least=min_confirmations,
                    scope=sc,
                )
                if merged_ok:
                    merged.append({**cl, "scope": sc})
                    if promoted_ok:
                        promoted.append(cl["canonical"])

        for f in self.facts.by_tier("T2"):
            if f.confirmations >= max(1, min_confirmations):
                sc = normalize_scope(f.scope)
                if self.facts.promote(f.text, scope=sc):
                    promoted.append(f.text)

        if rem_eligible:
            for sc in active_scopes:
                for item in self._find_contradictions_llm(scope=sc):
                    if self.facts.invalidate(item["text"], reason=item["reason"], scope=sc):
                        invalidated.append({**item, "scope": sc})
            lbls, new_arc = self._reflect_relations_and_arc_llm()
            if lbls and hasattr(store, "set_player_labels"):
                for pk, player_labels in lbls.items():
                    labels_updated[pk] = store.set_player_labels(pk, player_labels)
            if new_arc and hasattr(store, "set_story_arc"):
                store.set_story_arc(new_arc, arc_key="main", ts=now)
                arc_updated = True
            rem_ran = True

        report = DreamReport(
            dream_id=dream_id,
            dry_run=False,
            promoted=promoted,
            merged=merged,
            invalidated=invalidated,
            t1_after=self.facts.count(tier="T1"),
            t2_after=self.facts.count(tier="T2"),
            used_llm=rem_ran,
            ts=now,
            fademem_decayed=nrem_res["fademem_decayed"],
            provenance_flagged=nrem_res["provenance_flagged"],
            stale_plans_roasted=nrem_res["stale_plans_roasted"],
            rem_ran=rem_ran,
            rem_skipped_reason=None if rem_eligible else skip_reason,
            relation_labels_updated=labels_updated,
            story_arc_updated=arc_updated,
        )

        changed = bool(
            promoted
            or invalidated
            or merged
            or nrem_res["provenance_flagged"]
            or nrem_res["stale_plans_roasted"]
            or labels_updated
            or arc_updated
        )
        if changed:
            self.history_dir.mkdir(parents=True, exist_ok=True)
            diff_file = self.history_dir / f"{dream_id}.json"
            diff_file.write_text(
                json.dumps(
                    {
                        "report": asdict(report),
                        "pre_snapshot": pre_snapshot,
                        "relations_snapshot": rel_snapshot,
                        "story_arc_snapshot": arc_snapshot,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            logger.info(
                "Dream %s completed: promoted=%s invalidated=%s stale=%s rem=%s",
                dream_id,
                len(promoted),
                len(invalidated),
                len(nrem_res["stale_plans_roasted"]),
                rem_ran,
            )
        return report

    def rollback(self, dream_id: str) -> dict[str, Any]:
        """Restore FactStore, player_relations, and StoryArc to the pre-dream snapshot."""
        clean_id = re.sub(r"[^a-zA-Z0-9_-]", "", (dream_id or "").strip())
        if not clean_id:
            raise ValueError("Invalid dream_id")
        diff_file = self.history_dir / f"{clean_id}.json"
        if not diff_file.exists():
            raise FileNotFoundError(f"Dream snapshot not found: {clean_id}")
        data = json.loads(diff_file.read_text(encoding="utf-8"))
        snap = data.get("pre_snapshot")
        if not isinstance(snap, list):
            raise ValueError(f"Corrupted dream snapshot: {clean_id}")
        self.facts.restore_snapshot(snap)

        store = self.facts.store
        if isinstance(data.get("relations_snapshot"), list) and hasattr(store, "upsert_player_relation"):
            with store._lock, store._conn:
                store._conn.execute("DELETE FROM player_relations")
            for rel in data["relations_snapshot"]:
                if isinstance(rel, dict) and rel.get("player_key"):
                    store.upsert_player_relation(
                        player_key=str(rel["player_key"]),
                        display_name=str(rel.get("display_name") or rel["player_key"]),
                        respect=float(rel.get("respect", 0.5)),
                        annoyance=float(rel.get("annoyance", 0.2)),
                        trust=float(rel.get("trust", 0.5)),
                        labels=list(rel.get("labels") or []),
                        updated_at=float(rel.get("updated_at") or time.time()),
                    )
        if "story_arc_snapshot" in data and hasattr(store, "set_story_arc"):
            store.set_story_arc(str(data.get("story_arc_snapshot") or ""), arc_key="main")

        logger.info("Rolled back dream %s -> restored %s facts", clean_id, len(snap))
        return {
            "ok": True,
            "rolled_back": clean_id,
            "restored_total": len(snap),
            "t1_count": self.facts.count(tier="T1"),
            "t2_count": self.facts.count(tier="T2"),
        }

    def list_history(self, limit: int = 10) -> list[str]:
        if not self.history_dir.exists():
            return []
        files = sorted(self.history_dir.glob("dream_*.json"), reverse=True)
        return [f.stem for f in files[:limit]]


class IdleDreamDaemon:
    """Async background daemon triggering DreamEngine only during server idle windows."""

    def __init__(
        self,
        engine_fn: Callable[[], DreamEngine | None],
        last_activity_fn: Callable[[], float],
        *,
        idle_minutes: float = 60.0,
        min_interval_hours: float = 6.0,
        poll_seconds: float = 120.0,
    ) -> None:
        self._engine_fn = engine_fn
        self._last_activity_fn = last_activity_fn
        self.idle_sec = max(60.0, idle_minutes * 60.0)
        self.min_interval_sec = max(300.0, min_interval_hours * 3600.0)
        self.poll_sec = max(10.0, poll_seconds)
        self._last_dream_ts: float = 0.0
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop.clear()
            self._task = asyncio.create_task(self._loop(), name="skuf-idle-dream-daemon")
            logger.info(
                "IdleDreamDaemon started (idle=%sm, min_interval=%sh)",
                round(self.idle_sec / 60.0, 1),
                round(self.min_interval_sec / 3600.0, 1),
            )

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.poll_sec)
                break
            except asyncio.TimeoutError:
                pass
            now = time.time()
            last_act = self._last_activity_fn()
            if last_act <= 0 or (now - last_act) < self.idle_sec:
                continue
            if self._last_dream_ts > 0 and (now - self._last_dream_ts) < self.min_interval_sec:
                continue
            engine = self._engine_fn()
            if engine is None:
                continue
            try:
                report = await asyncio.to_thread(engine.run, dry_run=False)
                self._last_dream_ts = now
                logger.info(
                    "IdleDreamDaemon tick: id=%s promoted=%s invalidated=%s rem=%s",
                    report.dream_id,
                    len(report.promoted),
                    len(report.invalidated),
                    report.rem_ran,
                )
            except Exception:
                logger.exception("IdleDreamDaemon failed")
