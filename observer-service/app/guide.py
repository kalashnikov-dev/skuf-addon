"""In-game guide retriever for Arthur/novice help mode (SKU-108).

Combines:
1. Build-time game_guide.json (FTB Quests DAG + novice Minecraft/GTCEu cheat-sheet).
2. On-demand live guide_snapshot from Java (held_item, looking_at + container, inventory,
   RecipeManager vanilla+GTCEu recipes, soft FTB Quests frontier).
3. Strict anti-hallucination rule: if an exact recipe is absent, direct player to JEI (R/U).
"""

from __future__ import annotations

import json
import logging
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

logger = logging.getLogger("observer.guide")

_DEFAULT_GUIDE_PATH = Path(__file__).resolve().parent.parent / "knowledge" / "game_guide.json"

_GUIDE_QUERY_RE = re.compile(
    r"(?:(?:^|\s)\?(?=\s|$)"
    r"|\b(?:как\s+(?:(?:это|его|е[её]|их|тут|здесь|мне|нам)\s+){0,2}(?:скрафт|крафт|сделат|получ|сварит|варит|выплав|достат|открыт|поставит|добыт|найти|подключ|работает|пользоват|включ|убрат|фарм)"
    r"|куда\s+(?:нажат|идти|тыкат|деват|суват)"
    r"|где\s+(?:копат|найти|взят|искат|квест|рецепт|руда)"
    r"|что\s+(?:это|делат|дальше|нужно|такое|тут)"
    r"|че\s+(?:делат|тут|с\s+этим|с\s+этой|дальше|за\s+блок|за\s+штук)"
    r"|в\s+сундук\w*|зачем\s+нуж|из\s+чего|рецепт|крафт|квест\w*|прогресс\w*|глав[аыеу]?|тир[аы]?"
    r"|скуфит\w*|похуит\w*|жижняк\w*|нормис|честн\w*\s+стал|чпу|jei|emi|грегтех|gtceu|вольтаж|напряжен"
    r"|помоги\b|steam\b|стим\w*|паров\w*|грязн\w*\s+двор\w*|lv\b|mv\b|hv\b|ev\b|iv\b|luv\b|zpm\b|uhv\b))",
    re.IGNORECASE,
)

_QUEST_TOPIC_RE = re.compile(
    r"(?:квест\w*|прогресс\w*|глав[аыеу]?|тир[аы]?|эпох\w*|ветк[аиу]?|\b(?:steam|стим\w*|паров\w*|lv|mv|hv|ev|iv|luv|zpm|uv|uhv)\b)",
    re.IGNORECASE,
)
_PROGRESSION_ASK_RE = re.compile(
    r"(?:прогресс\w*|дальше|после|потом|начин\w*|с\s+чего|следующ\w*|ещ[её]|глав\w*|тир\w*|этап\w*|ветк\w*)",
    re.IGNORECASE,
)
_TIER_CODE_RE = re.compile(r"\b(steam|lv|mv|hv|ev|iv|luv|zpm|uv|uhv)\b", re.IGNORECASE)
_BOOK_OPEN_ASK_RE = re.compile(
    r"(?:откры\w*|книг[аеуи]?|книжк\w*|клавиш\w*|кнопк\w*|интерфейс)",
    re.IGNORECASE,
)

_CHAPTER_ALIAS_RES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("steam", re.compile(r"\b(?:steam|стим\w*|паров\w*|грязн\w*\s+двор\w*)\b", re.IGNORECASE)),
    ("lv", re.compile(r"\b(?:lv|лв|чпу[-\s]?станк\w*)\b", re.IGNORECASE)),
    ("mv", re.compile(r"\b(?:mv|мв|разрабск\w*\s+неоднознач\w*)\b", re.IGNORECASE)),
    ("hv", re.compile(r"\b(?:hv|хв|челябинск\w*\s+провал\w*)\b", re.IGNORECASE)),
    ("ev", re.compile(r"\b(?:ev|ев|саун\w*\s+егора)\b", re.IGNORECASE)),
    ("iv", re.compile(r"\b(?:iv|ив|абсолютн\w*\s+похуизм\w*)\b", re.IGNORECASE)),
    ("luv", re.compile(r"\b(?:luv|лув|распаден\w*\s+смысла)\b", re.IGNORECASE)),
    ("zpm", re.compile(r"\b(?:zpm|зпм|сингулярн\w*\s+поряд\w*)\b", re.IGNORECASE)),
    ("uv", re.compile(r"\b(?:uv|ув|обращен\w*\s+энтроп\w*)\b", re.IGNORECASE)),
    ("uhv", re.compile(r"\b(?:uhv|ухв|деревенск\w*\s+поко\w*)\b", re.IGNORECASE)),
)


def _detect_tier_hits(text: str) -> set[str]:
    norm_text = _norm(text)
    if not norm_text:
        return set()
    hits = {m.group(1).lower() for m in _TIER_CODE_RE.finditer(norm_text)}
    for code, pat in _CHAPTER_ALIAS_RES:
        if pat.search(norm_text):
            hits.add(code)
    return hits

_STOP_WORDS = {
    "как", "что", "где", "куда", "кто", "или", "это", "этим", "этой", "про", "для",
    "мне", "надо", "можно", "тут", "там", "вообще", "ваще", "просто", "бог", "ска", "бля",
    "артур", "артура", "артуру", "артуром", "привет", "дарова", "здарова",
    "квест", "квеста", "квесты", "квестов", "квестам", "глава", "главы", "главе", "главу",
    "тир", "тира", "тире", "эпоха", "эпохе", "назови", "какие", "список", "подскажи",
}
_FLAVOR_QUOTE_RE = re.compile(r"«[^»]*»")


def _norm(text: str) -> str:
    return (text or "").strip().lower().replace("ё", "е")


def _stem_tokens(text: str) -> set[str]:
    raw = re.findall(r"[A-Za-zА-ЯЁа-яё0-9_]{3,}", _norm(text))
    out: set[str] = set()
    for w in raw:
        if w in _STOP_WORDS:
            continue
        out.add(w)
        if len(w) >= 5:
            out.add(w[:4])
        if len(w) >= 7:
            out.add(w[:5])
    return out


def is_guide_query(text: str) -> bool:
    """Return True if chat message asks for gameplay/craft/quest help (or starts with '?')."""
    s = (text or "").strip()
    if not s:
        return False
    return bool(_GUIDE_QUERY_RE.search(s))



_CAMERA_LABELS = {
    "first_person": "вид от первого лица",
    "third_person_back": "вид от третьего лица (со спины)",
    "third_person_front": "вид от третьего лица (спереди)",
}


def _num(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, float):
        return f"{value:.1f}"
    return str(value)


def _format_vitals(vitals: Any) -> str:
    if not isinstance(vitals, dict) or not vitals:
        return ""
    parts: list[str] = []
    if vitals.get("hp") is not None:
        parts.append(f"HP {_num(vitals['hp'])}/{_num(vitals.get('max_hp', 20))}")
    if vitals.get("food") is not None:
        parts.append(f"еда {_num(vitals['food'])}/20")
    if vitals.get("armor"):
        parts.append(f"броня {_num(vitals['armor'])}")
    for key, label in (
        ("on_fire", "горит"),
        ("in_lava", "в лаве"),
        ("underwater", "под водой"),
        ("riding", "верхом"),
        ("crouching", "крадётся"),
    ):
        if vitals.get(key):
            parts.append(label)
    effects = vitals.get("effects")
    if isinstance(effects, list) and effects:
        eff_txt = ", ".join(
            f"{e.get('name', '?')} ({e.get('sec', 0)}с)" for e in effects[:6] if isinstance(e, dict)
        )
        if eff_txt:
            parts.append("эффекты: " + eff_txt)
    return ", ".join(parts)


def _format_gt_machine(machine: Any) -> str:
    if not isinstance(machine, dict) or not machine:
        return ""
    parts: list[str] = []
    name = str(machine.get("name") or "").strip()
    tier = str(machine.get("tier") or "").strip()
    if name or tier:
        parts.append((name + (f" [{tier}]" if tier else "")).strip())
    if machine.get("is_formed") is False:
        parts.append("мультиблок не собран")
    status = str(machine.get("status") or "").strip()
    if status:
        if status == "WAITING" and machine.get("waiting_reason"):
            parts.append(f"статус WAITING: {machine['waiting_reason']}")
        elif status == "WORKING" and machine.get("progress_pct") is not None:
            parts.append(f"статус WORKING {machine['progress_pct']}%")
        else:
            parts.append(f"статус {status}")
    if machine.get("recipe"):
        parts.append(f"рецепт: {machine['recipe']}")
    if machine.get("energy_capacity"):
        parts.append(f"энергия {machine.get('energy_stored', 0)}/{machine['energy_capacity']} EU")
    fluids = machine.get("fluids")
    if isinstance(fluids, list) and fluids:
        fl_txt = ", ".join(
            f"{f.get('name', '?')} {f.get('amount_mb', 0)}мБ" for f in fluids[:6] if isinstance(f, dict)
        )
        if fl_txt:
            parts.append("жидкости: " + fl_txt)
    if machine.get("facade_tilt"):
        parts.append(f"тильт {machine['facade_tilt']}")
    return "; ".join(parts)


def _format_open_container(cont: Any) -> str:
    if not isinstance(cont, dict) or not cont:
        return ""
    parts: list[str] = []
    mt = str(cont.get("menu_type") or "").strip()
    parts.append(f"Открыт контейнер/GUI ({mt})" if mt else "Открыт контейнер/GUI")
    slots = cont.get("slots")
    if isinstance(slots, list) and slots:
        sl_txt = ", ".join(
            f"{s.get('name', '?')} x{s.get('count', 1)}" for s in slots[:18] if isinstance(s, dict)
        )
        if sl_txt:
            parts.append("слоты: " + sl_txt)
    carried = cont.get("carried")
    if isinstance(carried, dict) and carried.get("name"):
        parts.append(f"на курсоре: {carried['name']} x{carried.get('count', 1)}")
    gt = _format_gt_machine(cont.get("gt_machine"))
    if gt:
        parts.append("машина: " + gt)
    return "; ".join(parts)


def _format_client_gui(gui: Any) -> str:
    if not isinstance(gui, dict) or not gui:
        return ""
    parts: list[str] = []
    cam = _CAMERA_LABELS.get(str(gui.get("camera") or ""))
    if cam:
        parts.append(cam)
    if gui.get("screen_open"):
        title = str(gui.get("screen_title") or gui.get("screen_class") or "").strip()
        parts.append(f"открыт экран «{title}»" if title else "открыт экран")
    hov = gui.get("hovered_slot")
    if isinstance(hov, dict) and hov.get("name"):
        tips = hov.get("tooltip")
        tip_txt = f" ({'; '.join(str(t) for t in tips[:2])})" if isinstance(tips, list) and tips else ""
        parts.append(f"под курсором слот: {hov['name']} x{hov.get('count', 1)}{tip_txt}")
    for viewer_key, viewer_label in (("jei", "JEI"), ("emi", "EMI")):
        viewer = gui.get(viewer_key)
        if isinstance(viewer, dict) and viewer:
            v_parts: list[str] = []
            hi = viewer.get("hovered_ingredient")
            if isinstance(hi, dict) and hi.get("name"):
                label = (
                    f"под курсором жидкость {hi['name']}"
                    if hi.get("kind") == "fluid"
                    else f"под курсором {hi['name']}"
                )
                v_parts.append(label)
            if viewer.get("recipe_screen_open"):
                v_parts.append("открыт экран рецепта")
            if viewer.get("search_text"):
                v_parts.append(f"поиск «{viewer['search_text']}»")
            if v_parts:
                parts.append(f"{viewer_label}: " + ", ".join(v_parts))
    return "; ".join(parts)


class GameGuide:
    """Searchable static quest/basics guide + live Java snapshot formatter."""

    def __init__(self, guide_path: Path | None = None) -> None:
        self.path = guide_path or _DEFAULT_GUIDE_PATH
        self.chapters: list[dict[str, Any]] = []
        self.quests: list[dict[str, Any]] = []
        self.quests_by_id: dict[str, dict[str, Any]] = {}
        self.quests_by_chapter: dict[int, list[dict[str, Any]]] = {}
        self.basics: list[dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            logger.warning("game_guide.json not found at %s", self.path)
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.chapters = sorted(
                list(data.get("chapters") or []),
                key=lambda ch: int(ch.get("order_index", 0) or 0),
            )
            self.quests = list(data.get("quests") or [])
            self.quests_by_id = {str(q.get("id") or ""): q for q in self.quests if q.get("id")}
            grouped: dict[int, list[dict[str, Any]]] = {}
            for q in self.quests:
                ord_key = int(q.get("chapter_order", 0) or 0)
                grouped.setdefault(ord_key, []).append(q)
            self.quests_by_chapter = grouped
            self.basics = list(data.get("basics") or [])
        except Exception:
            logger.exception("Failed to load game_guide.json from %s", self.path)

    @property
    def ready(self) -> bool:
        return bool(self.quests or self.basics)

    def _search_basics(self, tokens: set[str], limit: int = 2) -> list[dict[str, Any]]:
        scored: list[tuple[int, dict[str, Any]]] = []
        for item in self.basics:
            hay = _norm(item.get("title", "") + " " + " ".join(item.get("keywords") or []) + " " + item.get("body", ""))
            score = sum(2 if kw in hay else 0 for kw in tokens if len(kw) >= 4)
            score += sum(3 for kw in (item.get("keywords") or []) if _norm(kw) in tokens or any(_norm(kw) in t for t in tokens))
            if score > 0:
                scored.append((score, item))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [it for _, it in scored[:limit]]

    def _search_quests(
        self,
        tokens: set[str],
        item_ids: set[str],
        limit: int = 3,
        *,
        max_chapter_order: int | None = None,
    ) -> list[dict[str, Any]]:
        scored: list[tuple[int, dict[str, Any]]] = []
        for q in self.quests:
            score = 0
            q_items = {str(t.get("item") or "").lower() for t in (q.get("tasks") or []) if t.get("item")}
            matched_item = bool(item_ids and (q_items & item_ids))
            if max_chapter_order is not None and not matched_item:
                if int(q.get("chapter_order", 0) or 0) > max_chapter_order:
                    continue
            if matched_item:
                score += 12
            ch_title = str(q.get("chapter_title") or "")
            raw_desc = " ".join(q.get("description") or [])
            clean_desc = _FLAVOR_QUOTE_RE.sub(" ", raw_desc)
            hay = _norm(
                ch_title
                + " "
                + q.get("title", "")
                + " "
                + q.get("subtitle", "")
                + " "
                + clean_desc
                + " "
                + " ".join(str(t.get("name_ru") or "") + " " + str(t.get("item") or "") for t in (q.get("tasks") or []))
            )
            for tok in tokens:
                if tok in hay:
                    score += 3 if len(tok) >= 5 else 1
            if score > 0:
                scored.append((score, q))
        scored.sort(key=lambda x: (x[0], -int(x[1].get("chapter_order", 0))), reverse=True)
        return [q for _, q in scored[:limit]]

    def _build_progression_lines(
        self,
        query: str,
        ftb: dict[str, Any] | None,
        frontier_ids: set[str],
    ) -> list[str]:
        chapters = list(getattr(self, "chapters", []) or [])
        if not chapters:
            return []
        has_ftb = isinstance(ftb, dict) and bool(ftb.get("frontier") or ftb.get("current_chapter"))
        q_text = query or ""
        if not has_ftb and not _QUEST_TOPIC_RE.search(q_text):
            return []

        cur_title = str((ftb or {}).get("current_chapter") or "").strip()
        cur_order = -1
        ladder_parts: list[str] = []
        for ch in chapters:
            title = str(ch.get("title") or ch.get("id") or "")
            cnt = int(ch.get("quest_count") or 0)
            ord_idx = int(ch.get("order_index", 0) or 0)
            mark = " [сейчас тут]" if cur_title and title.lower() == cur_title.lower() else ""
            if mark:
                cur_order = ord_idx
            ladder_parts.append(f"{ord_idx + 1}. {title} ({cnt}){mark}")

        out = ["Прогрессия глав мода (от старта к финалу): " + " → ".join(ladder_parts)]

        tier_hits = _detect_tier_hits(q_text)
        wants_progression = bool(_PROGRESSION_ASK_RE.search(q_text))
        if not tier_hits and not wants_progression:
            return out

        by_ch = getattr(self, "quests_by_chapter", {}) or {}
        milestone_lines: list[str] = []
        if tier_hits:
            per_ch_limit = None if len(tier_hits) == 1 else (12 if len(tier_hits) == 2 else 4)
            for ch in chapters:
                title = str(ch.get("title") or "")
                lead_tier = title.split("-", 1)[0].strip().lower()
                if lead_tier not in tier_hits:
                    continue
                ord_idx = int(ch.get("order_index", 0) or 0)
                ch_quests = list(by_ch.get(ord_idx, []))
                for q in ch_quests[:per_ch_limit]:
                    qid = str(q.get("id") or "")
                    prefix = "[уже открыт] " if qid in frontier_ids else ""
                    milestone_lines.append(prefix + self._format_quest_brief(q))
        else:
            start_order = max(0, cur_order)
            for ch in chapters:
                ord_idx = int(ch.get("order_index", 0) or 0)
                if ord_idx < start_order or ord_idx > start_order + 5:
                    continue
                ch_quests = [q for q in by_ch.get(ord_idx, []) if str(q.get("id") or "") not in frontier_ids]
                if ch_quests:
                    milestone_lines.append(self._format_quest_brief(ch_quests[0]))
                    if ord_idx == start_order + 1 and len(ch_quests) > 1:
                        milestone_lines.append(self._format_quest_brief(ch_quests[-1]))

        if milestone_lines:
            out.append("Ключевые квесты следующих этапов:\n  - " + "\n  - ".join(milestone_lines))
        return out

    def _format_quest_brief(self, q: dict[str, Any]) -> str:
        desc = " ".join(q.get("description") or [])
        if len(desc) > 220:
            desc = desc[:220].rstrip() + "…"
        tasks = ", ".join(
            f"{t['name_ru']} {t['amount']} мБ" if t.get("fluid") else
            f"{t.get('name_ru') or t.get('item') or t.get('title') or 'Отметка'} x{t.get('count', 1)}"
            for t in (q.get("tasks") or [])
        )
        bits = [f"[{q.get('chapter_title', q.get('chapter', ''))}] {q.get('title', '')}"]
        if tasks:
            bits.append(f"задача: {tasks}")
        if desc:
            bits.append(desc)
        return " — ".join(bits)

    def build_guide_context(
        self,
        query: str,
        guide_snapshot: dict[str, Any] | None = None,
        *,
        include_guide_lookup: bool = True,
    ) -> str:
        """Merge optional static quest/basics search with live Java guide_snapshot."""
        snap = guide_snapshot if isinstance(guide_snapshot, dict) else {}
        lines: list[str] = []

        # Collect item IDs & search text from query + live held/looking_at
        item_ids: set[str] = set()
        search_chunks = [query or ""]

        gui_data = snap.get("client_gui")
        if isinstance(gui_data, dict):
            hov_slot = gui_data.get("hovered_slot")
            if isinstance(hov_slot, dict):
                sid = str(hov_slot.get("id") or "").lower()
                if sid:
                    item_ids.add(sid)
                if hov_slot.get("name"):
                    search_chunks.append(f"{hov_slot.get('name')} {sid}")
            for viewer_key in ("jei", "emi"):
                viewer_data = gui_data.get(viewer_key)
                if isinstance(viewer_data, dict):
                    hi = viewer_data.get("hovered_ingredient")
                    if isinstance(hi, dict):
                        vid = str(hi.get("id") or "").lower()
                        if vid:
                            item_ids.add(vid)
                        if hi.get("name"):
                            search_chunks.append(f"{hi.get('name')} {vid}")

        held = snap.get("held_item")
        if isinstance(held, dict) and held.get("name"):
            hid = str(held.get("id") or "").lower()
            if hid:
                item_ids.add(hid)
            search_chunks.append(f"{held.get('name')} {hid}")
            lines.append(f"В руке игрока: {held['name']} x{held.get('count', 1)} ({hid or '?'})")

        offhand = snap.get("offhand_item")
        if isinstance(offhand, dict) and offhand.get("name"):
            lines.append(f"Во второй руке: {offhand['name']} x{offhand.get('count', 1)}")

        look = snap.get("looking_at")
        if isinstance(look, dict) and look.get("name"):
            lid = str(look.get("id") or "").lower()
            if lid:
                item_ids.add(lid)
            search_chunks.append(f"{look.get('name')} {lid}")
            look_str = f"Смотрит на блок: {look['name']} ({lid or '?'})"
            if "contents" in look and isinstance(look.get("contents"), list):
                contents = look["contents"]
                if contents:
                    c_txt = ", ".join(f"{c.get('name', '?')} x{c.get('count', 1)}" for c in contents[:10])
                    look_str += f"; внутри контейнера лежит: {c_txt}"
                else:
                    look_str += "; внутри контейнера пусто"
            gt_txt = _format_gt_machine(look.get("gt_machine"))
            if gt_txt:
                look_str += "; машина: " + gt_txt
            lines.append(look_str)

        inv = snap.get("inventory") or []
        if inv:
            inv_txt = ", ".join(f"{it.get('name', '?')} x{it.get('count', 1)}" for it in inv[:20])
            lines.append(f"Инвентарь игрока: {inv_txt}")

        if snap.get("dimension") or snap.get("y") is not None or snap.get("pos"):
            pos = snap.get("pos")
            pos_str = f"[{pos[0]}, {pos[1]}, {pos[2]}]" if isinstance(pos, (list, tuple)) and len(pos) >= 3 else f"Y={snap.get('y', '?')}"
            dim = snap.get("dimension") or "?"
            biome = snap.get("biome") or ""
            tod = snap.get("time_of_day") or ""
            weather = snap.get("weather") or ""
            extras = [p for p in (f"биом={biome}" if biome else "", tod, weather) if p]
            ext_str = f" ({', '.join(extras)})" if extras else ""
            lines.append(f"Позиция: мир={dim}, {pos_str}{ext_str}")

        esight = snap.get("entity_in_sight")
        if isinstance(esight, dict) and esight.get("name"):
            color = f", цвет={esight['color']}" if esight.get("color") else ""
            dist = f", дистанция={esight['dist']}м" if esight.get("dist") is not None else ""
            eid = esight.get("id") or "?"
            lines.append(f"В прицеле моб/сущность: {esight['name']} ({eid}{color}{dist})")

        hotbar = snap.get("hotbar")
        if isinstance(hotbar, list) and hotbar:
            cells: list[str] = []
            for cell in hotbar[:9]:
                if not isinstance(cell, dict):
                    continue
                idx = cell.get("slot", "?")
                if cell.get("empty") or not cell.get("name"):
                    cells.append(f"{idx}=пусто")
                else:
                    cnt = cell.get("count", 1)
                    cells.append(f"{idx}={cell['name']}" + (f" x{cnt}" if isinstance(cnt, int) and cnt > 1 else ""))
            sel = snap.get("selected_slot")
            sel_txt = f", выбран слот {sel}" if sel else ""
            lines.append(
                f"Хотбар игрока (слоты слева направо 1-9{sel_txt}): " + ", ".join(cells)
                + ". На вопросы про слоты отвечай строго по этому списку, не по картинке."
            )

        nearby_mobs = snap.get("nearby_entities") or []
        if nearby_mobs:
            lines.append("Рядом мобы/сущности: " + _format_nearby_entities(nearby_mobs, limit=16))

        nearby_mach = snap.get("nearby_machines") or []
        if nearby_mach:
            lines.append("Рядом машины/механизмы: " + ", ".join(str(x) for x in nearby_mach[:8]))

        vit_txt = _format_vitals(snap.get("vitals"))
        if vit_txt:
            lines.append("Состояние игрока: " + vit_txt)
        cont_txt = _format_open_container(snap.get("open_container"))
        if cont_txt:
            lines.append(cont_txt)
        gui_txt = _format_client_gui(snap.get("client_gui"))
        if gui_txt:
            lines.append("Клиент игрока: " + gui_txt)

        if not include_guide_lookup:
            return "\n".join(lines)

        # Live FTB Quests frontier from ServerQuestFile
        ftb = snap.get("ftb_quests")
        frontier_ids: set[str] = set()
        if isinstance(ftb, dict) and (ftb.get("frontier") or ftb.get("current_chapter")):
            done_n = ftb.get("completed_count", 0)
            tot_n = ftb.get("total_count", len(self.quests))
            ch = ftb.get("current_chapter") or "?"
            lines.append(f"Прогресс FTB Quests: глава «{ch}», сдано {done_n}/{tot_n}")
            frontier = ftb.get("frontier") or []
            if frontier:
                f_items: list[str] = []
                for fq in frontier[:4]:
                    qid = str(fq.get("id") or "")
                    frontier_ids.add(qid)
                    full_q = self.quests_by_id.get(qid)
                    if full_q:
                        f_items.append(self._format_quest_brief(full_q))
                    else:
                        f_items.append(f"{fq.get('title', qid)} ({fq.get('chapter', '')})")
                lines.append("Открытые прямо сейчас квесты (следующий шаг):\n  - " + "\n  - ".join(f_items))

        lines.extend(self._build_progression_lines(query, ftb if isinstance(ftb, dict) else None, frontier_ids))

        # Live RecipeManager recipes (vanilla + GTCEu GTRecipe)
        recipes = snap.get("recipes") or []
        if recipes:
            r_lines: list[str] = []
            for rec in recipes[:8]:
                mach = rec.get("machine") or rec.get("type") or "крафт"
                ins = ", ".join(rec.get("inputs") or [])
                outs = ", ".join(rec.get("outputs") or [])
                tier = f" [{rec['tier']}, {rec['eut']} EU/t]" if rec.get("tier") and rec.get("eut") else ""
                r_lines.append(f"{mach}{tier}: вход: {ins} → получается: {outs}")
            lines.append("Точные рецепты из игры (RecipeManager):\n  - " + "\n  - ".join(r_lines))

        # Static guide search (basics + matching quests)
        tier_hits = _detect_tier_hits(query)
        cur_order = -1
        if isinstance(ftb, dict) and ftb.get("current_chapter"):
            cur_title = str(ftb.get("current_chapter") or "").strip().lower()
            for ch in getattr(self, "chapters", []) or []:
                if str(ch.get("title") or "").strip().lower() == cur_title:
                    cur_order = int(ch.get("order_index", 0) or 0)
                    break
        max_q_order = (cur_order + 1) if (cur_order >= 0 and not tier_hits) else None

        tokens = _stem_tokens(" ".join(search_chunks))
        matched_basics = self._search_basics(tokens, limit=2) if getattr(self, "basics", None) else []
        if tier_hits and not _BOOK_OPEN_ASK_RE.search(query or ""):
            matched_basics = [
                b for b in matched_basics if "книгу квестов" not in str(b.get("title") or "").lower()
            ]
        if matched_basics:
            for b in matched_basics:
                lines.append(f"Справка ({b['title']}): {b['body']}")

        matched_quests = (
            [
                q
                for q in self._search_quests(tokens, item_ids, limit=3, max_chapter_order=max_q_order)
                if q["id"] not in frontier_ids
            ]
            if getattr(self, "quests", None)
            else []
        )
        if matched_quests:
            q_lines = [self._format_quest_brief(q) for q in matched_quests]
            lines.append("Подходящие квесты мода:\n  - " + "\n  - ".join(q_lines))

        if not lines:
            return ""

        lines.append(
            "ПРАВИЛО ГИДА: опирайся ТОЛЬКО на факты и рецепты выше. Если нужного рецепта выше нет — "
            "прямо скажи нажать R в JEI, НИКОГДА не выдумывай ингредиенты."
        )
        return "\n".join(lines)


def format_scene_telemetry(guide_snapshot: dict[str, Any] | None) -> tuple[str, str, Any, str]:
    """Extract (biome, looking_at, pos, scene_text) from Java guide_snapshot for VisionMemory."""
    snap = guide_snapshot if isinstance(guide_snapshot, dict) else {}
    biome = str(snap.get("biome") or "").strip()
    pos = snap.get("pos")

    look_parts: list[str] = []
    look_block = snap.get("looking_at")
    if isinstance(look_block, dict) and look_block.get("name"):
        look_parts.append(str(look_block["name"]))
    esight = snap.get("entity_in_sight")
    if isinstance(esight, dict) and esight.get("name"):
        color = f" ({esight['color']})" if esight.get("color") else ""
        look_parts.append(f"{esight['name']}{color}")
    looking_at = "; ".join(look_parts)

    scene_bits: list[str] = []
    if biome:
        scene_bits.append(f"биом {biome}")
    if snap.get("time_of_day"):
        scene_bits.append(str(snap["time_of_day"]))
    if snap.get("weather"):
        scene_bits.append(str(snap["weather"]))
    if looking_at:
        scene_bits.append(f"смотрю на {looking_at}")
    if snap.get("nearby_entities"):
        scene_bits.append("рядом мобы: " + _format_nearby_entities(snap["nearby_entities"], limit=16))
    if snap.get("nearby_machines"):
        scene_bits.append("рядом машины: " + ", ".join(str(x) for x in snap["nearby_machines"][:6]))
    gui = snap.get("client_gui")
    if isinstance(gui, dict):
        cam = _CAMERA_LABELS.get(str(gui.get("camera") or ""))
        if cam:
            scene_bits.append(cam)
    if isinstance(look_block, dict):
        gt_txt = _format_gt_machine(look_block.get("gt_machine"))
        if gt_txt:
            scene_bits.append("станок: " + gt_txt)
    return biome, looking_at, pos, "; ".join(scene_bits)


def _format_nearby_entities(entities: Any, *, limit: int = 16) -> str:
    """Aggregate Java nearby_entities list (`dict` or `str`) into readable counts like 'Свинья x2 (9.5м)'."""
    if not isinstance(entities, list) or not entities:
        return ""
    grouped: dict[str, list[float | None]] = {}
    for entry in entities[: max(1, limit)]:
        if isinstance(entry, dict):
            name = str(entry.get("name") or entry.get("id") or "?").strip()
            raw_dist = entry.get("dist")
            dist = float(raw_dist) if isinstance(raw_dist, (int, float)) else None
        else:
            name = str(entry).strip()
            dist = None
        if name:
            grouped.setdefault(name, []).append(dist)
    parts: list[str] = []
    for name, dists in grouped.items():
        valid_dists = [d for d in dists if d is not None]
        if len(dists) > 1:
            near = f" (ближайшая {min(valid_dists):.1f}м)" if valid_dists else ""
            parts.append(f"{name} x{len(dists)}{near}")
        else:
            d_str = f" ({valid_dists[0]:.1f}м)" if valid_dists else ""
            parts.append(f"{name} x1{d_str}")
    return ", ".join(parts)


@lru_cache(maxsize=1)
def get_game_guide() -> GameGuide:
    return GameGuide()
