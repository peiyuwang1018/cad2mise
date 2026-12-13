"""Does a sampled (L1) check give the same answer when only the sampling changes?

For one decision on the gripper: the locknut fitted in step 6 of the M3 plan is left out, and each
finger base is added in turn to the state after step 9. Two L1 checks are repeated with different
surface sampling densities and seeds, separately:

  axial   nut_axial_free: can the nut still come on along its axis (5 mm, rays)?
          This is what the planner's +10 "makes a later fastener harder" used on this case.
  tool    tool_grade: grade of the best tool for the nut (socket, wrench, pliers; rays)

and both are compared with the exact (L2) answers of cad2mise-verify: the continuous straight sweep
of the nut and a socket envelope.

    python tools/diagnose_stability.py local/remibot_simplified_with_gripper.step \\
        wiki/assets/plans/gripper-m3/assembly_plan.json eval/gripper/config.yaml -o eval/diagnostics/gripper-nut.json
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from cad2mise.blocking import BlockingAnalyzer
from cad2mise.check import load_world, nut_axial_free, tool_grade
from cad2mise.verify import Geometry, default_tool, state_from_plan, verify_tool, verify_translation


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("step")
    ap.add_argument("plan")
    ap.add_argument("config")
    ap.add_argument("--densities", type=int, nargs="+", default=[2000, 6000, 12000])
    ap.add_argument("--seeds", type=int, default=20)
    ap.add_argument("-o", "--out")
    a = ap.parse_args()
    plan = json.loads(Path(a.plan).read_text())
    config = yaml.safe_load(Path(a.config).read_text())
    steps = plan["steps"]
    nut = steps[5]["fasteners"][0]
    bases = [steps[i]["item"] for i in (9, 10)]
    item = next(x for x in plan["items"] if x["id"] == nut)
    result = {"case": {"nut": nut, "bases": bases, "after_step": 9, "removal_direction": item["removal_direction"]},
              "L1": {}, "L2": {}}
    with TemporaryDirectory() as cache:
        w = load_world(a.step, config, cache_dir=cache)
    f = w.ids.index(nut)
    prefix = {w.ids.index(x) for s in steps[:9] for x in [s["item"], *s.get("with", []), *s["fasteners"]]} - {f}
    states = {"none": prefix, **{b.split("/")[-1]: prefix | {w.ids.index(b)} for b in bases}}
    meshes = [it.mesh for it in w.items]
    for n in a.densities:
        axial = {k: Counter() for k in states}
        tool = {k: Counter() for k in states}
        for seed in range(a.seeds):
            w.analyzer = BlockingAnalyzer(meshes, samples=n, seed=seed)
            w._bcache.clear()
            for k, s in states.items():
                axial[k]["free" if nut_axial_free(w, f, s) else "blocked"] += 1
                g = tool_grade(w, f, s)
                tool[k][f"{g['grade']} ({g['tool']})"] += 1
            print(n, seed, flush=True)
        result["L1"][str(n)] = {"axial": {k: dict(v) for k, v in axial.items()},
                                "tool": {k: dict(v) for k, v in tool.items()}}
    geo = Geometry(a.step)
    thread = w.items[f].fastener.thread
    socket = default_tool("socket", 5.5 if thread == 3.0 else None, thread)
    for b in [None, *bases]:
        state = state_from_plan(plan, 9, [nut], [b] if b else [])
        key = b.split("/")[-1] if b else "none"
        tr = verify_translation(geo, nut, item["removal_direction"], [x for x in state if x != nut], 30.0)
        tl = verify_tool(geo, nut, item["removal_direction"], socket, state, exclude=[])
        result["L2"][key] = {"sweep": {"status": tr["status"], "free_travel_mm": tr["free_travel_mm"],
                                       "blockers": {k.split("/")[-1]: v for k, v in tr["blockers"].items()}},
                             "socket": {"status": tl["status"], "tool": tl["tool"],
                                        "blockers_mm3": {k.split("/")[-1]: v for k, v in tl["blockers_mm3"].items()}}}
    text = json.dumps(result, ensure_ascii=False, indent=1)
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(text)
    print(text)


if __name__ == "__main__":
    main()
