"""Refresh the embedded game data in docs/roadmap.html from the checked-in quest book."""
import base64
import json
import re
from pathlib import Path

from generate_ftbquests import CDIR, CHAPTERS, EVENT_LABELS, Q, emit_chapter

ROOT = Path(__file__).resolve().parents[1]
HTML = ROOT / "docs/roadmap.html"
ASSETS = ROOT / "src/main/resources/assets/skufaddon"
COMMON = ROOT / "src/main/java/com/arturgpt/skufaddon/common"


def read(path):
    return path.read_text(encoding="utf-8")


def plain(s):
    return re.sub(r"[&§][0-9a-fklmnor]", "", s)


def book():
    refs = {q["id"]: q["title"].split()[0] for q in Q.values()}
    quests = {}
    chapters = []
    for order, (fn, title, icon, keys) in enumerate(CHAPTERS):
        if read(Path(CDIR) / (fn + ".snbt")) != emit_chapter(fn, title, icon, order, keys) + "\n":
            raise ValueError(f"{fn}.snbt does not match generate_ftbquests.py")
        tier, name = plain(title).split(" - ", 1)
        chapters.append(dict(tier=tier, name=name, icon=icon))
        for key in keys:
            q = Q[key]
            quests[refs[q["id"]]] = dict(
                tier=order, title=plain(q["title"].split(" · ", 1)[1]), icon=q["icon"],
                subtitle=plain(q.get("subtitle", "")), rewards=q.get("rewards", []),
                tasks=[dict(t, label=EVENT_LABELS[t["advancement"]]) if t["k"] == "advancement" else t
                       for t in q["tasks"]],
                deps=[refs[i] for i in q.get("deps", [])], any=q.get("any_dependency", False),
                desc=[plain(line) for line in q["desc"] if line and not line.startswith(
                    ("&bИз прошлых глав", "&bДостаточно одного задания"))],
            )
    return chapters, quests


def hand():
    """Read the actual VP shape, including the three curled fingers, for the pixel landscape."""
    src = read(COMMON / "machine/multiblock/vp/VpHand.java")
    cells = {}
    body = src.split("private VpHand() {")[1].split("private void curl")[0]
    for line in body.splitlines():
        curl = re.search(r"curl\((\d+), (\d+)\);", line)
        if curl:
            x, y = map(int, curl.groups())
            boxes = [('P', x, x+1, 9, y, 1, 4), ('P', x, x+1, y-3, y-1, 5, 5),
                     ('S', x, x+1, y-2, y-2, 4, 5), ('S', x, x+1, y-2, y-2, 1, 1)]
        elif m := re.search(r"box\('(.)', ([0-9, ]+)\);", line):
            boxes = [(m[1], *map(int, m[2].split(',')))]
        else:
            continue
        for mat, x0, x1, y0, y1, z0, z1 in boxes:
            for x in range(x0, x1+1):
                for y in range(y0, y1+1):
                    for z in range(z0, z1+1):
                        cells[x, y, z] = mat
    if list(cells.values()).count("P") != 273:
        raise ValueError("Check VP geometry and construction notes")
    return [[x, y, z, m] for (x, y, z), m in cells.items() if m != " "]


def ring():
    src = read(COMMON / "machine/multiblock/collider/ColliderRing.java")
    rows = re.findall(r'"([. PHFC]{11})"', src.split("LAYERS = {")[1].split("};")[0])
    layout = "".join(rows)
    if len(rows) != 55 or [layout.count(c) for c in "PHFC"] != [143, 12, 4, 1]:
        raise ValueError("Check collider geometry")
    return [[x-5, i//11, i%11-5, c] for i, row in enumerate(rows)
            for x, c in enumerate(row) if c not in " ."]


def endgame():
    result = []
    for name, w, d, h, key, amount in [
        ("SilenceTower", 9, 9, 13, "S", 12), ("FactoryCube", 15, 15, 15, "T", 156),
        ("GateArch", 15, 9, 17, "G", 40),
    ]:
        src = read(COMMON / f"machine/multiblock/endgame/{name}.java")
        rows = re.findall(r'"([. A-Z]+)"', src)
        if len(rows) != d*h or any(len(row) != w for row in rows) or "".join(rows).count(key) != amount:
            raise ValueError(f"Check {name} geometry")
        result.append([[x-w//2, i//d, i%d-d//2, c] for i, row in enumerate(rows)
                       for x, c in enumerate(row) if c not in " ."])
    return result


def main():
    chapters, quests = book()
    lang = json.loads(read(ASSETS / "lang/ru_ru.json"))
    names = {k.split(".")[-1]: plain(v) for k, v in lang.items()
             if k.startswith(("item.skufaddon.", "block.skufaddon.", "material.skufaddon."))}
    ids = {}
    for kind, file, pattern in [
        ("items", "Items", r'\.item\("(\w+)"'),
        ("blocks", "Blocks", r'\.block\("(\w+)"'),
        ("materials", "Materials", r'new Material\.Builder\(SkufAddon.id\("(\w+)"'),
    ]:
        ids[kind] = re.findall(pattern, read(COMMON / f"data/Skuf{file}.java"))
    textures = ASSETS / "textures"
    paths = [p for p in (textures / "item").glob("*.png") if not p.stem.startswith("item_")]
    paths += [textures / "block" / (k + ".png") for k in ["vp_transmitter", "casing_pohuit_reinforced", "ugar_focus_module",
             "silence_projector", "factory_truss", "gate_section",
             "collision_casing", "silence_casing", "silence_lattice", "factory_casing", "heart_conduit", "checkpoint_casing", "dusk_lantern"]]
    icons = {p.stem: "data:image/png;base64," + base64.b64encode(p.read_bytes()).decode() for p in sorted(paths)}
    icons["ural_heart_block"] = icons["ural_heart"]
    controller = textures / "block/multiblock/memetic_collider/overlay_front.png"
    icons["memetic_collider"] = "data:image/png;base64," + base64.b64encode(controller.read_bytes()).decode()
    for id_ in ("singular_vtykatel", "correct_things_factory", "pgt_gate"):
        png = textures / f"block/multiblock/{id_}/overlay_front_active.png"
        icons[id_] = "data:image/png;base64," + base64.b64encode(png.read_bytes()).decode()
    data = dict(endgame=endgame(), ring=ring(), chapters=chapters, quests=quests, names=names, ids=ids, icons=icons, hand=hand())
    start, end = '<script id="book" type="application/json">', '</script>'
    before, old = read(HTML).split(start)
    after = old.split(end, 1)[1]
    raw = json.dumps(data, ensure_ascii=False, separators=(',', ':')).replace('<', r'\u003c')
    HTML.write_text(before + start + raw + end + after, encoding="utf-8", newline="\n")
    print(f"{len(chapters)} chapters, {len(quests)} quests, {len(icons)} sprites, {len(data['hand'])} VP blocks")


if __name__ == "__main__":
    main()
