#!/usr/bin/env python3
"""Layer 2 audit: HiGHS LP closed-loop duplication detector, recycling arbitrage,
tier-skip check, and Steam->IV / LuV->UHV BOM + EU + wall-clock pacing calculator.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
from scipy.optimize import linprog

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
from construction import BATCHES  # noqa: E402

SKUF_NS = "skufaddon:"
TIER_NAMES = ["ULV", "LV", "MV", "HV", "EV", "IV", "LuV", "ZPM", "UV", "UHV"]
TIER_VA = [7, 30, 120, 480, 1920, 7680, 30720, 122880, 491520, 1966080]
TIER_V = [8, 32, 128, 512, 2048, 8192, 32768, 131072, 524288, 2097152]
STANDARD_EUTS = set(TIER_VA) | set(TIER_V)
AUTO_GEN_PREFIXES = (
    "macerate_", "extract_", "solidify_", "arc_", "package_", "unpackage_",
    "hammer_", "cut_", "mill_", "cover_", "strip_", "extrude_",
)


def is_auto_generated(recipe_id: str) -> bool:
    path = recipe_id.split("/", 1)[-1]
    return path.startswith(AUTO_GEN_PREFIXES)

# Skip non-physical / info-only categories from LP stoichiometry.
INFO_ONLY_TYPES = {"gtceu:sauna_egora"}
# Exclude self-contained fluid recycling or ore-processing ambiguity from strict dupe?
# No: keep ALL indexed recipes touching skuf items (+ 1-hop GT recycling) and report honestly!
RECYCLE_TYPES = {
    "gtceu:macerator",
    "gtceu:centrifuge",
    "gtceu:arc_furnace",
    "gtceu:extractor",
    "gtceu:electrolyzer",
    "gtceu:fluid_solidifier",
    "gtceu:alloy_smelter",
    "gtceu:chemical_reactor",
    "gtceu:large_chemical_reactor",
    "gtceu:assembler",
    "gtceu:circuit_assembler",
    "gtceu:autoclave",
    "gtceu:mixer",
    "gtceu:bender",
    "gtceu:wiremill",
    "gtceu:lathe",
    "gtceu:compressor",
    "gtceu:cutter",
    "gtceu:smelter",
    "gtceu:distillery",
    "gtceu:chemical_bath",
    "minecraft:crafting",
    "minecraft:smelting",
    "minecraft:blasting",
}


def voltage_to_tier(eu_t: int) -> int:
    if eu_t <= 0:
        return 0
    for i, va in enumerate(TIER_VA):
        if eu_t <= va:
            return i
    return len(TIER_NAMES) - 1


def is_skuf(rid: str) -> bool:
    return rid.startswith(SKUF_NS)


def touches_skuf(r: dict[str, Any]) -> bool:
    for grp in ("inputs_item", "outputs_item", "inputs_fluid", "outputs_fluid"):
        for c in r.get(grp, []):
            for a in c.get("alternatives", []):
                if is_skuf(a):
                    return True
    return False


def primary_id(alts: list[str]) -> str | None:
    if not alts:
        return None
    # Prefer skufaddon:* if present, else canonical first sorted alternative.
    skuf = [a for a in alts if is_skuf(a)]
    return sorted(skuf)[0] if skuf else sorted(alts)[0]


def expected_qty(c: dict[str, Any], is_fluid: bool) -> float:
    base = float(c.get("amount", 0) if is_fluid else c.get("count", 1))
    chance = float(c.get("chance", 1))
    max_chance = float(c.get("maxChance", 1))
    if max_chance <= 0:
        return base
    return base * (chance / max_chance)


def recipe_net_vector(r: dict[str, Any]) -> dict[str, float]:
    """Net item/fluid delta (outputs - inputs) for one recipe execution."""
    delta: dict[str, float] = defaultdict(float)
    for c in r.get("inputs_item", []):
        if c.get("isCircuit"):
            continue
        pid = primary_id(c.get("alternatives", []))
        if not pid:
            continue
        # Non-consumed (chance == 0) items don't consume stock
        qty = expected_qty(c, False)
        if qty > 0:
            delta[pid] -= qty
    for c in r.get("outputs_item", []):
        pid = primary_id(c.get("alternatives", []))
        if not pid:
            continue
        qty = expected_qty(c, False)
        if qty > 0:
            delta[pid] += qty
    for c in r.get("inputs_fluid", []):
        pid = primary_id(c.get("alternatives", []))
        if not pid:
            continue
        qty = expected_qty(c, True)
        if qty > 0:
            delta[f"fluid:{pid}"] -= qty
    for c in r.get("outputs_fluid", []):
        pid = primary_id(c.get("alternatives", []))
        if not pid:
            continue
        qty = expected_qty(c, True)
        if qty > 0:
            delta[f"fluid:{pid}"] += qty
    return {k: v for k, v in delta.items() if abs(v) > 1e-12}


def build_lp_universe(recipes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # Keep all indexed Skuf-touching recipes + 1-hop GT material conversion for Skuf intermediates
    skuf_recipes = []
    neighbor_mats: set[str] = set()
    for r in recipes:
        if r["recipeType"] in INFO_ONLY_TYPES:
            continue
        if r["kind"] == "gtceu" and not r.get("indexed_in_db", False):
            continue
        if touches_skuf(r):
            skuf_recipes.append(r)
            for grp, pref in (("inputs_item", ""), ("outputs_item", ""), ("inputs_fluid", "fluid:"), ("outputs_fluid", "fluid:")):
                for c in r.get(grp, []):
                    if c.get("isCircuit"):
                        continue
                    pid = primary_id(c.get("alternatives", []))
                    if pid and not is_skuf(pid):
                        neighbor_mats.add(pref + pid)

    seen = {r["id"] for r in skuf_recipes}
    universe = list(skuf_recipes)
    # 1-hop GT/vanilla recipes where both input and output are in neighbor_mats (catches ingot<->nugget<->block<->dust loops)
    for r in recipes:
        if r["id"] in seen or r["recipeType"] not in RECYCLE_TYPES:
            continue
        if r["kind"] == "gtceu" and not r.get("indexed_in_db", False):
            continue
        vec = recipe_net_vector(r)
        if not vec:
            continue
        # Only include compact conversions between already-touched materials
        if all(k in neighbor_mats for k in vec.keys()) and len(vec) <= 6:
            universe.append(r)
            seen.add(r["id"])
    return universe


def solve_dupe_loops(
    universe: list[dict[str, Any]],
    *,
    skuf_only_obj: bool,
    free_resources: set[str],
    max_loops: int = 12,
) -> list[dict[str, Any]]:
    deltas = [recipe_net_vector(r) for r in universe]
    # Keep only recipes with non-empty deltas
    pairs = [(r, d) for r, d in zip(universe, deltas, strict=True) if d]
    all_keys = sorted({k for _, d in pairs for k in d.keys() if k not in free_resources})
    key_idx = {k: i for i, k in enumerate(all_keys)}
    m = len(all_keys)
    n = len(pairs)
    if m == 0 or n == 0:
        return []

    A = np.zeros((m, n), dtype=np.float64)
    for j, (_, d) in enumerate(pairs):
        for k, v in d.items():
            if k in key_idx:
                A[key_idx[k], j] = v

    obj_weights = np.zeros(m, dtype=np.float64)
    for k, i in key_idx.items():
        if skuf_only_obj:
            if k.startswith(SKUF_NS) or k.startswith("fluid:" + SKUF_NS):
                obj_weights[i] = 1.0 if not k.startswith("fluid:") else 0.001
        else:
            obj_weights[i] = 1.0 if not k.startswith("fluid:") else 0.001

    # Maximize obj_weights^T @ (A @ x)  <=> minimize -(obj_weights^T @ A) @ x
    c = -(obj_weights @ A)
    A_ub = -A  # A @ x >= 0  <=>  -A @ x <= 0
    b_ub = np.zeros(m, dtype=np.float64)
    A_eq = np.ones((1, n), dtype=np.float64)
    b_eq = np.array([1.0], dtype=np.float64)

    banned: set[int] = set()
    found: list[dict[str, Any]] = []
    for _ in range(max_loops):
        bounds = [(0.0, 0.0) if j in banned else (0.0, 1.0) for j in range(n)]
        res = linprog(c, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=b_eq, bounds=bounds, method="highs")
        if not res.success or -res.fun <= 1e-6:
            break
        x = res.x
        active = [(j, float(x[j])) for j in range(n) if x[j] > 1e-6]
        net = A @ x
        gained = [(all_keys[i], float(net[i])) for i in range(m) if net[i] > 1e-6]
        if not gained:
            break
        found.append({
            "objective": float(-res.fun),
            "recipes": [(pairs[j][0]["id"], pairs[j][0]["recipeType"], w) for j, w in sorted(active, key=lambda t: -t[1])],
            "net_gain": sorted(gained, key=lambda t: -t[1]),
        })
        # Suppress the highest-weight recipe in this loop to discover distinct loops
        top_j = max(active, key=lambda t: t[1])[0]
        banned.add(top_j)
    return found


def check_recycling_pairs(recipes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Direct 2-step check: craft A -> B, recycle B -> A (net positive return)."""
    skuf_rs = [r for r in recipes if touches_skuf(r) and (r["kind"] != "gtceu" or r.get("indexed_in_db", False))]
    deltas = [(r, recipe_net_vector(r)) for r in skuf_rs]
    by_prod: dict[str, list[tuple[dict[str, Any], dict[str, float]]]] = defaultdict(list)
    by_cons: dict[str, list[tuple[dict[str, Any], dict[str, float]]]] = defaultdict(list)
    for r, d in deltas:
        for k, v in d.items():
            if v > 0:
                by_prod[k].append((r, d))
            elif v < 0:
                by_cons[k].append((r, d))

    suspects = []
    seen = set()
    for mid, prod_list in by_prod.items():
        if mid.startswith("fluid:"):
            continue
        for r1, d1 in prod_list:
            q1 = d1[mid]
            for r2, d2 in by_cons.get(mid, []):
                if r1["id"] == r2["id"]:
                    continue
                if r2["recipeType"] not in ("gtceu:macerator", "gtceu:centrifuge", "gtceu:arc_furnace", "gtceu:extractor", "gtceu:electrolyzer"):
                    continue
                key = (r1["id"], r2["id"])
                if key in seen:
                    continue
                q2 = -d2[mid]
                # Combine q2 * r1 + q1 * r2 so `mid` cancels out
                comb: dict[str, float] = defaultdict(float)
                for k, v in d1.items():
                    comb[k] += v * q2
                for k, v in d2.items():
                    comb[k] += v * q1
                comb = {k: v for k, v in comb.items() if abs(v) > 1e-6}
                # Flag if no solid input is strictly negative (or primary Skuf material gains net > 0)
                pos_skuf = [(k, v) for k, v in comb.items() if v > 1e-6 and (is_skuf(k) or k.startswith("fluid:" + SKUF_NS))]
                neg_solids = [(k, v) for k, v in comb.items() if v < -1e-6 and not k.startswith("fluid:")]
                if pos_skuf and (not neg_solids or any(v > 0 and k.startswith("skufaddon:") for k, v in comb.items() if k in {x for x in d1 if d1[x] < 0})):
                    seen.add(key)
                    suspects.append({
                        "mid": mid,
                        "r1": r1["id"],
                        "r2": r2["id"],
                        "net": sorted(comb.items(), key=lambda t: -t[1])[:8],
                    })
    return suspects


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dump-dir", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    recipes = json.loads((args.dump_dir / "recipes.json").read_text(encoding="utf-8"))
    universe = build_lp_universe(recipes)

    strict_skuf = solve_dupe_loops(universe, skuf_only_obj=True, free_resources=set())
    strict_all = solve_dupe_loops(universe, skuf_only_obj=False, free_resources=set())
    water_air = {"fluid:minecraft:water", "fluid:gtceu:air", "fluid:gtceu:oxygen", "fluid:gtceu:nitrogen", "fluid:gtceu:steam"}
    with_free_fluids = solve_dupe_loops(universe, skuf_only_obj=True, free_resources=water_air)
    recycle_pairs = check_recycling_pairs(recipes)

    # Outlier Skuf recipes: split Skuf-authored vs GTCEu auto-generated material recipes
    skuf_gt = [r for r in recipes if r["kind"] == "gtceu" and touches_skuf(r)]
    outliers_authored = []
    outliers_autogen = []
    for r in skuf_gt:
        eu = int(r.get("eu_t", 0))
        dur = int(r.get("duration", 0))
        flags = []
        if dur < 10:
            flags.append(f"short({dur}t)")
        if dur > 2400:
            flags.append(f"long({dur}t)")
        if eu > 0 and eu not in STANDARD_EUTS:
            flags.append(f"non-VA/V({eu} EU/t)")
        if flags:
            row = (r["id"], r["recipeType"], eu, dur, ", ".join(flags))
            if is_auto_generated(r["id"]):
                outliers_autogen.append(row)
            else:
                outliers_authored.append(row)

    # Check ALL *_smoldering_pukan, *_casing, *_frame recycling recipes
    hull_recycle = []
    for r in skuf_gt:
        if r["recipeType"] not in ("gtceu:macerator", "gtceu:arc_furnace"):
            continue
        for c in r.get("inputs_item", []):
            for a in c.get("alternatives", []):
                if any(tok in a for tok in ("smoldering_pukan", "casing_", "pokhuit_frame", "_casing")):
                    outs = [(primary_id(o["alternatives"]), o["count"]) for o in r.get("outputs_item", []) if o["alternatives"]]
                    hull_recycle.append((r["id"], r["recipeType"], a, outs))

    # Construction batch BOM & pacing summary split into Steam->IV vs LuV->UHV
    tier_idx = {name: i for i, name in enumerate(TIER_NAMES)}
    batch_rows_early = []
    batch_rows_late = []
    bom_early: dict[str, float] = defaultdict(float)
    bom_late: dict[str, float] = defaultdict(float)
    for b in BATCHES:
        # Locate recipe by suffix
        matches = [r for r in skuf_gt if r["recipeType"] == "gtceu:assembler" and r["outputs_item"] and primary_id(r["outputs_item"][0]["alternatives"]) == f"skufaddon:{b.id}" and (r.get("circuit") or 0) == b.circuit]
        n_batches = (b.required + b.count - 1) // b.count
        target_bom = bom_early if tier_idx.get(b.assembler, 0) <= 5 else bom_late
        if matches:
            r = matches[0]
            eu_t = int(r["eu_t"])
            dur_s = r["duration"] / 20.0
            total_eu = eu_t * r["duration"] * n_batches
            total_s = dur_s * n_batches
            rec_id = r["id"]
            for c in r.get("inputs_item", []):
                if c.get("isCircuit"):
                    continue
                pid = primary_id(c.get("alternatives", []))
                if pid:
                    target_bom[pid] += float(c.get("count", 1)) * n_batches
            for c in r.get("inputs_fluid", []):
                pid = primary_id(c.get("alternatives", []))
                if pid:
                    target_bom[f"fluid:{pid}"] += float(c.get("amount", 0)) * n_batches
        else:
            eu_t = 0
            dur_s = float(b.seconds)
            total_eu = 0
            total_s = dur_s * n_batches
            rec_id = "NOT_FOUND"
        row = (b.id, b.assembler, b.required, b.count, n_batches, eu_t, dur_s, total_s, total_s / 4.0, total_eu, rec_id)
        if tier_idx.get(b.assembler, 0) <= 5:
            batch_rows_early.append(row)
        else:
            batch_rows_late.append(row)

    # Per-tier recipe count, total EU, duration stats (Steam->IV vs LuV->UHV)
    tier_stats: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for r in skuf_gt:
        if r["recipeType"] in INFO_ONLY_TYPES:
            continue
        tier_stats[voltage_to_tier(int(r.get("eu_t", 0)))].append(r)

    def fmt_loops(title: str, loops: list[dict[str, Any]]) -> list[str]:
        out = [f"## {title}"]
        if not loops:
            out.append("PASS — 0 duplication/arbitrage loops detected (HiGHS optimal objective ≤ 1e-6).")
            return out
        out.append(f"**FOUND {len(loops)} loop(s)!**")
        for idx, lp in enumerate(loops, 1):
            out.append(f"\n### Loop {idx} (obj = {lp['objective']:.6f})")
            out.append("Net gains: " + ", ".join(f"`{k}`: **+{v:.4f}**" for k, v in lp["net_gain"][:8]))
            out.append("| Weight | Recipe Type | Recipe ID |")
            out.append("|---:|---|---|")
            for rid, rtype, w in lp["recipes"][:15]:
                out.append(f"| {w:.5f} | `{rtype}` | `{rid}` |")
        return out

    lines = [
        "# Audit 2 — HiGHS LP Dupe Detector, Arbitrage & BOM/Pacing",
        "",
        f"- Dump dir: `{args.dump_dir}`",
        f"- LP recipe universe size: **{len(universe)}** (Skuf GTCEu recipes: **{len(skuf_gt)}**)",
        f"- Strict closed-loop Skuf dupes: **{len(strict_skuf)}**",
        f"- Strict closed-loop ANY-item dupes: **{len(strict_all)}**",
        f"- Free-fluid (water/air/O2/N2/steam) Skuf dupes: **{len(with_free_fluids)}**",
        f"- Direct 2-step craft→recycle suspects: **{len(recycle_pairs)}**",
        "",
    ]
    lines += fmt_loops("1. Strict Closed-Loop Duplication (Skuf Objective, No Free Inputs)", strict_skuf)
    lines += [""] + fmt_loops("2. Strict Closed-Loop Duplication (All-Item Objective, No Free Inputs)", strict_all)
    lines += [""] + fmt_loops("3. Free-Fluid Arbitrage (water/air/O2/N2/steam free)", with_free_fluids)

    lines += ["", "## 4. Direct 2-Step Craft → Recycle Suspects"]
    if not recycle_pairs:
        lines.append("PASS — no positive-return 2-step recycling pairs found.")
    else:
        lines.append("| Intermediate | Craft | Recycle | Net Vector (top) |")
        lines.append("|---|---|---|---|")
        for s in recycle_pairs:
            nv = ", ".join(f"`{k}`:{v:+.2f}" for k, v in s["net"])
            lines.append(f"| `{s['mid']}` | `{s['r1']}` | `{s['r2']}` | {nv} |")

    lines += ["", "## 5. Tier Curve Summary (Skuf GTCEu Recipes)"]
    lines.append("### Half 1: Steam (ULV) → IV")
    lines.append("| Tier | #Recipes | Sum EU/cycle | Avg Duration (s) | Max Duration (s) | Total Machine-Time (s) | Bottlenecks >900s |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|")
    for t in range(0, 6):
        rs = tier_stats.get(t, [])
        if not rs:
            lines.append(f"| `{TIER_NAMES[t]}` | 0 | 0 | 0 | 0 | 0 | 0 |")
            continue
        sum_eu = sum(int(r["eu_t"]) * int(r["duration"]) for r in rs)
        durs = [r["duration"] / 20.0 for r in rs]
        lines.append(f"| `{TIER_NAMES[t]}` | {len(rs)} | {sum_eu:,} | {sum(durs)/len(durs):.1f} | {max(durs):.1f} | {sum(durs):.1f} | {sum(1 for d in durs if d > 900)} |")

    lines += ["", "### Half 2: LuV → UHV"]
    lines.append("| Tier | #Recipes | Sum EU/cycle | Avg Duration (s) | Max Duration (s) | Total Machine-Time (s) | Bottlenecks >900s |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|")
    for t in range(6, 10):
        rs = tier_stats.get(t, [])
        if not rs:
            lines.append(f"| `{TIER_NAMES[t]}` | 0 | 0 | 0 | 0 | 0 | 0 |")
            continue
        sum_eu = sum(int(r["eu_t"]) * int(r["duration"]) for r in rs)
        durs = [r["duration"] / 20.0 for r in rs]
        lines.append(f"| `{TIER_NAMES[t]}` | {len(rs)} | {sum_eu:,} | {sum(durs)/len(durs):.1f} | {max(durs):.1f} | {sum(durs):.1f} | {sum(1 for d in durs if d > 900)} |")

    def fmt_batches(label: str, rows: list[tuple[Any, ...]]) -> list[str]:
        out = [f"### {label}"]
        out.append("| Block | Tier | Req | Yield | Batches | EU/t | s/batch | Total s (1x) | Total s (1-tier OC) | Total EU | Recipe |")
        out.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|")
        for r in rows:
            flag = " ⚠️" if r[7] > 900 else ""
            out.append(f"| `{r[0]}` | `{r[1]}` | {r[2]} | {r[3]} | {r[4]} | {r[5]:,} | {r[6]:.1f} | {r[7]:.1f}{flag} | {r[8]:.1f} | {r[9]:,} | `{r[10]}` |")
        return out

    lines += ["", "## 6. Multiblock Construction Batch Pacing (`scripts/construction.py`)"]
    lines += fmt_batches("Steam → IV Batches", batch_rows_early)
    lines += [f"- **Total Steam→IV batch EU:** {sum(r[9] for r in batch_rows_early):,} | **Total 1x time:** {sum(r[7] for r in batch_rows_early):.1f}s"]
    lines += [""] + fmt_batches("LuV → UHV Batches", batch_rows_late)
    lines += [f"- **Total LuV→UHV batch EU:** {sum(r[9] for r in batch_rows_late):,} | **Total 1x time:** {sum(r[7] for r in batch_rows_late):.1f}s"]

    lines += ["", "### Aggregated Construction BOM (Raw Batch Inputs)"]
    lines += ["#### Steam → IV (VP Casings)", "| Material | Qty |", "|---|---:|"]
    for k, v in sorted(bom_early.items()):
        lines.append(f"| `{k}` | {v:,.0f} |")
    lines += ["", "#### LuV → UHV (Collider + Tower + Factory + Gate)", "| Material | Qty |", "|---|---:|"]
    for k, v in sorted(bom_late.items()):
        lines.append(f"| `{k}` | {v:,.0f} |")

    lines += ["", f"## 7. Hull / Casing / Frame Recycling Audit ({len(hull_recycle)})"]
    if not hull_recycle:
        lines.append("PASS — no macerator/arc_furnace recycling on hulls/casings/frames.")
    else:
        lines += ["| Recipe ID | Type | Input | Outputs |", "|---|---|---|---|"]
        for rid, rtype, inp, outs in hull_recycle:
            lines.append(f"| `{rid}` | `{rtype}` | `{inp}` | `{outs}` |")

    lines += ["", f"## 8. Outlier Recipes (Skuf-Authored: {len(outliers_authored)}, Auto-Gen: {len(outliers_autogen)})"]
    if not outliers_authored:
        lines.append("PASS — 0 Skuf-authored GTCEu recipes outside duration [10t..2400t] or standard VA/V EU/t.")
    else:
        lines.append("### Skuf-Authored Outliers")
        lines.append("| Recipe ID | Type | EU/t | Duration (t) | Flags |")
        lines.append("|---|---|---:|---:|---|")
        for o in outliers_authored:
            lines.append(f"| `{o[0]}` | `{o[1]}` | {o[2]:,} | {o[3]} | {o[4]} |")
    if outliers_autogen:
        lines.append(f"\n### GTCEu Auto-Generated Outliers (showing first 25 of {len(outliers_autogen)})")
        lines.append("| Recipe ID | Type | EU/t | Duration (t) | Flags |")
        lines.append("|---|---|---:|---:|---|")
        for o in outliers_autogen[:25]:
            lines.append(f"| `{o[0]}` | `{o[1]}` | {o[2]:,} | {o[3]} | {o[4]} |")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {args.out}: strict_skuf={len(strict_skuf)}, strict_all={len(strict_all)}, free_fluid={len(with_free_fluids)}, recycle={len(recycle_pairs)}, authored_outliers={len(outliers_authored)}, autogen_outliers={len(outliers_autogen)}, hull_recycle={len(hull_recycle)}")


if __name__ == "__main__":
    main()
