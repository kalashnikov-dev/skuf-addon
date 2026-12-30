#!/usr/bin/env python3
"""Layer 3 audit: GTCEu recipe conflicts/shadowing, FTB Quests SNBT/'&'/2D-layout QA,
Community Pack 1.14.5 KubeJS & quest-merge compatibility, and 4-way doc parity.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[1]
sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(REPO_ROOT / "scripts"))
from construction import BATCHES  # noqa: E402
from snbt_util import load_snbt  # noqa: E402

DEFAULT_PACK: Path | None = None
VALID_AMP_RE = re.compile(r"(?<!\\)&(?![0-9a-fk-or])")


def touches_skuf(r: dict[str, Any]) -> bool:
    for grp in ("inputs_item", "outputs_item", "inputs_fluid", "outputs_fluid"):
        for c in r.get(grp, []):
            for a in c.get("alternatives", []):
                if a.startswith("skufaddon:"):
                    return True
    return "skufaddon" in r["id"]


def check_amp_escaping(quests_dir: Path) -> list[tuple[str, str, str]]:
    bad = []
    for p in sorted(quests_dir.glob("*.snbt")):
        data = load_snbt(p)
        for q in data.get("quests", []):
            fields = [("title", q.get("title", "")), ("subtitle", q.get("subtitle", ""))]
            for i, line in enumerate(q.get("description", [])):
                fields.append((f"desc[{i}]", line))
            for fname, val in fields:
                if not isinstance(val, str):
                    continue
                if VALID_AMP_RE.search(val):
                    bad.append((p.name, f"{q.get('title','')} ({fname})", val))
    return bad


def check_quest_layout_and_ids(quests_dir: Path) -> tuple[list[Any], list[Any], list[Any], set[str]]:
    overlaps = []
    bad_ids = []
    all_ids: dict[str, list[str]] = defaultdict(list)
    adv_issues = []
    adv_dir = REPO_ROOT / "src" / "main" / "resources" / "data" / "skufaddon" / "advancements"
    known_advs = {f"skufaddon:{p.stem}" for p in adv_dir.glob("*.json")}

    for p in sorted(quests_dir.glob("*.snbt")):
        data = load_snbt(p)
        all_ids[data["id"]].append(f"{p.name}:chapter")
        try:
            v = int(data["id"], 16)
            if v < 0 or v > 0x7FFFFFFFFFFFFFFF:
                bad_ids.append((p.name, data["id"], "chapter MSB set"))
        except ValueError:
            bad_ids.append((p.name, data["id"], "invalid hex"))

        qs = data.get("quests", [])
        for q in qs:
            qid = q["id"]
            all_ids[qid].append(f"{p.name}:quest:{q.get('title','')}")
            try:
                v = int(qid, 16)
                if v < 0 or v > 0x7FFFFFFFFFFFFFFF:
                    bad_ids.append((p.name, qid, "quest MSB set"))
            except ValueError:
                bad_ids.append((p.name, qid, "invalid hex"))
            for t in q.get("tasks", []):
                all_ids[t["id"]].append(f"{p.name}:task")
                if t.get("type") == "advancement":
                    adv = t.get("advancement", "")
                    if adv not in known_advs:
                        adv_issues.append((p.name, q.get("title", ""), f"missing advancement json: {adv}"))
                    if not t.get("title", "").strip():
                        adv_issues.append((p.name, q.get("title", ""), f"blank advancement title: {adv}"))
                    if not t.get("icon"):
                        adv_issues.append((p.name, q.get("title", ""), f"missing advancement icon: {adv}"))
            for rw in q.get("rewards", []):
                all_ids[rw["id"]].append(f"{p.name}:reward")

        # Pairwise 2D distance check (FTB Quests spacing: ~1.0 unit per tile, size scales diameter)
        for i in range(len(qs)):
            a = qs[i]
            xa, ya, sa = float(a.get("x", 0.0)), float(a.get("y", 0.0)), float(a.get("size", 1.0))
            for j in range(i + 1, len(qs)):
                b = qs[j]
                xb, yb, sb = float(b.get("x", 0.0)), float(b.get("y", 0.0)), float(b.get("size", 1.0))
                dist = math.hypot(xa - xb, ya - yb)
                min_dist = 0.45 * (sa + sb)
                if dist < min_dist:
                    overlaps.append((p.name, a.get("title", ""), b.get("title", ""), round(dist, 2), round(min_dist, 2)))

    dup_ids = [(k, v) for k, v in all_ids.items() if len(v) > 1]
    return overlaps, bad_ids, dup_ids + adv_issues, set(all_ids.keys())


def check_static_pairwise_conflicts(recipes: list[dict[str, Any]]) -> list[tuple[str, str, str, str]]:
    """Find pairs of GTRecipes in the same recipeType with identical or subset non-circuit inputs."""
    by_type: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in recipes:
        if r["kind"] == "gtceu" and (touches_skuf(r) or r["recipeType"].startswith("skufaddon:")):
            by_type[r["recipeType"]].append(r)

    def sig(r: dict[str, Any]) -> tuple[frozenset[str], frozenset[str], int | None]:
        items = frozenset(
            c["alternatives"][0]
            for c in r.get("inputs_item", [])
            if not c.get("isCircuit") and c.get("alternatives")
        )
        fluids = frozenset(
            c["alternatives"][0]
            for c in r.get("inputs_fluid", [])
            if c.get("alternatives")
        )
        return items, fluids, r.get("circuit")

    findings = []
    for rtype, rlist in by_type.items():
        sigs = [(r, sig(r)) for r in rlist]
        for i in range(len(sigs)):
            r1, (i1, f1, c1) = sigs[i]
            for j in range(i + 1, len(sigs)):
                r2, (i2, f2, c2) = sigs[j]
                if i1 == i2 and f1 == f2:
                    if c1 == c2:
                        findings.append((rtype, r1["id"], r2["id"], f"EXACT same inputs & circuit={c1}"))
                    elif c1 is None or c2 is None:
                        findings.append((rtype, r1["id"], r2["id"], f"SHADOW risk: circuit={c1} vs circuit={c2}"))
                elif (i1 <= i2 and f1 <= f2) or (i2 <= i1 and f2 <= f1):
                    # Only flag subset when one has NO circuit (classic GTCEu shadowing trap!)
                    if (i1 <= i2 and f1 <= f2 and c1 is None and c2 is not None) or (
                        i2 <= i1 and f2 <= f1 and c2 is None and c1 is not None
                    ):
                        findings.append((rtype, r1["id"], r2["id"], f"SUBSET circuit-less shadow: c1={c1} vs c2={c2}"))
    return findings


def scan_community_pack(
    pack_dir: Path | None,
    recipes: list[dict[str, Any]],
    skuf_quest_ids: set[str],
    addon_chapters_dir: Path,
) -> list[str]:
    out = ["## 4. Community Pack 1.14.5 Compatibility"]
    if pack_dir is None or not pack_dir.exists():
        out.append("SKIP — no `--pack-dir` provided or directory not found.")
        return out

    # Collect all non-skuf item/fluid IDs used by Skuf recipes
    used_items: set[str] = set()
    used_fluids: set[str] = set()
    for r in recipes:
        if not touches_skuf(r):
            continue
        for c in r.get("inputs_item", []):
            if not c.get("isCircuit"):
                used_items.update(c.get("alternatives", []))
        for c in r.get("inputs_fluid", []):
            used_fluids.update(c.get("alternatives", []))

    used_non_skuf = {x for x in (used_items | used_fluids) if not x.startswith("skufaddon:")}
    removals_hits = []
    hidden_hits = []
    kubejs_dir = pack_dir / "kubejs"
    if kubejs_dir.exists():
        for js in sorted(kubejs_dir.rglob("*.js")):
            text = js.read_text(encoding="utf-8", errors="replace")
            rel = js.relative_to(pack_dir).as_posix()
            is_hidden = "hidden_" in js.name
            for ln, line in enumerate(text.splitlines(), 1):
                if not any(tok in line for tok in ("remove", "hide", "output:", "input:")):
                    continue
                for iid in used_non_skuf:
                    if f"'{iid}'" in line or f'"{iid}"' in line:
                        if is_hidden:
                            hidden_hits.append((f"{rel}:{ln}", iid, line.strip()[:120]))
                        elif "remove" in line and not re.search(r"\bremoveLoot\s*\(", line):
                            removals_hits.append((f"{rel}:{ln}", iid, line.strip()[:120]))

    out.append(f"- KubeJS `remove` hits on Skuf recipe ingredients: **{len(removals_hits)}**")
    out.append(f"- KubeJS `hidden_*` hits on Skuf recipe ingredients: **{len(hidden_hits)}**")
    if removals_hits:
        out += ["", "### KubeJS Removals Touching Skuf Ingredients", "| File:Line | Ingredient | Line |", "|---|---|---|"]
        for loc, iid, line in removals_hits[:40]:
            out.append(f"| `{loc}` | `{iid}` | `{line}` |")
    if hidden_hits:
        out += ["", "### KubeJS Hidden Items Touching Skuf Ingredients", "| File:Line | Ingredient | Line |", "|---|---|---|"]
        for loc, iid, line in hidden_hits[:30]:
            out.append(f"| `{loc}` | `{iid}` | `{line}` |")

    # FTB Quests merge & ID collision check
    pack_qdir = pack_dir / "config" / "ftbquests" / "quests"
    pack_chapters = pack_qdir / "chapters"
    addon = {p.name: load_snbt(p) for p in addon_chapters_dir.glob("*.snbt")}
    installed, outdated, filename_collisions = set(), [], []

    pack_id_collisions = []
    if pack_chapters.exists():
        for p in sorted(pack_chapters.glob("*.snbt")):
            try:
                data = load_snbt(p)
            except Exception as exc:
                pack_id_collisions.append((p.name, f"PARSE_ERROR: {exc}"))
                continue
            # A deployed copy of our own chapter is not a second, conflicting chapter.
            expected = addon.get(p.name)
            if expected:
                if data.get("id") == expected["id"] and data.get("group") == expected["group"]:
                    installed.add(p.name)
                    if data != expected:
                        outdated.append(p.name)
                    continue
                filename_collisions.append(p.name)
            if data.get("id") in skuf_quest_ids:
                pack_id_collisions.append((p.name, f"chapter id {data.get('id')}"))
            for q in data.get("quests", []):
                if q.get("id") in skuf_quest_ids:
                    pack_id_collisions.append((p.name, f"quest id {q.get('id')}"))
                for t in q.get("tasks", []):
                    if t.get("id") in skuf_quest_ids:
                        pack_id_collisions.append((p.name, f"task id {t.get('id')}"))
                for reward in q.get("rewards", []):
                    if reward.get("id") in skuf_quest_ids:
                        pack_id_collisions.append((p.name, f"reward id {reward['id']}"))

    groups_path = pack_qdir / "chapter_groups.snbt"
    groups = load_snbt(groups_path).get("chapter_groups", []) if groups_path.exists() else []
    missing_groups = {ch["group"] for ch in addon.values()} - {group["id"] for group in groups}
    out.append(f"- Installed Skuf chapters: **{len(installed)}/{len(addon)}**")
    out.append(f"- Missing chapter groups: **{sorted(missing_groups) or 'NONE'}**")
    out.append(f"- Missing chapters: **{sorted(addon.keys() - installed) or 'NONE'}**")
    out.append(f"- Outdated or modified Skuf chapters: **{outdated or 'NONE'}**")
    out.append(f"- FTB Quests filename collisions: **{filename_collisions or 'NONE'}**")
    out.append(f"- FTB Quests 64-bit ID collisions with pack: **{len(pack_id_collisions)}**")
    for fn, msg in pack_id_collisions[:20]:
        out.append(f"  - `{fn}`: {msg}")

    # Mod version skew check (ftb-quests / ftb-library / gtceu / emi)
    mods_dir = pack_dir / "mods"
    if mods_dir.exists():
        key_mods = [p.name for p in sorted(mods_dir.glob("*.jar")) if any(k in p.name.lower() for k in ("ftb-quests", "ftb-library", "gtceu", "skufaddon", "emi", "jei"))]
        out += ["", "### Key Mod Jars in Community Pack", *[f"- `{m}`" for m in key_mods]]
    return out


def check_guide_parity(quests_dir: Path) -> list[str]:
    out = ["## 5. 4-Way Guide & Doc Parity"]
    guide_path = REPO_ROOT / "observer-service" / "knowledge" / "game_guide.json"
    skufopedia = REPO_ROOT / "docs" / "skufopedia.html"
    audit_md = REPO_ROOT / "quests" / "recipe-audit.md"

    quest_count = 0
    chapter_counts: dict[str, int] = {}
    for p in sorted(quests_dir.glob("*.snbt")):
        d = load_snbt(p)
        chapter_counts[p.stem] = len(d.get("quests", []))
        quest_count += len(d.get("quests", []))
    out.append(f"- Live SNBT quest count: **{quest_count}** across **{len(chapter_counts)}** chapters")

    if guide_path.exists():
        gg = json.loads(guide_path.read_text(encoding="utf-8"))
        gg_quests = len(gg.get("quests", []))
        gg_chapters = {c["filename"]: c["quest_count"] for c in gg.get("chapters", [])}
        status = "PASS" if gg_quests == quest_count and gg_chapters == chapter_counts else "DRIFT"
        out.append(f"- `game_guide.json`: **{gg_quests}** quests — **{status}**")
        if gg_chapters != chapter_counts:
            out.append(f"  - SNBT: `{chapter_counts}`")
            out.append(f"  - guide: `{gg_chapters}`")

    if audit_md.exists():
        txt = audit_md.read_text(encoding="utf-8")
        missing_batches = [b.id for b in BATCHES if str(b.required) not in txt]
        out.append(f"- `quests/recipe-audit.md` missing construction counts: **{missing_batches or 'NONE'}**")

    if skufopedia.exists():
        txt = skufopedia.read_text(encoding="utf-8")
        missing_batches = [b.id for b in BATCHES if str(b.required) not in txt]
        stale_season = [pat for pat in ("главы LuV–UHV скрыты", "Сезон 1 = Steam → IV") if pat in txt]
        out.append(f"- `docs/skufopedia.html` missing construction counts: **{missing_batches or 'NONE'}**")
        out.append(f"- `docs/skufopedia.html` stale Season-1 phrasing: **{stale_season or 'NONE'}**")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dump-dir", type=Path, required=True)
    ap.add_argument("--pack-dir", type=Path, default=DEFAULT_PACK)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    recipes = json.loads((args.dump_dir / "recipes.json").read_text(encoding="utf-8"))
    conflicts = json.loads((args.dump_dir / "gt_conflicts.json").read_text(encoding="utf-8"))
    quests_dir = REPO_ROOT / "quests" / "config" / "ftbquests" / "quests" / "chapters"

    # Filter gt_conflicts.json to Skuf-touching recipes (and summarize global counts)
    def filt_skuf(items: list[dict[str, Any]], key: str = "id") -> list[dict[str, Any]]:
        return [x for x in items if "skuf" in str(x.get(key, "")).lower() or any(
            x.get(key) == r["id"] and touches_skuf(r) for r in recipes[:0]
        )]

    skuf_ids = {r["id"] for r in recipes if touches_skuf(r)}
    sk_slot = [x for x in conflicts.get("slot_overflows", []) if x.get("id") in skuf_ids]
    sk_not_idx = [x for x in conflicts.get("not_indexed", []) if x.get("id") in skuf_ids]
    sk_empty = [x for x in conflicts.get("empty_ingredients", []) if x.get("id") in skuf_ids]
    sk_dur = [x for x in conflicts.get("non_positive_duration", []) if x.get("id") in skuf_ids]
    sk_shadow = [x for x in conflicts.get("lookup_shadowing", []) if x.get("recipe") in skuf_ids or x.get("shadowed_by") in skuf_ids]

    static_conflicts = check_static_pairwise_conflicts(recipes)
    bad_amps = check_amp_escaping(quests_dir)
    overlaps, bad_ids, id_adv_issues, skuf_quest_ids = check_quest_layout_and_ids(quests_dir)

    lines = [
        "# Audit 3 — GTCEu Conflicts, FTB Quests QA, Community Pack & Guide Parity",
        "",
        f"- Dump dir: `{args.dump_dir}`",
        f"- Global GT conflicts: slot_overflows={len(conflicts.get('slot_overflows', []))}, not_indexed={len(conflicts.get('not_indexed', []))}, empty_ingredients={len(conflicts.get('empty_ingredients', []))}, non_pos_dur={len(conflicts.get('non_positive_duration', []))}, lookup_shadowing={len(conflicts.get('lookup_shadowing', []))}",
        f"- **Skuf-touching GT conflicts:** slot_overflows=**{len(sk_slot)}**, not_indexed=**{len(sk_not_idx)}**, empty_ingredients=**{len(sk_empty)}**, non_pos_dur=**{len(sk_dur)}**, lookup_shadowing=**{len(sk_shadow)}**",
        f"- Static pairwise Skuf conflicts: **{len(static_conflicts)}**",
        f"- FTB Quests unescaped `&`: **{len(bad_amps)}** | 2D overlaps: **{len(overlaps)}** | Bad IDs: **{len(bad_ids)}** | Dup IDs / Adv issues: **{len(id_adv_issues)}**",
        "",
        "## 1. Runtime GTCEu Lookup Conflicts (Skuf-Touching)",
    ]
    if not (sk_slot or sk_not_idx or sk_empty or sk_dur or sk_shadow):
        lines.append("PASS — 0 runtime GTCEu slot overflows, unindexed, empty ingredients, non-positive durations, or lookup shadowing on Skuf recipes.")
    else:
        for label, lst in (("slot_overflows", sk_slot), ("not_indexed", sk_not_idx), ("empty_ingredients", sk_empty), ("non_positive_duration", sk_dur), ("lookup_shadowing", sk_shadow)):
            if lst:
                lines.append(f"\n### {label} ({len(lst)})")
                for item in lst[:50]:
                    lines.append(f"- `{json.dumps(item, ensure_ascii=False)}`")

    lines += ["", "## 2. Static Pairwise Recipe Conflicts (Skuf-Touching)"]
    if not static_conflicts:
        lines.append("PASS — 0 static exact/subset circuit-shadow collisions.")
    else:
        lines.append("| Recipe Type | Recipe A | Recipe B | Issue |")
        lines.append("|---|---|---|---|")
        for rtype, a, b, issue in static_conflicts:
            lines.append(f"| `{rtype}` | `{a}` | `{b}` | {issue} |")

    lines += ["", "## 3. FTB Quests Static & 2D Layout QA"]
    lines.append(f"- Unescaped `&`: **{len(bad_amps)}**")
    for fn, loc, val in bad_amps[:30]:
        lines.append(f"  - `{fn}` / {loc}: `{val}`")
    lines.append(f"- Bad hex IDs: **{len(bad_ids)}**")
    for row in bad_ids:
        lines.append(f"  - `{row}`")
    lines.append(f"- Duplicate IDs & Advancement issues: **{len(id_adv_issues)}**")
    for row in id_adv_issues:
        lines.append(f"  - `{row}`")
    lines.append(f"- 2D node overlaps: **{len(overlaps)}**")
    if overlaps:
        lines += ["| Chapter | Quest A | Quest B | Dist | Min Safe |", "|---|---|---|---:|---:|"]
        for fn, a, b, dist, md in overlaps:
            lines.append(f"| `{fn}` | {a} | {b} | {dist} | {md} |")

    lines += [""] + scan_community_pack(args.pack_dir, recipes, skuf_quest_ids, quests_dir)
    lines += [""] + check_guide_parity(quests_dir)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {args.out}: sk_conflicts={len(sk_slot)+len(sk_not_idx)+len(sk_empty)+len(sk_dur)+len(sk_shadow)}, static={len(static_conflicts)}, bad_amps={len(bad_amps)}, overlaps={len(overlaps)}")


if __name__ == "__main__":
    main()
