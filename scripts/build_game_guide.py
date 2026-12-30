#!/usr/bin/env python3
"""Build observer-service/knowledge/game_guide.json from FTB Quests SNBT + ru_ru.json + novice basics.

Contains ZERO personal data / chat logs — safe to commit to skuf-addon git.
Re-run whenever quests or localization change:
    python scripts/build_game_guide.py
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_QUESTS_DIR = REPO_ROOT / "quests" / "config" / "ftbquests" / "quests"
DEFAULT_LANG_PATH = REPO_ROOT / "src" / "main" / "resources" / "assets" / "skufaddon" / "lang" / "ru_ru.json"
DEFAULT_OUT_PATH = REPO_ROOT / "observer-service" / "knowledge" / "game_guide.json"

_COLOR_CODE_RE = re.compile(r"&[0-9a-fk-orA-FK-OR]")
_NUM_RE = re.compile(r"^-?(?:\d+\.\d+|\d+)(?:[bBsSlLfFdD])?$")

NOVICE_BASICS: list[dict[str, Any]] = [
    {
        "id": "controls_inventory",
        "title": "Базовое управление и инвентарь Minecraft",
        "keywords": ["управление", "кнопки", "инвентарь", "куда нажать", "первый раз", "ходить", "сломать", "поставить", "верстак"],
        "body": (
            "WASD — ходить, Пробел — прыжок, Shift — присесть (не падать с края и открывать шифт-кликом), "
            "E — инвентарь, ЛКМ — ломать/бить, ПКМ — ставить/открывать машины и сундуки, Q — выкинуть предмет, "
            "колёсико или 1-9 — слот на панели. Дерево ломается рукой -> в инвентаре E доски -> 4 доски = верстак."
        ),
    },
    {
        "id": "zpm_vtykanie",
        "title": "Сингулярный Втыкатель ZPM и запас Втыкания",
        "keywords": ["втыкатель", "втыкание", "мачта", "кассета", "слепок", "затор", "скрытый УТ"],
        "body": (
            "Мачта берёт 32 768 EU/t на поле радиусом 64 блока по горизонтали на любой высоте. Привязка не нужна. "
            "Поле вдвое уменьшает прирост скрытого УТ и ускоряет восстановление вчетверо. С ВП штраф +10 станет +7,5. "
            "Сауна охлаждает обычный УТ. Несколько мачт не усиливают эффект. За минуту работы станок запасает 30 с "
            "защиты от повторных штрафов за затор. Простой и отключение поля сохраняют запас. Без поля защиты нет. "
            "На производство нужно ещё 65 536 EU/t. Из сырья на одну Кассету в сборщике мачта делает две за 12 с. "
            "Кассета с ведром Баланды даёт два Слепка за 30 с. Работа соседних станков не требуется."
        ),
    },
    {
        "id": "gate_travel",
        "title": "С последней смены в ПГТ и обратно",
        "keywords": ["ПГТ", "Врата", "автобус", "покой", "вернуться", "билет", "закат"],
        "body": (
            "Сингулярность остаётся в шине. Три станка в пределах 64 блоков должны быть без ВП, заторов и обоих видов УТ. "
            "Замена станка сбросит минуту покоя. После открытия пройди через Врата 15×9×17 (Проходная Здравграда) на улицу Додиков в Новокопейском и подойди к Дому культуры (−558, −2608). "
            "На завод возвращает жёлтая площадка (−658, −2540) или /pgt home. Если проходную разобрали, попадёшь к точке появления."
        ),
    },
    {
        "id": "ftb_quests_book",
        "title": "Как открыть книгу квестов FTB Quests",
        "keywords": ["квест", "квесты", "книжка", "книга", "ftb", "quests", "куда идти", "че делать", "дальше"],
        "body": (
            "Книга квестов FTB Quests открывается клавишей ~ (ё) или иконкой книжки сверху слева при открытом инвентаре (E). "
            "Слева — главы по порядку (начинай с «Steam - Первая смена»), стрелки показывают порядок квестов, награды забираются кликом по выполненному квесту."
        ),
    },
    {
        "id": "jei_recipes",
        "title": "Как смотреть рецепты и крафты в JEI / EMI",
        "keywords": ["jei", "emi", "рецепт", "крафт", "как скрафтить", "из чего", "где взять", "посмотреть"],
        "body": (
            "Справа в инвентаре (E) панель JEI/EMI со всеми предметами сборки. Внизу поиск по русскому названию. "
            "Наведи мышку на предмет и нажми R — как его скрафтить; нажми U — где он используется; "
            "A — добавить в закладки слева. Вверху вкладки переключают верстак, печку и машины GregTech."
        ),
    },
    {
        "id": "gtceu_voltage_explosions",
        "title": "GregTech (GTCEu): вольтаж, кабели и взрывы машин",
        "keywords": ["взрыв", "взорвал", "напряжение", "вольтаж", "ток", "кабель", "дождь", "сгорел", "тир", "lv", "mv", "hv", "gtceu", "грегтех"],
        "body": (
            "Главные грабли GregTech: 1) НЕ подавай более высокий тир напряжения в более слабую машину (например MV в LV) — машина сразу ВЗОРВЁТСЯ. "
            "2) Ставь крышу над электрическими машинами — под ДОЖДЁМ они взрываются. "
            "3) Кабель должен подходить по тиру и амперам, иначе он сгорит и ударит током (изолируй резиной). "
            "Тиры по порядку: Steam -> LV (32 EU/t) -> MV (128) -> HV (512) -> EV (2048) -> IV (8192) -> LuV (32768) -> ZPM (131072) -> UV (524288) -> UHV (2097152)."
        ),
    },
    {
        "id": "gtceu_ores_veins",
        "title": "Рудные жилы GregTech и Скуфит",
        "keywords": ["руда", "жила", "копать", "шахта", "скуфит", "камешки", "где найти", "высота"],
        "body": (
            "В GregTech руды спавнятся не поштучно, а огромными жилами (венами) раз в несколько чанков. "
            "На поверхности над жилой валяются маленькие камешки-индикаторы — копай прямо под ними. "
            "Скуфит (стартовая руда SkufAddon) копается в обычном мире на высоте Y=16..90 и плавится в слитки."
        ),
    },
    {
        "id": "skufaddon_reports_tilt",
        "title": "Рапорты и скрытый тильт в Skuf Addon",
        "keywords": ["рапорт", "репорт", "f8", "комиссия", "тильт", "ут", "перегрев", "жалоба"],
        "body": (
            "Чтобы кинуть рапорт, открой Заводскую комиссию клавишей из подсказки под миникартой. "
            "По умолчанию это F8. Переназначить её можно в настройках управления в разделе Skuf Addon → Подать рапорт. "
            "Сауна Егора снимает обычный УТ. Затяжные заторы повышают скрытый УТ и могут расплавить кабели. Устраняй причину затора."
        ),
    },
]


class _SnbtParser:
    """Minimal recursive-descent parser for FTB Quests SNBT files."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0
        self.n = len(text)

    def _skip_ws(self) -> None:
        while self.pos < self.n:
            ch = self.text[self.pos]
            if ch in " \t\r\n,":
                self.pos += 1
            elif ch == "/" and self.pos + 1 < self.n and self.text[self.pos + 1] == "/":
                nl = self.text.find("\n", self.pos)
                self.pos = self.n if nl == -1 else nl + 1
            else:
                break

    def parse(self) -> Any:
        self._skip_ws()
        return self._parse_value()

    def _parse_value(self) -> Any:
        self._skip_ws()
        if self.pos >= self.n:
            return None
        ch = self.text[self.pos]
        if ch == "{":
            return self._parse_object()
        if ch == "[":
            return self._parse_list()
        if ch in ('"', "'"):
            return self._parse_quoted()
        return self._parse_atom()

    def _parse_object(self) -> dict[str, Any]:
        self.pos += 1  # '{'
        out: dict[str, Any] = {}
        while self.pos < self.n:
            self._skip_ws()
            if self.pos < self.n and self.text[self.pos] == "}":
                self.pos += 1
                return out
            if self.text[self.pos] in ('"', "'"):
                key = self._parse_quoted()
            else:
                key = self._parse_unquoted_key()
            self._skip_ws()
            if self.pos < self.n and self.text[self.pos] == ":":
                self.pos += 1
            val = self._parse_value()
            out[key] = val
        return out

    def _parse_list(self) -> list[Any]:
        self.pos += 1  # '['
        # Handle typed NBT arrays like [I; 1, 2] or [L; ...]
        self._skip_ws()
        if self.pos + 1 < self.n and self.text[self.pos] in "BIL" and self.text[self.pos + 1] == ";":
            self.pos += 2
        out: list[Any] = []
        while self.pos < self.n:
            self._skip_ws()
            if self.pos < self.n and self.text[self.pos] == "]":
                self.pos += 1
                return out
            out.append(self._parse_value())
        return out

    def _parse_quoted(self) -> str:
        quote = self.text[self.pos]
        self.pos += 1
        chars: list[str] = []
        while self.pos < self.n:
            ch = self.text[self.pos]
            if ch == "\\" and self.pos + 1 < self.n:
                nxt = self.text[self.pos + 1]
                chars.append({"n": "\n", "t": "\t", "r": "\r"}.get(nxt, nxt))
                self.pos += 2
                continue
            if ch == quote:
                self.pos += 1
                return "".join(chars)
            chars.append(ch)
            self.pos += 1
        return "".join(chars)

    def _parse_unquoted_key(self) -> str:
        start = self.pos
        while self.pos < self.n and self.text[self.pos] not in ": \t\r\n}":
            self.pos += 1
        return self.text[start : self.pos].strip()

    def _parse_atom(self) -> Any:
        start = self.pos
        while self.pos < self.n and self.text[self.pos] not in ",}] \t\r\n":
            self.pos += 1
        tok = self.text[start : self.pos].strip()
        low = tok.lower()
        if low == "true":
            return True
        if low == "false":
            return False
        if _NUM_RE.match(tok):
            core = tok.rstrip("bBsSlLfFdD")
            return float(core) if "." in core else int(core)
        return tok


def parse_snbt(text: str) -> Any:
    return _SnbtParser(text).parse()


def _clean_text(s: Any) -> str:
    if not isinstance(s, str):
        return ""
    return _COLOR_CODE_RE.sub("", s).strip()


def _item_display_name(item_id: str, lang: dict[str, str]) -> str:
    """Resolve Russian display name from ru_ru.json when available."""
    if not item_id or ":" not in item_id:
        return item_id
    ns, path = item_id.split(":", 1)
    for prefix in (f"item.{ns}.{path}", f"block.{ns}.{path}", f"material.{ns}.{path}"):
        if prefix in lang:
            return lang[prefix]
    # Try stripping common GTCEu suffixes like _ingot, _dust, raw_
    base = re.sub(r"^raw_", "", path)
    base = re.sub(r"_(?:ingot|dust|gem|plate|rod|ore)$", "", base)
    if f"material.{ns}.{base}" in lang:
        return f"{lang[f'material.{ns}.{base}']} ({path})"
    return path.replace("_", " ")


def build_guide_data(quests_dir: Path, lang_path: Path | None = None) -> dict[str, Any]:
    """Parse FTB Quests SNBT chapters + ru_ru.json into a clean DAG guide dataset."""
    lang: dict[str, str] = {}
    if lang_path and lang_path.exists():
        lang = json.loads(lang_path.read_text(encoding="utf-8"))

    chapters_dir = quests_dir / "chapters"
    chapter_files = sorted(chapters_dir.glob("*.snbt"))
    chapters: list[dict[str, Any]] = []
    quests: list[dict[str, Any]] = []
    all_quest_ids: set[str] = set()
    all_chapter_ids: set[str] = set()
    dep_edges: list[tuple[str, str]] = []

    for path in chapter_files:
        raw = parse_snbt(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            continue
        ch_id = str(raw.get("id") or "")
        ch_filename = str(raw.get("filename") or path.stem)
        ch_title = _clean_text(raw.get("title") or ch_filename)
        order_idx = int(raw.get("order_index") or 0)
        if ch_id:
            all_chapter_ids.add(ch_id)

        ch_quest_ids: list[str] = []
        for q in raw.get("quests") or []:
            if not isinstance(q, dict):
                continue
            qid = str(q.get("id") or "")
            qtitle = _clean_text(q.get("title") or "")
            subtitle = _clean_text(q.get("subtitle") or "")
            desc = [_clean_text(ln) for ln in (q.get("description") or []) if _clean_text(ln)]
            deps = [str(d) for d in (q.get("dependencies") or []) if d]

            tasks_out: list[dict[str, Any]] = []
            for t in q.get("tasks") or []:
                if not isinstance(t, dict):
                    continue
                item_raw = t.get("item")
                item_id = ""
                if isinstance(item_raw, dict):
                    item_id = str(item_raw.get("id") or "")
                elif isinstance(item_raw, str):
                    item_id = item_raw
                task_entry: dict[str, Any] = {
                    "type": str(t.get("type") or "item"),
                    "count": int(t.get("count") or 1),
                }
                if item_id:
                    task_entry["item"] = item_id
                    task_entry["name_ru"] = _item_display_name(item_id, lang)
                if t.get("fluid"):
                    fluid = str(t["fluid"])
                    task_entry.update(fluid=fluid, amount=int(t["amount"]), name_ru=_item_display_name(fluid, lang))
                if t.get("advancement"):
                    task_entry["advancement"] = str(t["advancement"])
                if t.get("title"):
                    task_entry["title"] = _clean_text(t["title"])
                tasks_out.append(task_entry)

            rewards_out: list[dict[str, Any]] = []
            for r in q.get("rewards") or []:
                if not isinstance(r, dict):
                    continue
                ritem = r.get("item")
                rid = str(ritem.get("id") if isinstance(ritem, dict) else (ritem or ""))
                if rid:
                    rewards_out.append(
                        {
                            "item": rid,
                            "name_ru": _item_display_name(rid, lang),
                            "count": int(r.get("count") or 1),
                        }
                    )

            if not qtitle and tasks_out:
                qtitle = tasks_out[0].get("name_ru") or tasks_out[0].get("title") or qid

            quests.append(
                {
                    "id": qid,
                    "chapter": ch_filename,
                    "chapter_title": ch_title,
                    "chapter_order": order_idx,
                    "title": qtitle,
                    "subtitle": subtitle,
                    "description": desc,
                    "dependencies": deps,
                    "tasks": tasks_out,
                    "rewards": rewards_out,
                }
            )
            if qid:
                all_quest_ids.add(qid)
                ch_quest_ids.append(qid)
                for d in deps:
                    dep_edges.append((d, qid))

        chapters.append(
            {
                "id": ch_id,
                "filename": ch_filename,
                "title": ch_title,
                "order_index": order_idx,
                "quest_count": len(ch_quest_ids),
            }
        )

    chapters.sort(key=lambda c: c["order_index"])
    # Preserve the numeric order of tasks within each SNBT chapter (7.2 before 7.10).
    quests.sort(key=lambda q: q["chapter_order"])
    dangling = sorted({d for d, _ in dep_edges} - all_quest_ids - all_chapter_ids)

    return {
        "schema_version": "1.0",
        "chapters": chapters,
        "quests": quests,
        "basics": NOVICE_BASICS,
        "stats": {
            "chapter_count": len(chapters),
            "quest_count": len(quests),
            "dependency_edges": len(dep_edges),
            "dangling_dependencies": dangling,
        },
    }


def main() -> int:
    data = build_guide_data(DEFAULT_QUESTS_DIR, DEFAULT_LANG_PATH)
    DEFAULT_OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    DEFAULT_OUT_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    s = data["stats"]
    print(
        f"[game_guide] chapters={s['chapter_count']} quests={s['quest_count']} "
        f"edges={s['dependency_edges']} dangling={len(s['dangling_dependencies'])} -> {DEFAULT_OUT_PATH}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
