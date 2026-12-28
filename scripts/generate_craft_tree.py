#!/usr/bin/env python3
"""Render the book's actual dependencies. Keep recipe notes in generate_ftbquests.py."""
import re
from pathlib import Path

from generate_ftbquests import CHAPTERS, Q

DOCS = Path(__file__).resolve().parents[1] / "docs"
BY_ID = {q["id"]: key for key, q in Q.items()}


def plain(text):
    return re.sub(r"&[0-9a-fk-or]", "", text)


def chapter_graph(keys):
    # External prerequisites are labelled, but only their original quest awards items.
    graph = ["```mermaid", "flowchart TD"]
    used = set()
    for key in keys:
        for node in [key] + [BY_ID[d] for d in Q[key].get("deps", [])]:
            if node in used:
                continue
            used.add(node)
            label = plain(Q[node]["title"]).replace('"', "#quot;")
            graph.append(f'  {node}["{label}"]')
        for dep in Q[key].get("deps", []):
            source = BY_ID[dep]
            arrow = "-->" if source in keys else "-.->"
            if Q[key].get("any_dependency"):
                arrow += "|или|"
            graph.append(f"  {source} {arrow} {key}")
    return "\n".join(graph + ["```"])


def main():
    lines = ["# Путь скуфа · Карта заданий", "",
             "Стрелка показывает условие открытия. Пунктир ведёт из предыдущей главы. "
             "Номера используются только в справочнике. Сырьё и режимы станков приведены под схемами.", "",
             "Путь Steam–UHV включает сборку станков и поездку через Врата в ПГТ. "
             "Условия перехода между тирами приведены в [сверке](../quests/recipe-audit.md)."]
    for _, title, _, keys in CHAPTERS:
        lines += ["", "## " + plain(title), "", chapter_graph(keys), "",
                  "<details><summary>Задания и рецепты</summary>", ""]
        for key in keys:
            q = Q[key]
            lines += ["**" + plain(q["title"]) + "**", ""]
            lines += [plain(line) for line in q["desc"] if line and not line.startswith(("&6&o", "&bИз прошлых глав"))]
            lines.append("")
        lines.append("</details>")
    (DOCS / "craft-tree.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
