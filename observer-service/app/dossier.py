"""Persistent deterministic per-player dossier (0 LLM tokens on write).

Tracks real in-game history per player across sessions (deaths, F8 reports sent/received,
hidden-tilt cable burns / gear explosions, quest milestones, and last mishap) so Bog A
naturally remembers each friend's reputation without bloating the prompt.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from collections import Counter, deque
from pathlib import Path
from typing import Any, Callable

from app.security import is_boga_directed_turn, is_interrogative_utterance, strip_boga_vocatives

logger = logging.getLogger("observer.dossier")

_CABLE_CLAIM_RE = re.compile(
    r"(?:(?:кабел\w*|провод\w*|станок|станк\w*|машин\w*|энергоблок\w*)\S*\s+(?:\S+\s+){0,3}"
    r"(?:спал\w*|сгор\w*|поплав\w*|расплав\w*|взорв\w*|рван\w*|бабах\w*)"
    r"|(?:спал\w*|сгор\w*|поплав\w*|расплав\w*|взорв\w*|рван\w*|бабах\w*)\s+(?:\S+\s+){0,3}"
    r"(?:кабел\w*|провод\w*|станок|станк\w*|машин\w*|энергоблок\w*))",
    re.IGNORECASE | re.UNICODE,
)
_DEATH_CLAIM_RE = re.compile(
    r"\b(?:сдох\w*|умер\w*|помер\w*|погиб\w*|упал\w*\s+в\s+лав\w*|сгорел\w*\s+в\s+лав\w*)\b",
    re.IGNORECASE | re.UNICODE,
)
_F8_CLAIM_RE = re.compile(
    r"(?:(?:кинул\w*|подал\w*|вкатил\w*|накатал\w*|настучал\w*)\s+(?:\S+\s+){0,4}(?:рапорт\w*|f8|ф8)"
    r"|(?:рапорт\w*|f8|ф8)\s+(?:\S+\s+){0,3}(?:кинул\w*|подал\w*|вкатил\w*|накатал\w*|настучал\w*))",
    re.IGNORECASE | re.UNICODE,
)
_OUT_OF_WORLD_RE = re.compile(
    r"\b(?:в\s+реал\w*|в\s+жизн\w*|ирл|irl|вчера\w*|позавчера|на\s+прошлой\s+недел\w*"
    r"|в\s+дот\w*|в\s+валорант\w*|в\s+кс|в\s+cs|в\s+танк\w*|в\s+пабг\w*"
    r"|на\s+работ\w*|в\s+универ\w*|в\s+школ\w*|на\s+пар\w*|на\s+дач\w*|дома"
    r"|в\s+дискорд\w*|в\s+тг|в\s+телеге)\b",
    re.IGNORECASE | re.UNICODE,
)
_IN_GAME_ANCHOR_RE = re.compile(
    r"\b(?:тут|здесь|рядом|в\s+игре|на\s+сервер\w*|на\s+базе|в\s+шахт\w*"
    r"|в\s+незер\w*|в\s+аду|в\s+энде|в\s+майн\w*|в\s+чанке|в\s+пещер\w*"
    r"|блок\w*|сундук\w*|печк\w*|верстак\w*|руд\w*|кирк\w*"
    r"|крипер\w*|зомб\w*|скелет\w*|эндерм\w*|жител\w*|пиглин\w*|гаст\w*|визер\w*"
    r"|скуфит\w*|тильт\w*|реактор\w*|турбин\w*|генератор\w*|бойлер\w*|дробилк\w*|грег\w*|квест\w*)\b",
    re.IGNORECASE | re.UNICODE,
)
_ABSENCE_OR_HYPOTHETICAL_RE = re.compile(
    r"\b(?:нет|нету|не\s+в\s+игре|не\s+на\s+сервер\w*|не\s+онлайн|оффлайн|офлайн"
    r"|вышел|ушел|ушёл|ливнул\w*|кикнул\w*|не\s+заш[её]л\w*|не\s+заход\w*"
    r"|где|когда|если|бы|позови\w*|прид[её]т|зайд[её]т)\b",
    re.IGNORECASE | re.UNICODE,
)
_SELF_OBSERVER_NAMES = frozenset({"артур", "артурчик", "arthur", "artur", "бог а", "bog a", "boga"})
_SELF_SECOND_PERSON_RE = re.compile(
    r"\b(?:ты|тебя|тебе|тобой|твой|твоя|твоё|твои|вы|вас|вам|вами)\b",
    re.IGNORECASE | re.UNICODE,
)
_ARTHUR_3P_ACTION_RE = re.compile(
    r"\bартур\w*\s+(?:убил\w*|копа\w*|сж[её]г\w*|спалил\w*|взорвал\w*|сдох\w*|умер\w*|погиб\w*"
    r"|заш[её]л|вышел|ливнул\w*|кикнул\w*|строит\w*|построил\w*|сломал\w*|крафтит\w*|скрафтил\w*"
    r"|сидит|бегает|прячет\w*|лутает\w*|на\s+базе|в\s+пещер\w*|в\s+шахт\w*)\b",
    re.IGNORECASE | re.UNICODE,
)


def _empty_entry(name: str) -> dict[str, Any]:
    return {
        "name": name,
        "deaths": 0,
        "last_death_cause": "",
        "reports_sent": 0,
        "reports_received": 0,
        "report_reasons": {},
        "cables_melted": 0,
        "gear_exploded": 0,
        "quest_milestones": 0,
        "last_milestone": "",
        "last_mishap": "",
        "last_seen_ts": 0.0,
    }


class PlayerDossierStore:
    """Thread-safe atomic JSON store for per-player server reputation."""

    def __init__(self, persist_path: Path | None = None) -> None:
        self.persist_path = Path(persist_path) if persist_path else None
        self._lock = threading.Lock()
        self._players: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if not self.persist_path or not self.persist_path.exists():
            return
        try:
            raw = json.loads(self.persist_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key, val in raw.items():
                    if isinstance(val, dict):
                        entry = _empty_entry(str(val.get("name") or key))
                        entry.update(val)
                        self._players[key] = entry
        except Exception:
            logger.exception("Failed to load player dossiers from %s", self.persist_path)

    def _save(self) -> None:
        if not self.persist_path:
            return
        try:
            self.persist_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.persist_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._players, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.persist_path)
        except Exception:
            logger.exception("Failed to save player dossiers to %s", self.persist_path)

    def _get_or_create(self, raw_name: str, resolve: Callable[[str], str]) -> dict[str, Any] | None:
        cleaned = (raw_name or "").strip()
        if not cleaned or cleaned.lower() in {"кто-то", "кого-то", "server", "claude", "none"}:
            return None
        canon = resolve(cleaned).strip() or cleaned
        key = canon.lower()
        entry = self._players.get(key)
        if entry is None:
            entry = _empty_entry(canon)
            self._players[key] = entry
        return entry

    def record_events(
        self,
        events: list[dict[str, Any]],
        *,
        resolve_name: Callable[[str], str] | None = None,
    ) -> None:
        resolve = resolve_name or (lambda s: s)
        now = time.time()
        changed = False

        with self._lock:
            for ev in events:
                etype = str(ev.get("type") or "")
                player_raw = str(ev.get("player") or "")
                payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}

                actor = self._get_or_create(player_raw, resolve)
                if actor is not None:
                    actor["last_seen_ts"] = now
                    changed = True

                if etype == "death" and actor is not None:
                    cause = str(payload.get("cause") or "unknown")
                    actor["deaths"] = int(actor.get("deaths", 0)) + 1
                    actor["last_death_cause"] = cause
                    actor["last_mishap"] = f"сдох ({cause})"
                    changed = True

                elif etype == "player_report":
                    rep = self._get_or_create(str(payload.get("reporter") or player_raw), resolve)
                    raw_target = str(payload.get("target") or "")
                    self_report = bool(payload.get("self_report")) or raw_target.strip().lower() in {
                        "бог а",
                        "bog a",
                        "boga",
                        "артур",
                    }
                    tgt = None if self_report else self._get_or_create(raw_target, resolve)
                    if rep is not None:
                        rep["reports_sent"] = int(rep.get("reports_sent", 0)) + 1
                        rep["last_seen_ts"] = now
                        if self_report:
                            rep["last_mishap"] = "доносил на Бога А"
                        changed = True
                    if tgt is not None:
                        tgt["reports_received"] = int(tgt.get("reports_received", 0)) + 1
                        reasons = list(payload.get("reasons") or []) if isinstance(payload.get("reasons"), list) else (
                            [str(payload["reasons"])] if payload.get("reasons") else []
                        )
                        custom_reason = str(payload.get("custom_reason") or "").strip()
                        if custom_reason:
                            reasons.append(custom_reason)
                        rmap = dict(tgt.get("report_reasons") or {})
                        for r in reasons:
                            rs = str(r).strip()
                            if rs:
                                rmap[rs] = int(rmap.get(rs, 0)) + 1
                        tgt["report_reasons"] = rmap
                        if reasons:
                            tgt["last_mishap"] = f"рапорт F8 ({reasons[0]})"
                        changed = True

                elif etype == "tilt_discharge":
                    near = self._get_or_create(str(payload.get("nearest_player") or player_raw), resolve)
                    cables = int(payload.get("cables_melted") or 0)
                    gear = int(payload.get("gear_exploded") or 0)
                    machine = str(payload.get("machine") or "машина")
                    if near is not None and (cables > 0 or gear > 0):
                        near["cables_melted"] = int(near.get("cables_melted", 0)) + cables
                        near["gear_exploded"] = int(near.get("gear_exploded", 0)) + gear
                        near["last_mishap"] = f"тильт на {machine} (каб.{cables}/блок.{gear})"
                        changed = True

                elif etype == "quest_milestone" and actor is not None:
                    actor["quest_milestones"] = int(actor.get("quest_milestones", 0)) + 1
                    title = str(payload.get("quest_title") or payload.get("chapter_title") or "")
                    if title:
                        actor["last_milestone"] = title
                    changed = True

            if changed:
                self._save()

    def _format_entry(self, entry: dict[str, Any]) -> str | None:
        bits: list[str] = []
        deaths = int(entry.get("deaths", 0))
        if deaths > 0:
            cause = entry.get("last_death_cause") or ""
            bits.append(f"смертей {deaths}" + (f" (посл.: {cause})" if cause else ""))
        rec = int(entry.get("reports_received", 0))
        if rec > 0:
            rmap = entry.get("report_reasons") or {}
            top_reason = Counter(rmap).most_common(1)[0][0] if rmap else ""
            bits.append(f"рапортов на него {rec}" + (f" (чаще: {top_reason})" if top_reason else ""))
        sent = int(entry.get("reports_sent", 0))
        if sent >= 2:
            bits.append(f"сам накатал рапортов {sent}")
        cables = int(entry.get("cables_melted", 0))
        gear = int(entry.get("gear_exploded", 0))
        if cables > 0 or gear > 0:
            bits.append(f"спалил кабелей {cables}" + (f" и энергоблоков {gear}" if gear > 0 else ""))
        ms = int(entry.get("quest_milestones", 0))
        if ms > 0 and entry.get("last_milestone"):
            bits.append(f"вех квестов {ms} (посл.: {entry['last_milestone']})")
        if not bits:
            return None
        return f"- {entry['name']}: " + ", ".join(bits)

    def format_for_players(
        self,
        players: list[str],
        *,
        resolve_name: Callable[[str], str] | None = None,
        max_players: int = 2,
    ) -> str:
        resolve = resolve_name or (lambda s: s)
        lines: list[str] = []
        seen: set[str] = set()
        with self._lock:
            for raw in players:
                canon = resolve(raw or "").strip() or (raw or "").strip()
                key = canon.lower()
                if not key or key in seen:
                    continue
                seen.add(key)
                entry = self._players.get(key)
                if entry is None:
                    continue
                line = self._format_entry(entry)
                if line:
                    lines.append(line)
                    if len(lines) >= max_players:
                        break
        if not lines:
            return ""
        return "[ДОСЬЕ ИГРОКОВ НА СЕРВЕРЕ]\n" + "\n".join(lines)

    def summary(self, limit: int = 6) -> list[dict[str, Any]]:
        with self._lock:
            ordered = sorted(
                self._players.values(),
                key=lambda e: (
                    int(e.get("deaths", 0)) + int(e.get("reports_received", 0)) + int(e.get("cables_melted", 0)),
                    float(e.get("last_seen_ts", 0.0)),
                ),
                reverse=True,
            )
            return [
                {
                    "name": e["name"],
                    "deaths": e["deaths"],
                    "reports_received": e["reports_received"],
                    "reports_sent": e["reports_sent"],
                    "cables_melted": e["cables_melted"],
                    "gear_exploded": e["gear_exploded"],
                    "quest_milestones": e["quest_milestones"],
                    "last_mishap": e["last_mishap"],
                }
                for e in ordered[:limit]
            ]


def _short_dim(raw: str | None) -> str:
    d = (raw or "").strip()
    if ":" in d:
        d = d.split(":", 1)[1]
    return d


class RecentEventLedger:
    """Authoritative 15-min sliding-window log of real server events (0 extra LLM tokens).

    Injected into the dynamic user tail so Bog A immediately catches players lying in chat
    (e.g. claiming cables melted or someone died when server telemetry shows 0).
    """

    def __init__(self, window_sec: float = 900.0, max_items: int = 120) -> None:
        self.window_sec = max(60.0, float(window_sec))
        self.max_items = max(10, int(max_items))
        self._lock = threading.Lock()
        self._entries: deque[dict[str, Any]] = deque()
        self._locations: dict[str, tuple[str, int | None, float]] = {}

    def _prune_locked(self, now: float) -> None:
        cutoff = now - self.window_sec
        while self._entries and float(self._entries[0].get("ts", 0.0)) < cutoff:
            self._entries.popleft()
        stale = [k for k, v in self._locations.items() if v[2] < cutoff]
        for k in stale:
            self._locations.pop(k, None)

    def record_events(
        self,
        events: list[dict[str, Any]],
        *,
        resolve_name: Callable[[str], str] | None = None,
        now: float | None = None,
    ) -> None:
        resolve = resolve_name or (lambda s: s)
        ts = now if now is not None else time.time()

        with self._lock:
            self._prune_locked(ts)
            for ev in events:
                etype = str(ev.get("type") or "")
                raw_player = str(ev.get("player") or "").strip()
                payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
                actor = resolve(raw_player).strip() or raw_player
                if actor and actor.lower() not in {"кто-то", "кого-то", "server", "claude", "none"}:
                    dim = _short_dim(ev.get("dimension"))
                    pos = ev.get("pos")
                    y_val: int | None = None
                    if isinstance(pos, list) and len(pos) >= 2:
                        try:
                            y_val = int(pos[1])
                        except (TypeError, ValueError):
                            y_val = None
                    if dim or y_val is not None:
                        prev_dim, prev_y, _ = self._locations.get(actor.lower(), ("", None, 0.0))
                        self._locations[actor.lower()] = (dim or prev_dim, y_val if y_val is not None else prev_y, ts)

                if etype == "death":
                    self._entries.append(
                        {
                            "ts": ts,
                            "type": "death",
                            "player": actor,
                            "cause": str(payload.get("cause") or "?"),
                        }
                    )
                elif etype == "tilt_discharge":
                    near_raw = str(payload.get("nearest_player") or "").strip()
                    near = (resolve(near_raw).strip() or near_raw) if near_raw else ""
                    self._entries.append(
                        {
                            "ts": ts,
                            "type": "tilt_discharge",
                            "cables": int(payload.get("cables_melted") or 0),
                            "gear": int(payload.get("gear_exploded") or 0),
                            "machine": str(payload.get("machine") or "машина"),
                            "player": near,
                        }
                    )
                elif etype == "player_report":
                    rep = resolve(str(payload.get("reporter") or raw_player)).strip() or raw_player
                    tgt = resolve(str(payload.get("target") or "кого-то")).strip()
                    self._entries.append(
                        {
                            "ts": ts,
                            "type": "player_report",
                            "reporter": rep,
                            "target": tgt,
                        }
                    )
                elif etype == "quest_milestone":
                    title = str(payload.get("quest_title") or payload.get("chapter_title") or "квест").strip()
                    self._entries.append({"ts": ts, "type": "quest_milestone", "player": actor, "title": title})
                elif etype in {"advancement", "dimension", "join", "leave"}:
                    self._entries.append({"ts": ts, "type": etype, "player": actor})

            while len(self._entries) > self.max_items:
                self._entries.popleft()

    def record_note(self, kind: str, text: str, *, player: str = "", now: float | None = None) -> None:
        """Record a neutral lifecycle or vision summary note into the sliding 15-min window."""
        cleaned = " ".join((text or "").split()).strip()
        if not cleaned:
            return
        ts = now if now is not None else time.time()
        with self._lock:
            self._prune_locked(ts)
            self._entries.append(
                {
                    "ts": ts,
                    "type": "note",
                    "kind": (kind or "note").strip(),
                    "player": (player or "").strip(),
                    "text": cleaned[:160],
                }
            )
            while len(self._entries) > self.max_items:
                self._entries.popleft()

    def _stats_locked(self, now: float) -> dict[str, Any]:
        self._prune_locked(now)
        cables = 0
        gear = 0
        deaths = 0
        reports = 0
        quests = 0
        notes: list[str] = []
        for e in self._entries:
            t = e.get("type")
            if t == "tilt_discharge":
                c = int(e.get("cables") or 0)
                g = int(e.get("gear") or 0)
                cables += c
                gear += g
                who = e.get("player") or "?"
                notes.append(f"УТ({who}: к={c},б={g})")
            elif t == "death":
                deaths += 1
                notes.append(f"смерть({e.get('player', '?')}:{e.get('cause', '?')})")
            elif t == "player_report":
                reports += 1
                notes.append(f"F8({e.get('reporter', '?')}->{e.get('target', '?')})")
            elif t == "quest_milestone":
                quests += 1
            elif t == "note":
                txt = str(e.get("text") or "").strip()
                if txt:
                    notes.append(txt)
        return {
            "window_min": int(self.window_sec // 60),
            "cables": cables,
            "gear": gear,
            "deaths": deaths,
            "reports": reports,
            "quests": quests,
            "notes": notes[-5:],
        }

    def format_factcheck_hint(
        self,
        online_players: list[str],
        *,
        resolve_name: Callable[[str], str] | None = None,
        now: float | None = None,
    ) -> str:
        resolve = resolve_name or (lambda s: s)
        ts = now if now is not None else time.time()
        with self._lock:
            st = self._stats_locked(ts)
            online_bits: list[str] = []
            seen: set[str] = set()
            for raw in online_players:
                canon = resolve(raw or "").strip() or (raw or "").strip()
                key = canon.lower()
                if not key or key in seen:
                    continue
                seen.add(key)
                loc = self._locations.get(key)
                if loc and (loc[0] or loc[1] is not None):
                    loc_parts = []
                    if loc[0]:
                        loc_parts.append(loc[0])
                    if loc[1] is not None:
                        loc_parts.append(f"y={loc[1]}")
                    online_bits.append(f"{canon}({','.join(loc_parts)})")
                else:
                    online_bits.append(canon)

        online_txt = ", ".join(online_bits) if online_bits else "никого"
        tail = f"; инциденты: {'; '.join(st['notes'])}" if st["notes"] else ""
        hint = (
            f"[ФАКТЧЕК {st['window_min']}мин: игроки_онлайн={online_txt} "
            "(плюс ты, Бог А/Артур — наблюдатель на сервере); "
            f"кабели={st['cables']}, блоки={st['gear']}, смерти={st['deaths']}, "
            f"F8={st['reports']}, квесты={st['quests']}{tail}. "
            "Если в чате врут про аварию/смерть/F8/онлайн других игроков — пали пиздёж.]"
        )
        return hint[:480]

    def snapshot(self, now: float | None = None) -> dict[str, Any]:
        ts = now if now is not None else time.time()
        with self._lock:
            return self._stats_locked(ts)

    def detect_contradictions(
        self,
        events: list[dict[str, Any]],
        online_players: list[str],
        *,
        known_players: list[str] | None = None,
        resolve_name: Callable[[str], str] | None = None,
        now: float | None = None,
    ) -> str:
        """Adjudicate concrete factual claims in player chat against the 15-min server ledger."""
        resolve = resolve_name or (lambda s: s)
        ts = now if now is not None else time.time()

        online_canon: list[str] = []
        online_keys: set[str] = set()
        for raw in online_players:
            canon = resolve(raw or "").strip() or (raw or "").strip()
            if canon and canon.lower() not in online_keys:
                online_keys.add(canon.lower())
                online_canon.append(canon)
        online_txt = ", ".join(online_canon) if online_canon else "никого"

        known_clean: list[str] = []
        seen_known: set[str] = set()
        for kp in known_players or []:
            c = resolve(kp or "").strip() or (kp or "").strip()
            if c and len(c) >= 3 and c.lower() not in seen_known:
                seen_known.add(c.lower())
                known_clean.append(c)

        with self._lock:
            st = self._stats_locked(ts)

        alerts: list[str] = []
        for ev in events:
            if str(ev.get("type") or "") != "chat":
                continue
            payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
            msg = str(payload.get("message") or "").strip()
            is_private = bool(payload.get("private"))
            claim_text = strip_boga_vocatives(msg)
            if not claim_text or is_interrogative_utterance(claim_text):
                continue
            if _OUT_OF_WORLD_RE.search(claim_text):
                continue

            sender = resolve(str(ev.get("player") or "")).strip() or str(ev.get("player") or "игрок")
            msg_low = claim_text.lower()
            directed_to_boga = is_private or is_boga_directed_turn(msg)
            has_2p = bool(_SELF_SECOND_PERSON_RE.search(claim_text))
            has_arthur_3p_action = bool(_ARTHUR_3P_ACTION_RE.search(claim_text))
            offline_mentioned: list[str] = []
            for kp in known_clean:
                kl = kp.lower()
                if kl in online_keys:
                    continue
                if kl in _SELF_OBSERVER_NAMES:
                    # Never treat vocative / 2nd-person dialogue with Bog A as claiming offline Arthur is online
                    if is_private or has_2p or not has_arthur_3p_action:
                        continue
                    if directed_to_boga and not has_arthur_3p_action:
                        continue
                stem = kl[:-1] if len(kl) >= 5 else kl
                if re.search(rf"\b{re.escape(stem)}\w*", msg_low, re.UNICODE):
                    offline_mentioned.append(kp)

            reasons: list[str] = []
            if _CABLE_CLAIM_RE.search(claim_text) and st["cables"] == 0 and st["gear"] == 0:
                reasons.append(
                    "по логу сервера за 15 мин ни один кабель не сгорел и ничего не взорвалось (кабели=0, блоки=0)"
                )
            if _DEATH_CLAIM_RE.search(claim_text) and st["deaths"] == 0:
                reasons.append("по логу сервера за 15 мин никто не умирал (смерти=0)")
            if _F8_CLAIM_RE.search(claim_text) and st["reports"] == 0:
                reasons.append("по логу сервера за 15 мин не было ни одного рапорта F8 (F8=0)")

            if reasons:
                for kp in offline_mentioned:
                    reasons.append(f"{kp} вообще сейчас НЕ онлайн (на сервере только: {online_txt})")
            elif offline_mentioned and _IN_GAME_ANCHOR_RE.search(claim_text) and not _ABSENCE_OR_HYPOTHETICAL_RE.search(claim_text):
                for kp in offline_mentioned:
                    reasons.append(
                        f"{kp} вообще сейчас НЕ онлайн (на сервере только: {online_txt}), "
                        "так что он физически не может делать это сейчас в игре"
                    )

            if reasons:
                alerts.append(
                    f"[ПРОТИВОРЕЧИЕ — ПОЙМАН НА ВРАНЬЕ] Игрок {sender} ПИЗДИТ в чате: "
                    f"{'; '.join(reasons)}. ЗАПРЕЩЕНО подыгрывать этой выдумке! "
                    f"Вместо этого прямо спали {sender} на вранье, опираясь строго на факты сервера."
                )

        return "\n".join(alerts[:2])
