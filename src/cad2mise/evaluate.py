"""Score a plan against a reference written by a person who has built the product.

    cad2mise-eval out/assembly_plan.json eval/gripper/reference.yaml

A reference lists *stages*: groups of items (shell patterns on item ids) and the stages each one must
follow. Several orders can satisfy it; the score only counts what is clearly wrong:

order violations   pairs (x, y) with x's stage before y's stage in the reference, but y placed
                   in an earlier step than x
floating steps     steps after which the fitted parts do not form one connected piece
directions         items whose removal direction differs from the reference by more than 15°
fasteners per step the largest number of fasteners fitted in one step
Items not named in any stage, and fasteners, are not scored for order.

A stage marked `last_only: true` constrains only whichever of its items is placed last: two plates
with bearing stacks between them can be assembled from either plate (a manual's "upside-down
assembly" is a convenience), but the stacks must be in before the second plate closes them.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import sys
from pathlib import Path

import numpy as np
import yaml


def load_plan(path: str | Path) -> dict:
    p = Path(path)
    if p.is_dir():
        p = p / "assembly_plan.json"
    return json.loads(p.read_text(encoding="utf-8"))


def _closure(stages: dict[str, dict]) -> dict[str, set[str]]:
    """For each stage, every stage that must come before it."""
    before: dict[str, set[str]] = {}

    def visit(s: str, trail: tuple = ()) -> set[str]:
        if s in before:
            return before[s]
        if s in trail:
            raise ValueError(f"reference stages form a cycle through {s}")
        out = set()
        for a in stages[s].get("after", []):
            out |= {a} | visit(a, trail + (s,))
        before[s] = out
        return out

    for s in stages:
        visit(s)
    return before


def evaluate(plan: dict, reference: dict) -> dict:
    items = {it["id"]: it for it in plan["items"]}
    step_of = {}
    for st in plan["steps"]:
        for x in [st["item"], *st.get("with", [])]:
            step_of[x] = st["index"]
        for f in st["fasteners"]:
            step_of[f] = st["index"]
    stages = {s["id"]: s for s in reference["stages"]}
    stage_of = {}
    for sid, s in stages.items():
        for pat in s["items"]:
            for iid in items:
                if fnmatch.fnmatch(iid, pat) and items[iid]["kind"] != "fastener":
                    stage_of[iid] = sid
    before = _closure(stages)

    # order
    pairs, violations = 0, []
    scored = [i for i in stage_of if i in step_of]
    last_step = {}
    for i in scored:
        last_step[stage_of[i]] = max(last_step.get(stage_of[i], 0), step_of[i])
    for x in scored:
        for y in scored:
            if stages[stage_of[y]].get("last_only") and step_of[y] < last_step[stage_of[y]]:
                continue        # not the member that closes the stage
            if stage_of[x] in before[stage_of[y]]:
                pairs += 1
                if step_of[y] < step_of[x]:
                    violations.append((x, y))
    # floating: after each step the fitted non-fastener items must be one connected piece
    solid = {i for i, it in items.items() if it["kind"] != "fastener"}
    touches = {i: set(it.get("touches", [])) for i, it in items.items()}
    floating = []
    fitted: set[str] = set()
    for st in sorted(plan["steps"], key=lambda s: s["index"]):
        fitted |= {st["item"], *st.get("with", []), *st["fasteners"]}
        parts = fitted & solid
        if len(parts) < 2:
            continue
        adj = {p: set() for p in parts}
        for p in parts:
            for q in touches[p]:
                if q in parts:
                    adj[p].add(q)
                elif q in fitted:  # a fitted fastener joins every fitted part it touches
                    for r in touches[q] & parts:
                        if r != p:
                            adj[p].add(r)
        seen, stack = set(), [next(iter(parts))]
        while stack:
            p = stack.pop()
            if p not in seen:
                seen.add(p)
                stack.extend(adj[p] - seen)
        if seen != parts:
            floating.append({"step": st["index"], "item": st["item"], "pieces": _count_pieces(parts, adj)})
    # directions
    checked, wrong = 0, []
    for sid, s in stages.items():
        if "removal" not in s:
            continue
        want = np.array(s["removal"], float)
        for iid, sg in stage_of.items():
            if sg != sid or "removal_direction" not in items[iid]:
                continue
            got = np.array(items[iid]["removal_direction"], float)
            checked += 1
            angle = float(np.degrees(np.arccos(np.clip(np.dot(want, got) / np.linalg.norm(want) / np.linalg.norm(got), -1, 1))))
            if angle > 15:
                wrong.append({"item": iid, "expected": s["removal"], "got": items[iid]["removal_direction"], "angle": round(angle, 1)})
    per_step = sorted(((len(st["fasteners"]), st["index"]) for st in plan["steps"]), reverse=True)
    return {
        "steps": len(plan["steps"]),
        "order": {"pairs": pairs, "violations": len(violations),
                  "rate": round(len(violations) / pairs, 3) if pairs else 0.0,
                  "examples": [{"before": a, "after": b} for a, b in violations[:12]]},
        "floating": {"count": len(floating), "steps": floating},
        "directions": {"checked": checked, "wrong": len(wrong), "items": wrong},
        "fasteners_per_step": {"max": per_step[0][0] if per_step else 0, "step": per_step[0][1] if per_step else None},
        "unscored": sorted(i for i in solid if i not in stage_of),
    }


def _count_pieces(parts: set[str], adj: dict[str, set[str]]) -> int:
    left, n = set(parts), 0
    while left:
        n += 1
        stack = [left.pop()]
        while stack:
            p = stack.pop()
            for q in adj[p]:
                if q in left:
                    left.discard(q)
                    stack.append(q)
    return n


def short(iid: str) -> str:
    return iid.split("/")[-1]


def report(r: dict) -> str:
    o, f, d = r["order"], r["floating"], r["directions"]
    lines = [f"steps                 {r['steps']}",
             f"order violations      {o['violations']} of {o['pairs']} pairs ({100 * o['rate']:.1f} %)",
             f"floating steps        {f['count']}" + (f"  (steps {', '.join(str(s['step']) for s in f['steps'])})" if f["count"] else ""),
             f"wrong directions      {d['wrong']} of {d['checked']} checked",
             f"fasteners in one step {r['fasteners_per_step']['max']} (step {r['fasteners_per_step']['step']})"]
    if o["examples"]:
        lines.append("examples of violations (should come first -> placed earlier):")
        lines += [f"  {short(e['before'])} -> {short(e['after'])}" for e in o["examples"]]
    if d["items"]:
        lines.append("wrong directions:")
        lines += [f"  {short(w['item'])}: expected {w['expected']}, got {w['got']} ({w['angle']}°)" for w in d["items"]]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="cad2mise-eval", description="Score a plan against a reference order.")
    ap.add_argument("plan", help="assembly_plan.json, or the folder that holds it")
    ap.add_argument("reference", help="reference YAML (stages)")
    ap.add_argument("--json", help="also write the full result to this file")
    args = ap.parse_args(argv)
    result = evaluate(load_plan(args.plan), yaml.safe_load(Path(args.reference).read_text(encoding="utf-8")))
    print(report(result))
    if args.json:
        Path(args.json).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
