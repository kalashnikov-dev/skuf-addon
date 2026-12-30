#!/usr/bin/env python3
"""Layer 1 audit: Steam->UHV forward reachability from scratch, quest DAG cycles,
reward-skip detection, multiblock ablation, and orphan/dead-branch classification.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import networkx as nx

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[1]
sys.path.insert(0, str(SCRIPT_DIR))
from snbt_util import load_snbt  # noqa: E402

SKUF_NS = "skufaddon:"
TIER_NAMES = ["ULV", "LV", "MV", "HV", "EV", "IV", "LuV", "ZPM", "UV", "UHV"]
TIER_VA = [8, 32, 128, 512, 2048, 8192, 32768, 131072, 524288, 2097152]

CHAPTER_ORDER = [
    ("steam", 0),
    ("lv", 1),
    ("mv", 2),
    ("hv", 3),
    ("sauna", 4),
    ("endgame", 5),
    ("luv", 6),
    ("zpm", 7),
    ("uv", 8),
    ("uhv", 9),
]
CHAPTER_TIER = dict(CHAPTER_ORDER)

# Raw world-obtainable SkufOres materials (never seed crafted items/fluids!).
RAW_ORE_SEEDS = {
    "skufaddon:skufit_ore",
    "skufaddon:deepslate_skufit_ore",
    "skufaddon:raw_skufit",
    "skufaddon:raw_skufit_block",
    "skufaddon:pokhuit_ore",
    "skufaddon:deepslate_pokhuit_ore",
    "skufaddon:raw_pokhuit",
    "skufaddon:raw_pokhuit_block",
    "skufaddon:chelyabinsk_shale_ore",
    "skufaddon:deepslate_chelyabinsk_shale_ore",
    "skufaddon:raw_chelyabinsk_shale",
    "skufaddon:raw_chelyabinsk_shale_block",
}

# Multiblock controller + required structural blocks for each custom recipe type.
MULTIBLOCK_REQS: dict[str, list[str]] = {
    "gtceu:skufization": ["skufaddon:skufizator"],
    "gtceu:razbor_geympleya": ["skufaddon:razbor_geympleya", "skufaddon:block_broken_monitor"],
    "gtceu:chelyabinsk_proval": ["skufaddon:chelyabinsk_proval", "skufaddon:casing_proval_concrete"],
    "gtceu:sauna_egora": ["skufaddon:sauna_egora"],
    "gtceu:memetic_collision": [
        "skufaddon:memetic_collider",
        "skufaddon:collision_casing",
        "skufaddon:ugar_focus_module",
    ],
    "gtceu:silence_field": [
        "skufaddon:singular_vtykatel",
        "skufaddon:silence_casing",
        "skufaddon:silence_lattice",
        "skufaddon:silence_projector",
    ],
    "gtceu:correct_manufacturing": [
        "skufaddon:correct_things_factory",
        "skufaddon:factory_casing",
        "skufaddon:heart_conduit",
        "skufaddon:factory_truss",
        "skufaddon:casing_proval_concrete",
        "skufaddon:ural_heart_block",
    ],
    "gtceu:village_crossing": [
        "skufaddon:pgt_gate",
        "skufaddon:gate_section",
        "skufaddon:checkpoint_casing",
        "skufaddon:dusk_lantern",
    ],
}

# Singleblock custom recipe type -> machine prefix (LV omits prefix? No, Java uses lv_<name>).
SINGLEBLOCK_MACHINES: dict[str, str] = {
    "gtceu:normis_filtration": "normis_filtration_machine",
    "gtceu:cnc_machine": "cnc_machine",
    "gtceu:pot_distillery": "pot_distillery",
    "gtceu:vibe_stabilizer": "vibe_stabilizer",
}

# Special non-recipe mechanics producing Skuf items/fluids.
SPECIAL_PRODUCERS: list[dict[str, Any]] = [
    {
        "name": "SaunaEgoraLogic (warm_vibe_steam)",
        "tier_min": 4,
        "requires": ["skufaddon:sauna_egora"],
        "mb_type": "gtceu:sauna_egora",
        "outputs": ["fluid:skufaddon:warm_vibe_steam"],
    },
    {
        "name": "HiddenTiltDischarge (burnt_capacitor)",
        "tier_min": 1,
        "requires": ["skufaddon:capacitor"],
        "mb_type": None,
        "outputs": ["skufaddon:burnt_capacitor"],
    },
    {
        "name": "HiddenTiltDischarge (burnt_cable_debris)",
        "tier_min": 1,
        "requires": ["skufaddon:lv_normis_filtration_machine"],
        "mb_type": None,
        "outputs": ["skufaddon:burnt_cable_debris"],
    },
]

STEAM_MACHINE_TYPES = {
    "gtceu:macerator",
    "gtceu:alloy_smelter",
    "gtceu:forge_hammer",
    "gtceu:compressor",
    "gtceu:extractor",
    "gtceu:furnace",
}

# Advancements that can be mapped to a structural/gameplay prerequisite for reachability reporting.
ADVANCEMENT_PREREQS: dict[str, list[str]] = {
    "skufaddon:vp_commission": ["skufaddon:vashche_pohuy", "skufaddon:vp_relay", "skufaddon:vp_transmitter"],
    "skufaddon:first_collision": ["skufaddon:memetic_collider", "skufaddon:memetic_neutron_dust"],
    "skufaddon:tower_link": ["skufaddon:singular_vtykatel", "skufaddon:silence_projector"],
    "skufaddon:stable_minute": ["skufaddon:silence_imprint"],
    "skufaddon:factory_built": MULTIBLOCK_REQS["gtceu:correct_manufacturing"],
    "skufaddon:factory_cycle": ["skufaddon:correct_things_factory", "skufaddon:factory_truss"],
    "skufaddon:factory_seal": ["skufaddon:thieves_seal"],
    "skufaddon:factory_mass": ["skufaddon:pravilnaya_vesh", "skufaddon:correct_things_factory"],
    "skufaddon:gate_peace": ["skufaddon:pgt_gate", "skufaddon:end_stabilizer"],
    "skufaddon:gate_open": ["skufaddon:pgt_gate", "skufaddon:derevenskiy_pokoy_singularity", "fluid:skufaddon:village_silence"],
    "skufaddon:visit_pgt": ["skufaddon:pgt_gate", "skufaddon:derevenskiy_pokoy_singularity"],
    "skufaddon:sunset": ["skufaddon:pgt_gate", "skufaddon:derevenskiy_pokoy_singularity"],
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


def is_skuf_fluid_key(key: str) -> bool:
    return key.startswith("fluid:" + SKUF_NS)


def load_quests(chapters_dir: Path) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    quests: dict[str, dict[str, Any]] = {}
    chapter_map: dict[str, str] = {}
    for ch_name, _ in CHAPTER_ORDER:
        p = chapters_dir / f"{ch_name}.snbt"
        if not p.exists():
            continue
        data = load_snbt(p)
        chapter_map[data["id"]] = ch_name
        for q in data.get("quests", []):
            q["_chapter"] = ch_name
            q["_chapter_tier"] = CHAPTER_TIER[ch_name]
            quests[q["id"]] = q
    return quests, chapter_map


def recipe_can_run(
    r: dict[str, Any],
    tier: int,
    have: set[str],
    disabled_mb: str | None = None,
) -> bool:
    rtype = r["recipeType"]
    if disabled_mb is not None and rtype == disabled_mb:
        return False

    if r["kind"] == "gtceu":
        if not r.get("indexed_in_db", False):
            return False
        eu_t = int(r.get("eu_t", 0))
        req_tier = 0 if (rtype in STEAM_MACHINE_TYPES and eu_t <= 32) else voltage_to_tier(eu_t)
        if req_tier > tier:
            return False

        # Multiblock requirements
        if rtype in MULTIBLOCK_REQS:
            if not all(req in have for req in MULTIBLOCK_REQS[rtype]):
                return False
        # Custom singleblock machine requirements
        elif rtype in SINGLEBLOCK_MACHINES:
            mname = SINGLEBLOCK_MACHINES[rtype]
            # Any machine of this family with tier >= req_tier and <= current tier suffices
            ok = False
            for t in range(max(1, req_tier), tier + 1):
                tname = TIER_NAMES[t].lower()
                if f"skufaddon:{tname}_{mname}" in have:
                    ok = True
                    break
            if not ok:
                return False
        else:
            # Standard GTCEu machines: cap at UV (tier 8) to match LateGameBookGameTest
            if req_tier > 8:
                return False

    # Item inputs
    for inp in r.get("inputs_item", []):
        if inp.get("isCircuit"):
            continue
        alts = inp.get("alternatives", [])
        if not alts:
            return False
        # If any alternative is non-skuf, assume GT/vanilla supplies it at current tier.
        if any(not is_skuf(a) for a in alts):
            continue
        if not any(a in have for a in alts):
            return False

    # Fluid inputs
    for inp in r.get("inputs_fluid", []):
        alts = inp.get("alternatives", [])
        if not alts:
            return False
        if any(not is_skuf(a) for a in alts):
            continue
        if not any(f"fluid:{a}" in have for a in alts):
            return False

    return True


def task_keys(task: dict[str, Any]) -> list[str]:
    ttype = task.get("type")
    if ttype == "item":
        item = task.get("item")
        iid = item.get("id") if isinstance(item, dict) else item
        if not isinstance(iid, str):
            return []
        if iid == "itemfilters:tag":
            return []  # tag tasks satisfied externally
        if iid.startswith(SKUF_NS) and iid.endswith("_bucket"):
            fluid_id = iid[: -len("_bucket")]
            return [f"fluid:{fluid_id}"]
        return [iid]
    if ttype == "advancement":
        adv = task.get("advancement", "")
        return ADVANCEMENT_PREREQS.get(adv, [])
    return []


def run_reachability(
    recipes: list[dict[str, Any]],
    quests: dict[str, dict[str, Any]],
    *,
    grant_rewards: bool = False,
    disabled_mb: str | None = None,
    disable_vp: bool = False,
) -> tuple[set[str], dict[str, int], dict[str, str], set[str]]:
    # Filter only recipes that touch skufaddon (plus GT ore processing of raw skuf ores!)
    relevant = []
    for r in recipes:
        if r["kind"] == "gtceu" and not r.get("indexed_in_db", False):
            continue
        # Any recipe producing a skuf item/fluid is relevant
        produces_skuf = any(
            is_skuf(a)
            for grp in (r.get("outputs_item", []), r.get("outputs_fluid", []))
            for out in grp
            for a in out.get("alternatives", [])
        )
        if not produces_skuf:
            continue
        if disable_vp and any(
            tok in r["id"] for tok in ("vashche_pohuy", "vp_relay", "vp_transmitter", "vp_synchronizer")
        ):
            continue
        relevant.append(r)

    have: set[str] = set(RAW_ORE_SEEDS)
    earliest_tier: dict[str, int] = {k: 0 for k in RAW_ORE_SEEDS}
    first_source: dict[str, str] = {k: "worldgen:SkufOres" for k in RAW_ORE_SEEDS}
    completed_quests: set[str] = set()

    for tier in range(0, len(TIER_NAMES)):
        changed = True
        while changed:
            changed = False
            for r in relevant:
                if not recipe_can_run(r, tier, have, disabled_mb=disabled_mb):
                    continue
                for out in r.get("outputs_item", []):
                    for a in out.get("alternatives", []):
                        if is_skuf(a) and a not in have:
                            have.add(a)
                            earliest_tier[a] = tier
                            first_source[a] = r["id"]
                            changed = True
                for out in r.get("outputs_fluid", []):
                    for a in out.get("alternatives", []):
                        fk = f"fluid:{a}"
                        if is_skuf(a) and fk not in have:
                            have.add(fk)
                            earliest_tier[fk] = tier
                            first_source[fk] = r["id"]
                            changed = True
            for sp in SPECIAL_PRODUCERS:
                if tier < sp["tier_min"]:
                    continue
                if disabled_mb is not None and sp["mb_type"] == disabled_mb:
                    continue
                if all(req in have for req in sp["requires"]):
                    for out in sp["outputs"]:
                        if out not in have:
                            have.add(out)
                            earliest_tier[out] = tier
                            first_source[out] = f"special:{sp['name']}"
                            changed = True
            # Quest completion + optional rewards
            for qid, q in quests.items():
                if qid in completed_quests:
                    continue
                if q["_chapter_tier"] > tier and not grant_rewards:
                    continue
                deps = q.get("dependencies", [])
                if deps:
                    if q.get("min_required_dependencies", 0) > 0:
                        dep_ok = sum(1 for d in deps if d in completed_quests) >= q["min_required_dependencies"]
                    else:
                        dep_ok = all(d in completed_quests for d in deps)
                else:
                    dep_ok = True
                if not dep_ok:
                    continue
                tasks_ok = True
                for t in q.get("tasks", []):
                    reqs = task_keys(t)
                    if not all((not (is_skuf(x) or is_skuf_fluid_key(x))) or x in have for x in reqs):
                        tasks_ok = False
                        break
                if tasks_ok:
                    completed_quests.add(qid)
                    if grant_rewards:
                        for rew in q.get("rewards", []):
                            # Count a filled bucket as its fluid, exactly as for quest tasks.
                            if rew.get("type") != "item":
                                continue
                            for key in task_keys(rew):
                                if key in have or not (is_skuf(key) or is_skuf_fluid_key(key)):
                                    continue
                                have.add(key)
                                earliest_tier[key] = tier
                                first_source[key] = f"reward:{q['_chapter']}:{q.get('title', qid)}"
                                changed = True
    return have, earliest_tier, first_source, completed_quests


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dump-dir", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    recipes = json.loads((args.dump_dir / "recipes.json").read_text(encoding="utf-8"))
    regs = json.loads((args.dump_dir / "registries.json").read_text(encoding="utf-8"))
    chapters_dir = REPO_ROOT / "quests" / "config" / "ftbquests" / "quests" / "chapters"
    quests, _ = load_quests(chapters_dir)

    # 1. Quest DAG cycle / dangling check
    G = nx.DiGraph()
    dangling: list[tuple[str, str]] = []
    for qid, q in quests.items():
        G.add_node(qid, title=q.get("title", ""), chapter=q["_chapter"])
    for qid, q in quests.items():
        for dep in q.get("dependencies", []):
            if dep not in quests:
                dangling.append((qid, dep))
            else:
                G.add_edge(dep, qid)
    cycles = list(nx.simple_cycles(G))

    # 2. Baseline reachability (no rewards)
    have, earliest, first_src, done_q = run_reachability(recipes, quests, grant_rewards=False)
    # 3. With rewards
    have_rw, earliest_rw, first_src_rw, done_q_rw = run_reachability(recipes, quests, grant_rewards=True)

    reward_skips = []
    for k in sorted(have_rw):
        if k not in have:
            reward_skips.append((k, "UNREACHABLE_WITHOUT_REWARD", TIER_NAMES[earliest_rw[k]], first_src_rw[k]))
        elif earliest_rw[k] < earliest[k]:
            reward_skips.append((k, f"{TIER_NAMES[earliest[k]]} -> {TIER_NAMES[earliest_rw[k]]}", first_src[k], first_src_rw[k]))

    # 4. Multiblock ablation
    ablation = []
    for mb_type in list(MULTIBLOCK_REQS.keys()):
        h_mb, _, _, _ = run_reachability(recipes, quests, grant_rewards=False, disabled_mb=mb_type)
        has_gate = "skufaddon:pgt_gate" in h_mb
        has_pokoy = "skufaddon:derevenskiy_pokoy_singularity" in h_mb
        ablation.append((mb_type, has_gate, has_pokoy))
    h_novp, _, _, _ = run_reachability(recipes, quests, grant_rewards=False, disable_vp=True)
    ablation.append(("VP (optional)", "skufaddon:pgt_gate" in h_novp, "skufaddon:derevenskiy_pokoy_singularity" in h_novp))

    # 5. Unreachable quests & chapter-tier mismatches
    unreachable_quests = []
    for qid, q in quests.items():
        if qid not in done_q:
            missing = []
            for t in q.get("tasks", []):
                for x in task_keys(t):
                    if (is_skuf(x) or is_skuf_fluid_key(x)) and x not in have:
                        missing.append(x)
            unreachable_quests.append((q["_chapter"], qid, q.get("title", ""), sorted(set(missing))))

    tier_mismatches = []
    for _qid, q in quests.items():
        ct = q["_chapter_tier"]
        for t in q.get("tasks", []):
            for x in task_keys(t):
                if x in earliest and earliest[x] > ct:
                    tier_mismatches.append((q["_chapter"], TIER_NAMES[ct], q.get("title", ""), x, TIER_NAMES[earliest[x]], first_src.get(x, "")))

    # 6. Producers / consumers / orphans across all registered skuf items, blocks, source fluids
    producers: dict[str, list[str]] = defaultdict(list)
    consumers: dict[str, list[str]] = defaultdict(list)
    for r in recipes:
        for grp, is_fluid in ((r.get("outputs_item", []), False), (r.get("outputs_fluid", []), True)):
            for o in grp:
                for a in o.get("alternatives", []):
                    if is_skuf(a):
                        producers[f"fluid:{a}" if is_fluid else a].append(r["id"])
        for grp, is_fluid in ((r.get("inputs_item", []), False), (r.get("inputs_fluid", []), True)):
            for i in grp:
                if i.get("isCircuit"):
                    continue
                for a in i.get("alternatives", []):
                    if is_skuf(a):
                        consumers[f"fluid:{a}" if is_fluid else a].append(r["id"])

    quest_refs: set[str] = set()
    for q in quests.values():
        for t in q.get("tasks", []):
            quest_refs.update(task_keys(t))

    skuf_items = sorted(regs.get("skuf_items", []))
    skuf_fluids = sorted({f"fluid:{f['id']}" for f in regs.get("skuf_fluids", []) if f.get("isSource")})
    ignore_prefixes = ("skufaddon:iphone", "skufaddon:report", "skufaddon:phone")

    unreachable_items = []
    no_producer = []
    no_consumer = []
    for iid in skuf_items + skuf_fluids:
        if any(iid.startswith(p) for p in ignore_prefixes) or iid.endswith("_bucket"):
            continue
        if iid not in have and iid not in RAW_ORE_SEEDS:
            unreachable_items.append((iid, len(producers[iid]), len(consumers[iid]), iid in quest_refs))
        if len(producers[iid]) == 0 and iid not in RAW_ORE_SEEDS:
            # Skip ore/material variants auto-generated or special
            if not any(s in iid for s in ("_ore", "raw_", "flowing_")):
                no_producer.append((iid, len(consumers[iid]), iid in quest_refs))
        if len(consumers[iid]) == 0:
            no_consumer.append((iid, len(producers[iid]), iid in quest_refs))

    # Write report
    lines = [
        "# Audit 1 — Reachability Steam→UHV, Ablation, Reward-Skips & Orphans",
        "",
        f"- Dump dir: `{args.dump_dir}`",
        f"- Total recipes: **{len(recipes)}** | Quests parsed: **{len(quests)}**",
        f"- Quests reachable (NO rewards): **{len(done_q)} / {len(quests)}**",
        f"- Quests reachable (WITH rewards): **{len(done_q_rw)} / {len(quests)}**",
        f"- Quest DAG cycles: **{len(cycles)}** | Dangling dependencies: **{len(dangling)}**",
        f"- Skuf items reachable from scratch: **{sum(1 for k in have if not k.startswith('fluid:'))}** / {len(skuf_items)}",
        f"- Skuf source fluids reachable from scratch: **{sum(1 for k in have if k.startswith('fluid:'))}** / {len(skuf_fluids)}",
        "",
        "## 1. Quest DAG Cycles & Dangling Deps",
    ]
    if not cycles and not dangling:
        lines.append("PASS — 0 cycles, 0 dangling dependencies.")
    else:
        for c in cycles:
            lines.append(f"- CYCLE: `{c}`")
        for qid, dep in dangling:
            lines.append(f"- DANGLING: `{qid}` -> `{dep}`")

    lines += ["", "## 2. Unreachable Quests (No Rewards)"]
    if not unreachable_quests:
        lines.append("PASS — all 155 quests reachable from scratch without quest rewards.")
    else:
        lines.append("| Chapter | Quest ID | Title | Missing Skuf Keys |")
        lines.append("|---|---|---|---|")
        for ch, qid, title, miss in unreachable_quests:
            lines.append(f"| `{ch}` | `{qid}` | {title} | {', '.join(f'`{m}`' for m in miss) or 'dep/chapter blocked'} |")

    lines += ["", "## 3. Quest Chapter vs Earliest Reachable Tier Mismatches"]
    if not tier_mismatches:
        lines.append("PASS — no quest asks for an item/fluid only reachable at a higher voltage tier.")
    else:
        lines.append("| Chapter | Ch Tier | Quest | Item/Fluid | Earliest Tier | First Source |")
        lines.append("|---|---|---|---|---|---|")
        for row in tier_mismatches:
            lines.append(f"| `{row[0]}` | `{row[1]}` | {row[2]} | `{row[3]}` | `{row[4]}` | `{row[5]}` |")

    lines += ["", "## 4. Reward-Skip Detection"]
    if not reward_skips:
        lines.append("PASS — no quest reward unlocks a Skuf item/fluid earlier than crafting.")
    else:
        lines.append("| Item/Fluid | Shift | Craft Source | Reward Source |")
        lines.append("|---|---|---|---|")
        for row in reward_skips:
            lines.append(f"| `{row[0]}` | {row[1]} | `{row[2]}` | `{row[3]}` |")

    lines += ["", "## 5. Multiblock Ablation Check (pgt_gate & derevenskiy_pokoy_singularity)"]
    lines.append("| Disabled Multiblock | `pgt_gate` reachable? | `derevenskiy_pokoy` reachable? | Verdict |")
    lines.append("|---|---|---|---|")
    for mb, g, p in ablation:
        if "optional" in mb.lower():
            verdict = "PASS (optional)" if (g and p) else "FAIL (accidentally mandatory!)"
        else:
            verdict = "PASS (mandatory)" if (not g or not p) else "WARN (bypassable!)"
        lines.append(f"| `{mb}` | {g} | {p} | {verdict} |")

    lines += ["", f"## 6. Unreachable Skuf Items/Fluids ({len(unreachable_items)})"]
    lines.append("| ID | #Producers | #Consumers | In Quest? |")
    lines.append("|---|---:|---:|---|")
    for iid, np_, nc_, iq in unreachable_items:
        lines.append(f"| `{iid}` | {np_} | {nc_} | {iq} |")

    lines += ["", f"## 7. No-Producer Non-Ore Items/Fluids ({len(no_producer)})"]
    lines.append("| ID | #Consumers | In Quest? |")
    lines.append("|---|---:|---|")
    for iid, nc_, iq in no_producer:
        lines.append(f"| `{iid}` | {nc_} | {iq} |")

    lines += ["", f"## 8. Potential Orphans — No Recipe Consumer ({len(no_consumer)})"]
    lines.append("| ID | #Producers | In Quest? |")
    lines.append("|---|---:|---|")
    for iid, np_, iq in no_consumer[:120]:
        lines.append(f"| `{iid}` | {np_} | {iq} |")
    if len(no_consumer) > 120:
        lines.append(f"\n*(truncated, total {len(no_consumer)})*")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {args.out}: reachable_quests={len(done_q)}/{len(quests)}, unreachable_items={len(unreachable_items)}, reward_skips={len(reward_skips)}, cycles={len(cycles)}")


if __name__ == "__main__":
    main()
