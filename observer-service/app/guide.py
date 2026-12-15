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
    r"(?:\?"
    r"|\b(?:как\s+(?:скрафт|сделат|открыт|поставит|добыт|найти|варит|подключ|работает|пользоват|включ|убрат)"
    r"|куда\s+(?:нажат|идти|тыкат|деват|суват)"
    r"|где\s+(?:копат|найти|взят|искат|квест|рецепт|руда)"
    r"|что\s+(?:это|делат|дальше|нужно|такое|тут)"
    r"|че\s+(?:делат|тут|с\s+этим|с\s+этой|дальше|за\s+блок|за\s+штук)"
    r"|в\s+сундук\w*|зачем\s+нуж|из\s+чего|рецепт|крафт|квест\w*|скуфит\w*|похуит\w*|жижняк\w*"
    r"|нормис|честн\w*\s+стал|чпу|jei|emi|грегтех|gtceu|вольтаж|напряжен|помоги\b))",
    re.IGNORECASE,
)

_STOP_WORDS = {
    "как", "что", "где", "куда", "кто", "или", "это", "этим", "этой", "про", "для",
    "мне", "надо", "можно", "тут", "там", "вообще", "ваще", "просто", "бог", "ска", "бля",
}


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


class GameGuide:
    """Searchable static quest/basics guide + live Java snapshot formatter."""

    def __init__(self, guide_path: Path | None = None) -> None:
        self.path = guide_path or _DEFAULT_GUIDE_PATH
        self.chapters: list[dict[str, Any]] = []
        self.quests: list[dict[str, Any]] = []
        self.quests_by_id: dict[str, dict[str, Any]] = {}
        self.basics: list[dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            logger.warning("game_guide.json not found at %s", self.path)
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.chapters = list(data.get("chapters") or [])
            self.quests = list(data.get("quests") or [])
            self.quests_by_id = {str(q.get("id") or ""): q for q in self.quests if q.get("id")}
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

    def _search_quests(self, tokens: set[str], item_ids: set[str], limit: int = 3) -> list[dict[str, Any]]:
        scored: list[tuple[int, dict[str, Any]]] = []
        for q in self.quests:
            score = 0
            q_items = {str(t.get("item") or "").lower() for t in (q.get("tasks") or []) if t.get("item")}
            if item_ids and (q_items & item_ids):
                score += 12
            hay = _norm(
                q.get("title", "")
                + " "
                + q.get("subtitle", "")
                + " "
                + " ".join(q.get("description") or [])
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

    def _format_quest_brief(self, q: dict[str, Any]) -> str:
        desc = " ".join(q.get("description") or [])
        if len(desc) > 220:
            desc = desc[:220].rstrip() + "…"
        tasks = ", ".join(
            f"{t.get('name_ru') or t.get('item') or t.get('title')} x{t.get('count', 1)}"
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
    ) -> str:
        """Merge static quest/basics search with live Java guide_snapshot into compact prompt text."""
        snap = guide_snapshot if isinstance(guide_snapshot, dict) else {}
        lines: list[str] = []

        # Collect item IDs & search text from query + live held/looking_at
        item_ids: set[str] = set()
        search_chunks = [query or ""]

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
            lines.append(look_str)

        inv = snap.get("inventory") or []
        if inv:
            inv_txt = ", ".join(f"{it.get('name', '?')} x{it.get('count', 1)}" for it in inv[:20])
            lines.append(f"Инвентарь игрока: {inv_txt}")

        if snap.get("dimension") or snap.get("y") is not None:
            lines.append(f"Позиция: мир={snap.get('dimension', '?')}, высота Y={snap.get('y', '?')}")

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

        # Live RecipeManager recipes (vanilla + GTCEu GTRecipe)
        recipes = snap.get("recipes") or []
        if recipes:
            r_lines: list[str] = []
            for rec in recipes[:8]:
                mach = rec.get("machine") or rec.get("type") or "крафт"
                ins = ", ".join(rec.get("inputs") or [])
                outs = ", ".join(rec.get("outputs") or [])
                tier = f" [{rec['tier']}, {rec['eut']} EU/t]" if rec.get("tier") and rec.get("eut") else ""
                r_lines.append(f"{mach}{tier}: {ins} -> {outs}")
            lines.append("Точные рецепты из игры (RecipeManager):\n  - " + "\n  - ".join(r_lines))

        # Static guide search (basics + matching quests)
        tokens = _stem_tokens(" ".join(search_chunks))
        matched_basics = self._search_basics(tokens, limit=2)
        if matched_basics:
            for b in matched_basics:
                lines.append(f"Справка ({b['title']}): {b['body']}")

        matched_quests = [q for q in self._search_quests(tokens, item_ids, limit=3) if q["id"] not in frontier_ids]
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


@lru_cache(maxsize=1)
def get_game_guide() -> GameGuide:
    return GameGuide()
