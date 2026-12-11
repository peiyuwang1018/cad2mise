r"""From items to an assembly plan: order constraints as a partial order, steps, tools and explanations.

Order rules (i -> j means i goes in before j):

blocking   For a non-fastener item i, let D' be its candidate directions that the base does not block.
           Every item that blocks i in *all* directions of D' must come off before i can, so i -> j.
           (Wilson and Latombe's blocking idea, restricted to what can be decided pairwise.)
fastener   A fastener goes in after every part it touches: those are the parts it holds.
nut        A nut goes on after the screw it sits on.
support    A part that touches exactly one other non-fastener part, not the base, needs that part first.
tool       A screw goes in before any part that would sit inside the space its tool needs.

Constraints that are disjunctions ("remove A or B first") are not decided here; they show up as a
failed disassembly check and as a warning, and need a full planner (Assemble Them All, ASAP).
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import numpy as np

from .blocking import BlockingAnalyzer, candidate_directions, screw_axis, tool_blockers
from .semantics import Item, contact_pairs

SCHEMA = "cad2mise/assembly_plan"
VERSION = "0.1"


def _dir_label(d: np.ndarray) -> str:
    for k, name in enumerate("xyz"):
        if abs(abs(d[k]) - 1) < 1e-6:
            return ("+" if d[k] > 0 else "-") + name
    return "(" + ", ".join(f"{c:.2f}" for c in d) + ")"


def _texts(kind: str, a: Item, b: Item, extra: dict) -> dict:
    A, B = a.label, b.label
    if kind == "blocking":
        dirs = ", ".join(extra["directions"])
        return {"en": f"{A} goes in before {B}: once {B} is in place, it blocks {A} in every direction "
                      f"the base leaves open ({dirs}).",
                "zh": f"{A} 要在 {B} 之前装：{B} 装上后，会挡住 {A} 在基件之外剩下的所有拆出方向（{dirs}）。"}
    if kind == "fastener":
        return {"en": f"{B} goes in after {A}: it fastens {A}.",
                "zh": f"{B} 要在 {A} 之后装：它用来固定 {A}。"}
    if kind == "nut":
        return {"en": f"{B} goes on after {A}: it sits on that screw.",
                "zh": f"{B} 要在 {A} 之后装：它拧在这颗螺钉上。"}
    if kind == "support":
        return {"en": f"{B} goes in after {A}: {A} is the only part it rests on.",
                "zh": f"{B} 要在 {A} 之后装：{A} 是它唯一的支撑。"}
    if kind == "tool":
        tool = extra.get("tool") or "the tool"
        return {"en": f"{A} goes in before {B}: with {B} in place, {tool} can no longer reach {A}.",
                "zh": f"{A} 要在 {B} 之前装：{B} 装上后，{tool} 就够不到 {A} 了。"}
    return {"en": f"{A} before {B}.", "zh": f"{A} 在 {B} 之前。"}


def _transitive_reduction(n: int, edges: set[tuple[int, int]]) -> set[tuple[int, int]]:
    succ = {i: set() for i in range(n)}
    for a, b in edges:
        succ[a].add(b)

    def reach(a, skip):
        seen, stack = set(), [x for x in succ[a] if (a, x) != skip]
        while stack:
            x = stack.pop()
            if x not in seen:
                seen.add(x)
                stack.extend(succ[x])
        return seen

    return {(a, b) for a, b in edges if b not in reach(a, (a, b))}


def _cycles(n: int, edges: set[tuple[int, int]]) -> list[set[int]]:
    """Strongly connected components with more than one member (Tarjan)."""
    succ = {i: [] for i in range(n)}
    for a, b in edges:
        succ[a].append(b)
    index, low, on, stack, out, counter = {}, {}, set(), [], [], [0]

    def visit(v):
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        for w in succ[v]:
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = set()
            while True:
                w = stack.pop()
                on.discard(w)
                comp.add(w)
                if w == v:
                    break
            if len(comp) > 1:
                out.append(comp)

    import sys
    sys.setrecursionlimit(max(1000, 4 * n))
    for v in range(n):
        if v not in index:
            visit(v)
    return out


def _topo_order(n: int, edges: set[tuple[int, int]], key) -> list[int] | None:
    indeg = [0] * n
    succ = {i: [] for i in range(n)}
    for a, b in edges:
        indeg[b] += 1
        succ[a].append(b)
    ready = sorted([i for i in range(n) if indeg[i] == 0], key=key)
    out = []
    while ready:
        x = ready.pop(0)
        out.append(x)
        for y in succ[x]:
            indeg[y] -= 1
            if indeg[y] == 0:
                ready.append(y)
        ready.sort(key=key)
    return out if len(out) == n else None


def make_plan(items: list[Item], base: str | None = None, source: str | Path | None = None,
              contact_tol: float = 0.2, samples: int = 2000) -> dict:
    """Derive the order constraints, steps and explanations. The base defaults to the lowest part."""
    n = len(items)
    ids = [it.id for it in items]
    if base is None:  # the part standing lowest; among parts within 1 mm of the lowest, the largest
        nf = [k for k, it in enumerate(items) if it.kind != "fastener"]
        z0 = min(items[k].mesh.bounds[0][2] for k in nf)
        b = max((k for k in nf if items[k].mesh.bounds[0][2] < z0 + 1.0), key=lambda k: items[k].volume)
    else:
        matches = [k for k, i in enumerate(ids) if i == base or items[k].label == base]
        if not matches:
            raise ValueError(f"base {base!r} not found")
        b = matches[0]
    warnings: list[str] = []

    contacts = contact_pairs([it.mesh for it in items], contact_tol)
    touching = {k: set() for k in range(n)}
    for a, c in contacts:
        touching[a].add(c)
        touching[c].add(a)

    analyzer = BlockingAnalyzer([it.mesh for it in items], samples=samples)
    solid = [k for k in range(n) if items[k].kind != "fastener"]
    constraints: dict[tuple[int, int], dict] = {}

    def add(a, c, kind, **extra):
        if a == c or (a, c) in constraints:
            return
        constraints[(a, c)] = {"before": ids[a], "after": ids[c], "kind": kind, **extra,
                               "text": _texts(kind, items[a], items[c], extra)}

    free_dirs: dict[int, list[str]] = {}
    for i in solid:
        if i == b:
            continue
        dirs = candidate_directions(items[i].axes)
        open_dirs, blockers = [], []
        for d in dirs:
            bl = {j for j in solid if j != i and analyzer.blocked(i, j, d)}
            if b in bl:
                continue
            open_dirs.append(d)
            blockers.append(bl)
        free_dirs[i] = [_dir_label(d) for d, bl in zip(open_dirs, blockers) if not bl]
        if not open_dirs:
            warnings.append(f"{ids[i]}: the base blocks every candidate direction; it cannot be removed "
                            f"by a straight move. If it belongs to a bought unit, merge it with --unit.")
            continue
        must = set.intersection(*blockers)
        for j in sorted(must):
            add(i, j, "blocking", directions=[_dir_label(d) for d in open_dirs])

    for f, it in enumerate(items):
        if it.kind != "fastener":
            continue
        held = [c for c in touching[f] if items[c].kind != "fastener"]
        for c in held:
            add(c, f, "fastener")
        if it.fastener and it.fastener.type == "nut":
            for s in touching[f]:
                if items[s].kind == "fastener" and items[s].fastener and items[s].fastener.type == "screw":
                    add(s, f, "nut")
        if it.fastener and it.fastener.type == "screw":
            key = it.fastener.tool
            size = float(key.split()[2]) if key and key.startswith("hex key") else (it.fastener.thread or 3) * 0.5
            others = {k: analyzer.points[k] for k in solid if k not in held}
            for k in tool_blockers(it.mesh, it.axes, others, radius=0.6 * size + 0.3):
                add(f, k, "tool", tool=key)

    for i in solid:
        if i == b:
            continue
        rest = [c for c in touching[i] if items[c].kind != "fastener"]
        if len(rest) == 1 and rest[0] != b:
            add(rest[0], i, "support")
        if not rest:
            warnings.append(f"{ids[i]}: touches no other part except fasteners; check the contact tolerance.")

    edges = set(constraints)
    for k in range(n):  # the base goes first
        if k != b:
            edges.add((b, k))
    order_key = lambda k: (items[k].kind == "fastener", -items[k].volume)
    for comp in _cycles(n, edges):  # parts that each wait for the other: drop those constraints, report them
        names = ", ".join(items[k].label for k in sorted(comp))
        kinds = sorted({constraints[e]["kind"] for e in edges if e in constraints and e[0] in comp and e[1] in comp})
        warnings.append(f"cyclic constraints ({', '.join(kinds)}) among: {names}. These parts interlock: "
                        "they need a sub-assembly, a non-straight motion, or one of them is really a "
                        "fastener or a bought unit (--unit). Their mutual constraints were dropped.")
        for e in [e for e in edges if e[0] in comp and e[1] in comp]:
            edges.discard(e)
            constraints.pop(e, None)
    reduced = _transitive_reduction(n, edges)
    order = _topo_order(n, edges, order_key)

    # Steps: one per non-fastener item; fasteners join the step of their last predecessor.
    pos = {k: p for p, k in enumerate(order)}
    preds = {k: [a for a, c in edges if c == k] for k in range(n)}
    direct = {k: [a for a, c in reduced if c == k] for k in range(n)}
    steps, step_of = [], {}
    for k in order:
        if items[k].kind == "fastener":
            continue
        step_of[k] = len(steps)
        steps.append({"index": len(steps) + 1, "item": ids[k], "label": items[k].label, "fasteners": []})
    for k in order:
        if items[k].kind != "fastener":
            continue
        anchors = [a for a in preds[k] if a in step_of] or [b]
        s = step_of[max(anchors, key=lambda a: pos[a])]
        steps[s]["fasteners"].append(ids[k])
        step_of[k] = s
    natural = lambda x: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", x)]
    for st in steps:
        st["fasteners"].sort(key=natural)
        k = ids.index(st["item"])
        tools = sorted({items[ids.index(f)].fastener.tool for f in st["fasteners"]
                        if items[ids.index(f)].fastener and items[ids.index(f)].fastener.tool})
        st["tools"] = tools
        after = {step_of[a] + 1 for a in direct[k] if a in step_of and step_of[a] != step_of[k]}
        for f in st["fasteners"]:
            after |= {step_of[a] + 1 for a in direct[ids.index(f)] if a in step_of and step_of[a] != step_of[k]}
        st["after"] = sorted(after)
        groups: dict[str, int] = {}
        for f in st["fasteners"]:
            groups[items[ids.index(f)].label] = groups.get(items[ids.index(f)].label, 0) + 1
        fx_en = "; ".join(f"{c} × {lbl}" for lbl, c in groups.items())
        tool_en = f" ({', '.join(tools)})" if tools else ""
        if k == b:
            st["text"] = {"en": f"Place {st['label']} as the base" + (f", then fit {fx_en}{tool_en}." if groups else "."),
                          "zh": f"放好基件 {st['label']}" + (f"，再装 {fx_en}{tool_en}。" if groups else "。")}
        else:
            st["text"] = {"en": f"Fit {st['label']}" + (f", then fasten with {fx_en}{tool_en}." if groups else "."),
                          "zh": f"装上 {st['label']}" + (f"，再用 {fx_en} 固定{tool_en}。" if groups else "。")}

    # Check: the reversed order must be a sequence of straight removals. The first free direction found
    # is kept as the item's removal direction (the viewer flies the part in from that side).
    removal: dict[int, np.ndarray] = {}
    for f, it in enumerate(items):
        if it.kind == "fastener":
            removal[f] = screw_axis(it.mesh, it.axes)[0]
    remaining = [k for k in order if items[k].kind != "fastener"]
    for k in reversed(list(remaining)):
        remaining.remove(k)
        if k == b:
            continue
        dirs = candidate_directions(items[k].axes)
        free = [d for d in dirs if all(not analyzer.blocked(k, j, d) for j in remaining)]
        free.sort(key=lambda d: -d[2])  # people place parts from above when they can
        if free:
            removal[k] = free[0]
        else:
            warnings.append(f"{ids[k]}: no straight removal path in the planned order; the plan needs a "
                            f"disjunctive constraint or a sub-assembly (check with a full planner).")

    src = {}
    if source:
        p = Path(source)
        src = {"file": p.name, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
    return {
        "schema": SCHEMA, "version": VERSION, "units": "mm", "source": src, "base": ids[b],
        "items": [{
            "id": it.id, "label": it.label, "kind": it.kind, "parts": [p.id for p in it.parts],
            **({"fastener": it.fastener.to_dict()} if it.fastener else {}),
            **({"free_directions": free_dirs[k]} if k in free_dirs else {}),
            **({"removal_direction": [round(float(c), 4) for c in removal[k]]} if k in removal else {}),
            "touches": sorted(ids[c] for c in touching[k]),
        } for k, it in enumerate(items)],
        "constraints": [constraints[e] for e in sorted(constraints, key=lambda e: (pos[e[0]], pos[e[1]]))],
        "order": [[ids[a], ids[c]] for a, c in sorted(reduced, key=lambda e: (pos[e[0]], pos[e[1]]))],
        "steps": steps,
        "warnings": warnings,
    }
