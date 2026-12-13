r"""M3: plan an assembly forward, from the base part, one checked step at a time.

    cad2mise-plan FILE.step --config CFG -o OUT

At every step the planner lists what could go in next, checks each candidate with the M2 checker
(insert, connect, hold, tool, lookahead), drops those with an error, and takes the cheapest of the
rest. If nothing is left before the assembly is complete, it goes back one step and takes the next
candidate there.

Candidates
    single     a part (or bought unit) that touches what is already in place
    stack      parts strung on a screw whose other end is in place (bearings and shims on an idler
               bolt), put in together and held until the screw goes through
    shaft      a shaft (or a motor's output shaft) with the parts on it (bearings, pulleys), built on
               the bench and put in as one rigid piece
    housing    a housing with the bearings pressed into it. A rolling bearing is a press fit on one
               ring only, so it can ride in with its shaft or with its housing; both are offered,
               and so is the whole cartridge (shaft, bearings and housings)
    pin group  a part that turns on pins, put in together with the pins and the loose elements of
               those pin joints (needle cages, thrust washers), held by hand until the nuts are on.
               A link sandwiched between two needle cages touches nothing directly; only as a group
               is it connected.

Cost (lower is better; every term is written into the plan so it can be read and argued with)
    warning that waiting cures   +10  (a part that does not rest yet: later parts may hold it)
    warning that waiting keeps   +1   (insert, fastener, tool: blocking only grows as parts go in,
                                       so putting the step off cannot make it easier. Charging it in
                                       full would only push the step to the end, past the parts that
                                       make it worse)
    part not fixed after step    +3   (+6 if it does not even rest under gravity)
    work turned                  +4
    tool limited                 +0.5 per fastener (kept for the same reason)
    more than 10 fasteners       +1 per extra fastener
    touches the previous step    -3   (keep working where you are)
    same part as the previous    -3   (do the second connector right after the first)
    glued before the rest is in  +12  (glue and other processes that need curing or a clean surface go last)
    later fastener harder        +10 per fastener this step makes harder: tool access worse, or a nut
                                 that could come on along its bolt now has to be pushed in from the
                                 side. This is the cost of an order, so it weighs as a warning
    tied after the step          -1 per part that is fixed or moves as designed
    size                         -2 × volume / largest volume (bigger parts first)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

from .check import (SeqState, World, check_step, load_world, natural, plan_from_check, report, short,
                    summarise, _config)

SUNK = ("insert", "fastener", "tool")     # checks whose warnings only get worse with waiting
COST = {"warn": 10.0, "warn_sunk": 1.0, "loose": 3.0, "loose_unstable": 6.0, "turn": 4.0,
        "limited": 0.5, "many_fasteners": 1.0, "continuity": -3.0, "tied": -1.0, "size": -2.0,
        "repeat": -3.0, "glue_early": 12.0, "degrades_tool": 10.0}
MAX_BACKTRACK = 30


def _shaft_axis(w: World, k: int):
    """The long thin convex cylinder of a part (a shaft, or a motor's output shaft): (axis, point, r)."""
    best = None
    for p in w.items[k].parts:
        for c in p.cylinders:
            length = c.span[1] - c.span[0]
            if c.convex and c.radius <= 10.0 and length >= 4 * c.radius and (best is None or length > best[3]):
                best = (c.axis / np.linalg.norm(c.axis), c.point, c.radius, length)
    return best


def _coaxial(w: World, k: int, axis: np.ndarray, point: np.ndarray) -> bool:
    for p in w.items[k].parts:
        for c in p.cylinders:
            if abs(abs(float(c.axis @ axis)) - 1) < 1e-3:
                d = c.point - point
                if np.linalg.norm(d - (d @ axis) * axis) < 0.5:
                    return True
    return False


def _mounted_on(w: World, j: int, s: int) -> bool:
    """Does part j sit on a shaft surface of part s: a bore of j fitting a convex cylinder of s, on the
    same axis (a bearing's inner ring, a pulley's hub)?"""
    for ps in w.items[s].parts:
        for c in ps.cylinders:
            if not c.convex:
                continue
            for pj in w.items[j].parts:
                for h in pj.cylinders:
                    if h.convex or abs(h.radius - c.radius) > 0.2 or abs(abs(float(h.axis @ c.axis)) - 1) > 1e-3:
                        continue
                    d = h.point - c.point
                    if np.linalg.norm(d - (d @ c.axis) * c.axis) < 0.3:
                        return True
    return False


def _ring(w: World, b: int) -> bool:
    """A bearing-like ring: a bought part with a bore and an outer cylinder on the same axis."""
    if w.items[b].kind not in ("purchased", "unit"):
        return False
    cyl = [c for p in w.items[b].parts for c in p.cylinders]
    for o in cyl:
        if not o.convex:
            continue
        for i in cyl:
            if i.convex or i.radius >= o.radius - 0.5 or abs(abs(float(i.axis @ o.axis)) - 1) > 1e-3:
                continue
            d = i.point - o.point
            if np.linalg.norm(d - (d @ o.axis) * o.axis) < 0.3:
                return True
    return False


def housing_assemblies(w: World, remaining: set[int]) -> list[list[int]]:
    """A housing with the bearings whose outer rings sit in its bores. A rolling bearing is a press fit
    on one ring and a slip fit on the other: pressed onto its shaft it goes in with the shaft (a shaft
    assembly), pressed into its housing it goes in with the housing. Both are offered; the checker
    finds which one can be built."""
    out = []
    for h in sorted(remaining, key=lambda k: natural(w.ids[k])):
        if w.items[h].kind == "fastener" or h in w.belts or h in w.child_of:
            continue
        rings = [b for b in w.touch[h] if b in remaining and b not in w.child_of and _ring(w, b)
                 and w.items[b].volume < w.items[h].volume and _mounted_on(w, h, b)]
        if rings:
            out.append([h] + sorted(rings, key=lambda j: natural(w.ids[j])))
    return out


def shaft_assemblies(w: World, remaining: set[int]) -> list[list[int]]:
    """A shaft and the parts on it (bearings, pulleys, collars), to be built on the bench: a part with
    other parts mounted on its shaft surfaces, or a long thin part with coaxial parts on it."""
    out = []
    for s in sorted(remaining, key=lambda k: natural(w.ids[k])):
        if w.items[s].kind == "fastener" or s in w.belts or s in w.child_of:
            continue
        ax = _shaft_axis(w, s)
        near = [j for j in w.touch[s] if j in remaining and w.items[j].kind != "fastener" and j not in w.belts
                and j not in w.child_of]
        # on a long thin shaft, everything coaxial rides on it (bearings, pulleys, collars); on a
        # stubby part, only what fits its shaft surface and is smaller or a bearing: a housing is not
        # mounted on the bearing it holds
        on = [j for j in near if (ax is not None and _coaxial(w, j, ax[0], ax[1]))
              or (_mounted_on(w, j, s) and (w.items[j].volume < w.items[s].volume
                                             or any(p.solids >= 5 for p in w.items[j].parts)))]
        if on:
            out.append([s] + sorted(on, key=lambda j: natural(w.ids[j])))
    return out


def candidates(w: World, state: SeqState, remaining: set[int]) -> list[tuple[list[int], bool]]:
    """Groups of parts that could go in next (see the module docstring), each with a flag: True for a
    sub-assembly put in as one rigid piece, False for parts put in one after the other."""
    if not state.S:
        return [([w.base], False)]
    out: list[list[int]] = []
    seen: set[tuple] = set()
    solid_in = {j for j in state.S if w.items[j].kind != "fastener"}
    pressed = {j.a for j in w.rel["joints"] if j.type == "press"} | {j.b for j in w.rel["joints"] if j.type == "press"
                                                                     and w.role(j.b) in ("sleeve", "ring")}
    remaining = {k for k in remaining if k not in w.child_of}     # they come with their host
    for k in sorted(remaining, key=lambda k: natural(w.ids[k])):
        if any(j in solid_in for j in w.touch[k]):
            out.append(([k], False))
            seen.add((k,))
        # pin group: k turns on pins whose other side is already in place
        extra: list[int] = []
        for j in w.rel["joints"]:
            if j.type != "revolute" or k not in (j.a, j.b) or not j.elements:
                continue
            other = j.b if j.a == k else j.a
            if other not in state.S:
                continue
            # elements that are pressed into their seat go in on their own: pressing is a step of its own
            extra += [e for e in j.elements if e in remaining and w.items[e].kind != "fastener" and e not in extra
                      and e not in pressed]
        if extra:
            g = [k] + sorted(extra, key=lambda e: (w.role(e) == "pin", natural(w.ids[e])))
            if tuple(g) not in seen:
                out.append((g, False))
                seen.add(tuple(g))
    # stack group: parts strung on a screw whose other end is already in place (bearings and spacers
    # on an idler bolt), put in together and held until the screw goes through
    for f, chain in w.chains.items():
        if f in state.done_f or not chain or not any(c in state.S for c in chain):
            continue
        rest = [c for c in chain if c in remaining]
        if rest and all(c in remaining or c in state.S for c in chain) and tuple(rest) not in seen \
                and not (len(rest) == 1 and (rest[0],) in seen):
            out.append((rest, False))
            seen.add(tuple(rest))
            if len(rest) > 1 and not any(j not in rest and j not in w.belts and w.items[j].kind != "fastener"
                                         for m in rest for j in w.touch[m]):
                # parts that touch only each other (a sleeve inside an idler's bearing) may also be
                # built on the bench and put on as one
                out.append((rest, True))
    # shaft assembly: a shaft with what sits on it, built on the bench and put in as one piece
    shafts = shaft_assemblies(w, remaining)
    housings = housing_assemblies(w, remaining)
    groups = list(shafts) + list(housings)
    # the whole cartridge: a shaft assembly together with the housings its bearings sit in
    for g in shafts:
        hs = [hg for hg in housings if any(b in g for b in hg[1:]) and hg[0] not in g]
        if hs:
            groups.append(g + [m for hg in hs for m in hg if m not in g])
    # a belt hung on a pulley of the assembly on the bench, then put in with it (the loop round the
    # pulley inside a housing that the belt could not reach later)
    for g in list(groups):
        for b in w.belts:
            if b in remaining and any(p in g for p in w.belts[b]):
                groups.append(g + [b])
    for g in groups:
        if any(j in solid_in for m in g for j in w.touch[m]) and tuple(g) not in seen:
            out.append((g, True))
            seen.add(tuple(g))
    return out


def _product(w: World, k: int) -> str:
    return w.items[k].label


def cost(w: World, rec: dict, prev: list[int], vmax: float, remaining: set[int] | None = None) -> tuple[float, list[str]]:
    """Cost of a checked step and the terms that make it up (for the plan's explanation)."""
    st = rec["_stats"]
    terms: list[tuple[str, float]] = []
    held = False
    for m in rec["checks"]:
        for p in m.get("prefs", ()):       # preferences only: feasibility was decided before
            if st.get("rigid") and m["check"] == "hold":
                if held:
                    continue        # a sub-assembly built on the bench is one body: one hand holds it
                held = True
            terms.append((f"warning: {m['check']}", COST["warn_sunk"] if p["kind"] == "sunk" else COST["warn"]))
    loose = [k for k, s in st["status"].items() if s == "loose" and k != w.base]
    unstable = sum(1 for m in rec["checks"] if m["check"] == "hold" and m["level"] == "warn")
    if st.get("rigid") and loose:
        loose, unstable = loose[:1], min(unstable, 1)
    if loose:
        terms.append((f"{len(loose)} part(s) not fixed", COST["loose"] * len(loose) + (COST["loose_unstable"] - COST["loose"]) * unstable))
    if st["turned"]:
        terms.append(("work turned", COST["turn"]))
    lim = sum(1 for g in st["grades"] if g == "limited")
    if lim:
        terms.append((f"{lim} fastener(s) with limited tool access", COST["limited"] * lim))
    if st["fasteners"] > 10:
        terms.append((f"{st['fasteners']} fasteners", COST["many_fasteners"] * (st["fasteners"] - 10)))
    group = [k for k in st["status"]]
    if prev and any(j in prev for g in group for j in w.touch[g]):
        terms.append(("touches the previous step", COST["continuity"]))
    if st.get("degraded"):
        terms.append((f"makes {len(st['degraded'])} later fastener(s) harder to reach", COST["degrades_tool"] * len(st["degraded"])))
    if prev and _product(w, group[0]) == _product(w, prev[0]) and group[0] != w.base:
        terms.append(("same part as the previous step", COST["repeat"]))
    glued = [j for j in w.rel["joints"] if j.type == "bonded" and (j.a in group or j.b in group)]
    if glued and remaining is not None:
        others = [k for k in remaining - set(group)
                  if not any(j.type == "bonded" and k in (j.a, j.b) for j in w.rel["joints"])]
        if others:
            terms.append(("glued while other parts are still to come", COST["glue_early"]))
    tied = sum(1 for s in st["status"].values() if s in ("fixed", "moves"))
    if tied:
        terms.append((f"{tied} part(s) tied after the step", COST["tied"] * tied))
    vol = max(w.items[k].volume for k in group)
    terms.append(("size", COST["size"] * vol / vmax))
    return sum(v for _, v in terms), [f"{name} {v:+.1f}" for name, v in terms]


def admissible(rec: dict, allow_unknown: bool = False) -> bool:
    """A step may be taken unless it is infeasible, or rests on an unknown that blocks: tool access
    found impossible only by the sampled screen. allow_unknown lets those through (they stay marked)."""
    if rec["status"] == "infeasible":
        return False
    return allow_unknown or not any(m["status"] == "unknown" and m.get("blocking") for m in rec["checks"])


def _first_error(rec: dict, lang: str) -> str:
    for m in rec["checks"]:
        if m["status"] == "infeasible" or (m["status"] == "unknown" and m.get("blocking")):
            return m["text"][lang]
    return ""


def plan_forward(w: World, lookahead: bool = True, log=print, allow_unknown: bool = False) -> dict:
    """Forward search with backtracking. Returns the checked result (as check_sequence) plus the
    choices made at every step: chosen group, cost terms, rejected candidates and why."""
    solids = set(w.solid)
    vmax = max(w.items[k].volume for k in solids)
    planned = solids
    # each level of the stack: (state before, ordered feasible options [(cost, terms, group, rec, new)], index, rejected)
    stack: list[tuple] = []
    state = SeqState()
    prev: list[int] = []
    backtracks, evaluated = 0, 0
    best: list[tuple] = []          # the longest path seen, kept if no complete sequence is found
    t0 = time.time()
    while True:
        remaining = solids - state.S
        if not remaining:
            break
        opts, rejected = [], []
        for g, rigid in candidates(w, state, remaining):
            rec, new = check_step(w, state, {"items": g, "fasteners": None, "rigid": rigid}, planned, lookahead)
            evaluated += 1
            if not admissible(rec, allow_unknown):
                rejected.append((g, rec))
                continue
            c, terms = cost(w, rec, prev, vmax, remaining)
            opts.append((c, terms, g, rec, new))
        opts.sort(key=lambda o: (o[0], natural(w.ids[o[2][0]])))
        if opts:
            stack.append((state, opts, 0, rejected, prev))
            c, terms, g, rec, new = opts[0]
            log(f"  {new.n:2d}. {', '.join(short(w.ids[k]) for k in g)}  cost {c:+.1f}  "
                f"({len(opts)} feasible, {len(rejected)} rejected)")
            state, prev = new, g
            continue
        # dead end: go back to the latest level that still has an untried option
        if len(stack) > len(best):
            best = list(stack)
        log(f"  dead end after step {state.n}: none of {len(rejected)} candidate(s) can go in "
            f"({'; '.join(sorted({_first_error(r, 'en')[:70] for _, r in rejected})[:3])})")
        while stack:
            st0, opts0, i0, rej0, prev0 = stack.pop()
            if i0 + 1 < len(opts0) and backtracks < MAX_BACKTRACK:
                backtracks += 1
                c, terms, g, rec, new = opts0[i0 + 1]
                stack.append((st0, opts0, i0 + 1, rej0, prev0))
                log(f"  back to step {st0.n + 1}: try {', '.join(short(w.ids[k]) for k in g)}")
                state, prev = new, g
                break
        else:
            log("  no complete sequence found; keeping the longest partial one")
            stack = best
            state = stack[-1][1][stack[-1][2]][4] if stack else SeqState()
            break
    # rebuild the chosen path from the stack
    steps, choices = [], []
    for st0, opts, i, rejected, prev0 in stack:
        c, terms, g, rec, new = opts[i]
        r = dict(rec)
        r.pop("_stats", None)
        steps.append(r)
        choices.append({
            "step": new.n, "items": [w.ids[k] for k in g], "cost": round(c, 2), "terms": terms,
            "alternatives": [{"items": [w.ids[k] for k in o[2]], "cost": round(o[0], 2)} for o in opts if o is not opts[i]][:6],
            "rejected": [{"items": [w.ids[k] for k in gg], "reason": {"zh": _first_error(rr, "zh"), "en": _first_error(rr, "en")}}
                         for gg, rr in rejected][:12],
        })
    result = summarise(w, state, steps)
    result["planner"] = {"name": "forward rule planner (M3)", "cost": COST, "backtracks": backtracks,
                         "evaluated": evaluated, "seconds": round(time.time() - t0, 1),
                         "complete": not (solids - state.S)}
    result["choices"] = choices
    return result


def _score(r: dict, size: float = 0.0) -> tuple:
    """Rank whole plans (for the choice of base): complete first, then most parts placed, fewest
    errors and warnings, lowest cost. A bigger base is worth up to 20 of cost: the base is what
    the work stands on, and a spacer that happens to give a cheap order is not one."""
    p, s = r["planner"], r["summary"]
    total = sum(c["cost"] for c in r["choices"]) - 20.0 * size
    placed = sum(1 + len(st.get("with", [])) for st in r["steps"])
    return (not p["complete"], -placed if not p["complete"] else 0, s["error_steps"], s["warn_steps"], total)


def choose_base(step: str, config: dict, tol: float, w: World, lookahead: bool = True, n: int = 5, allow_unknown: bool = False):
    """No base given: try the parts most connected to the rest (then the biggest) as the base and keep
    the plan that is complete with the fewest problems and the lowest cost."""
    def degree(k):
        return sum(1 for j in w.touch[k] if w.items[j].kind != "fastener")
    cands = sorted((k for k in w.solid if k not in w.child_of and k not in w.belts),
                   key=lambda k: (-degree(k), -w.items[k].volume))[:n]
    best = None
    vmax = max(w.items[j].volume for j in w.solid)
    for k in cands:
        wk = load_world(step, dict(config, base=w.ids[k]), tol)
        print(f"base candidate {short(w.ids[k])} ({degree(k)} parts touching):")
        r = plan_forward(wk, lookahead=lookahead, log=lambda *a: None, allow_unknown=allow_unknown)
        p = r["planner"]
        print(f"  {'complete' if p['complete'] else 'incomplete'}, {len(r['steps'])} steps, "
              f"{r['summary']['error_steps']} with errors, {r['summary']['warn_steps']} with warnings, "
              f"cost {sum(c['cost'] for c in r['choices']):+.1f}")
        r["planner"]["base_candidates"] = r["planner"].get("base_candidates", [])
        r["_size"] = w.items[k].volume / vmax
        if best is None or _score(r, r["_size"]) < _score(best[1], best[1]["_size"]):
            best = (wk, r)
    wk, r = best
    r.pop("_size", None)
    r["planner"]["base_chosen"] = wk.ids[wk.base]
    r["planner"]["base_candidates"] = [wk.ids[k] for k in cands]
    print(f"base {short(wk.ids[wk.base])} chosen")
    return wk, r


def why_text(w: World, choice: dict) -> dict:
    """A short explanation of a choice for the step player."""
    alts = choice["alternatives"]
    rej = choice["rejected"]
    zh = [f"代价 {choice['cost']:+.1f}：" + "；".join(choice["terms"])]
    en = [f"cost {choice['cost']:+.1f}: " + "; ".join(choice["terms"])]
    if alts:
        zh.append("其他可行的候选：" + "，".join(f"{', '.join(short(x) for x in a['items'])}（{a['cost']:+.1f}）" for a in alts[:3]))
        en.append("other feasible candidates: " + ", ".join(f"{', '.join(short(x) for x in a['items'])} ({a['cost']:+.1f})" for a in alts[:3]))
    for r in rej[:3]:
        zh.append(f"不选 {', '.join(short(x) for x in r['items'])}：{r['reason']['zh']}")
        en.append(f"not {', '.join(short(x) for x in r['items'])}: {r['reason']['en']}")
    return {"zh": zh, "en": en}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="cad2mise-plan", description=__doc__.splitlines()[0])
    ap.add_argument("step", help="STEP assembly file")
    ap.add_argument("--config", help="project YAML (only, unit, base, split, joints)")
    ap.add_argument("-o", "--out", required=True, help="output directory")
    ap.add_argument("--lang", default="zh", choices=["zh", "en"])
    ap.add_argument("--no-lookahead", action="store_true")
    ap.add_argument("--allow-unknown", action="store_true",
                    help="let steps through whose only problem is an unverified (L1) tool access failure")
    ap.add_argument("--contact-tol", type=float, default=0.2)
    args = ap.parse_args(argv)
    config = _config(args.config)
    print("reading and analysing ...")
    w = load_world(args.step, config, args.contact_tol)
    print(f"{len(w.solid)} parts and units, {len(w.needs)} fasteners")
    if config.get("base"):
        print(f"base {short(w.ids[w.base])} (from the configuration)")
        r = plan_forward(w, lookahead=not args.no_lookahead, allow_unknown=args.allow_unknown)
    else:
        w, r = choose_base(args.step, config, args.contact_tol, w, lookahead=not args.no_lookahead,
                           allow_unknown=args.allow_unknown)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    plan = plan_from_check(w, r, None, args.step)
    plan["note"] = "planned forward by cad2mise-plan (0.2, M3)"
    for st, ch in zip(plan["steps"], r["choices"]):
        st["why"] = why_text(w, ch)
    plan["planner"] = r["planner"]
    (out / "assembly_plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    check = {k: v for k, v in r.items() if k != "choices"}
    (out / "check.json").write_text(json.dumps(check, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "choices.json").write_text(json.dumps(r["choices"], ensure_ascii=False, indent=1), encoding="utf-8")
    import trimesh
    from .export import _COLOURS
    scene = trimesh.Scene()
    for it in w.items:
        m = it.mesh.copy()
        m.visual.face_colors = _COLOURS[it.kind]
        scene.add_geometry(m, node_name=it.id, geom_name=it.id)
    scene.export(out / "model.glb")
    print()
    print(report(w, check, args.lang))
    p = r["planner"]
    print(f"planner: {'complete' if p['complete'] else 'INCOMPLETE'}, {p['evaluated']} candidate checks, "
          f"{p['backtracks']} backtracks, {p['seconds']} s")
    print(f"wrote {out}/assembly_plan.json, check.json, choices.json, model.glb")
    return 0 if p["complete"] and not r["summary"]["error_steps"] else 1


if __name__ == "__main__":
    sys.exit(main())
