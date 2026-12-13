"""Exact (L2) verification of single motions and tool spaces on the B-rep geometry.

The checker screens many candidate steps quickly with rays from sampled surfaces (L1). Its answers
on tool access in particular change with the sampling density. This module answers a few
questions exactly on the CAD solids, for the decisions that matter:

* translation: does a part (a nut, a pin) travel a straight distance along a direction without
  entering any of the given parts? The swept volume of a solid along a vector is covered by the
  prisms of those of its faces not parallel to the vector, plus the solid at both ends; each is
  intersected with the obstacles (OpenCascade Booleans). Bisection gives the free travel.
* tool: is a declared tool envelope (a socket or a hex key as a cylinder or a tube on the
  fastener's axis) free of the given parts?

What it does not do: curved or multi-step paths, rotations, the hand holding the tool, the swing
of an L-key or a wrench, friction, print or machining tolerances (tolerance is 0: nominal CAD
geometry). A collision on one straight path rules out that path only. Every result says so.

    cad2mise-verify STEP --plan assembly_plan.json --after 9 --without NUT --add PART \\
        translation --move NUT [--length 30]
    cad2mise-verify STEP --plan ... --after 9 --add PART tool --fastener NUT --tool socket
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism
from OCP.Bnd import Bnd_Box
from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane
from OCP.GProp import GProp_GProps
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Shape

from .shapes import NUT_FLATS
from .step_io import walk_leaves

EPS_VOL = 1e-3      # mm³: overlaps below this are numerical noise of the Booleans, not a collision
METHOD_SWEEP = ("L2: straight translation at fixed orientation; swept volume = prisms of the faces not "
                "parallel to the motion + the part at both ends; OpenCascade Boolean common with each "
                "obstacle; free travel by bisection to 0.05 mm")
METHOD_TOOL = "L2: tool envelope as a solid on the fastener axis; OpenCascade Boolean common with each obstacle"

# Tool envelopes. These are ASSUMED sizes for a first check, not measured tools: replace them with
# the tools actually on the bench (config 'tools:' or --tool socket:od=8.5,id=4,len=40).
def default_tool(kind: str, across_flats: float | None, thread: float | None) -> dict:
    if kind == "socket":       # thin-wall socket: wall about 0.1 s + 0.8 mm, deep enough for the bolt end
        s = across_flats or 5.5
        return {"kind": "socket", "od": round(1.2 * s + 1.6, 2), "id": round((thread or 3.0) + 1.0, 2), "len": 40.0,
                "assumed": True}
    if kind == "hexkey":       # straight arm of an L-key, across corners of the hexagon
        s = across_flats or 2.5
        return {"kind": "hexkey", "od": round(s / math.cos(math.radians(30)), 2), "id": 0.0, "len": 40.0,
                "assumed": True}
    raise ValueError(f"no default envelope for tool {kind!r}")


def parse_tool(spec: str, across_flats: float | None, thread: float | None) -> dict:
    kind, _, rest = spec.partition(":")
    tool = default_tool(kind, across_flats, thread) if kind in ("socket", "hexkey") else {"kind": kind, "id": 0.0, "len": 40.0}
    for kv in filter(None, rest.split(",")):
        k, v = kv.split("=")
        tool[k] = float(v)
        tool["assumed"] = False
    if "od" not in tool:
        raise ValueError(f"tool {spec!r}: give od=")
    return tool


# --- geometry helpers -------------------------------------------------------------------------

def volume(shape: TopoDS_Shape) -> float:
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    return props.Mass()


def _box(shape: TopoDS_Shape) -> np.ndarray:
    b = Bnd_Box()
    BRepBndLib.Add_s(shape, b, True)
    return np.array(b.Get()).reshape(2, 3)


def _boxes_overlap(a: np.ndarray, b: np.ndarray, pad: float = 0.0) -> bool:
    return bool(np.all(a[0] - pad <= b[1]) and np.all(b[0] - pad <= a[1]))


def common_volume(a: TopoDS_Shape, b: TopoDS_Shape) -> float:
    op = BRepAlgoAPI_Common(a, b)
    if not op.IsDone():
        raise RuntimeError("Boolean common failed")
    return volume(op.Shape())


def _translated(shape: TopoDS_Shape, vec) -> TopoDS_Shape:
    t = gp_Trsf()
    t.SetTranslation(gp_Vec(*map(float, vec)))
    return shape.Moved(TopLoc_Location(t))


def _parallel(face, u: np.ndarray) -> bool:
    s = BRepAdaptor_Surface(face)
    if s.GetType() == GeomAbs_Plane:
        n = s.Plane().Axis().Direction()
        return abs(n.X() * u[0] + n.Y() * u[1] + n.Z() * u[2]) < 1e-6
    if s.GetType() == GeomAbs_Cylinder:
        a = s.Cylinder().Axis().Direction()
        return abs(abs(a.X() * u[0] + a.Y() * u[1] + a.Z() * u[2]) - 1) < 1e-6
    return False


def sweep_overlap(shape: TopoDS_Shape, vec: np.ndarray, obstacle: TopoDS_Shape) -> float:
    """Largest overlap between the obstacle and one piece of the swept volume of `shape` along vec
    (0 means the whole straight motion is free of it)."""
    vec = np.asarray(vec, float)
    u = vec / np.linalg.norm(vec)
    ob = _box(obstacle)
    best = 0.0
    for piece in (shape, _translated(shape, vec)):
        if _boxes_overlap(_box(piece), ob):
            best = max(best, common_volume(piece, obstacle))
    ex = TopExp_Explorer(shape, TopAbs_FACE)
    while ex.More():
        f = TopoDS.Face_s(ex.Current())
        ex.Next()
        if _parallel(f, u):
            continue          # a face along the motion sweeps into itself; it cannot be crossed
        prism = BRepPrimAPI_MakePrism(f, gp_Vec(*vec)).Shape()
        if _boxes_overlap(_box(prism), ob):
            best = max(best, common_volume(prism, obstacle))
    return best


def free_travel(shape: TopoDS_Shape, u: np.ndarray, obstacle: TopoDS_Shape, length: float, tol: float = 0.05) -> float:
    """How far the shape travels along u before it first overlaps the obstacle (length if never)."""
    if sweep_overlap(shape, u * length, obstacle) <= EPS_VOL:
        return length
    lo, hi = 0.0, length
    if sweep_overlap(shape, u * tol, obstacle) > EPS_VOL:
        return 0.0
    while hi - lo > tol:
        mid = (lo + hi) / 2
        if sweep_overlap(shape, u * mid, obstacle) > EPS_VOL:
            hi = mid
        else:
            lo = mid
    return round(lo, 3)


def tool_solid(tool: dict, origin: np.ndarray, axis: np.ndarray) -> TopoDS_Shape:
    ax = gp_Ax2(gp_Pnt(*map(float, origin)), gp_Dir(*map(float, axis)))
    outer = BRepPrimAPI_MakeCylinder(ax, tool["od"] / 2, tool["len"]).Shape()
    if tool.get("id", 0) > 0:
        inner = BRepPrimAPI_MakeCylinder(ax, tool["id"] / 2, tool["len"]).Shape()
        outer = BRepAlgoAPI_Cut(outer, inner).Shape()
    return outer


# --- the assembly ---------------------------------------------------------------------------

class Geometry:
    """The solids of a STEP assembly, addressed by the item ids the planner uses."""

    def __init__(self, step: str | Path):
        leaves, _ = walk_leaves(str(step))
        self.leaves = {pid: shape.Moved(loc) for pid, *_, shape, loc in leaves}

    def shapes(self, item_id: str) -> list[TopoDS_Shape]:
        if item_id in self.leaves:
            return [self.leaves[item_id]]
        base, _, body = item_id.rpartition("/")
        if body.startswith("body") and base in self.leaves:     # a multi-body part split by the config
            solids, ex = [], TopExp_Explorer(self.leaves[base], TopAbs_SOLID)
            while ex.More():
                solids.append(ex.Current())
                ex.Next()
            i = int(body[4:]) - 1
            return [solids[i]] if 0 <= i < len(solids) else []
        unit = item_id.rsplit("+", 1)[0]                        # a bought unit: all its leaves
        return [s for pid, s in self.leaves.items() if pid == unit or pid.startswith(unit + "/")]

    def shape(self, item_id: str) -> TopoDS_Shape:
        found = self.shapes(item_id)
        if len(found) != 1:
            raise KeyError(f"{item_id}: {len(found)} solids")
        return found[0]


def verify_translation(geo: Geometry, move: str, direction, obstacles: list[str], length: float) -> dict:
    u = np.asarray(direction, float)
    u = u / np.linalg.norm(u)
    shape = geo.shape(move)
    sw_box = _box(shape)
    sw_box = np.array([np.minimum(sw_box[0], sw_box[0] + u * length), np.maximum(sw_box[1], sw_box[1] + u * length)])
    blockers, travel, mates = {}, length, []
    for oid in obstacles:
        for ob in geo.shapes(oid):
            if not _boxes_overlap(sw_box, _box(ob)):
                continue
            if _boxes_overlap(_box(shape), _box(ob)) and common_volume(shape, ob) > EPS_VOL:
                mates.append(oid)      # overlapping where it sits: an engaged thread or press fit, its mate
                continue
            ov = sweep_overlap(shape, u * length, ob)
            if ov > EPS_VOL:
                ft = free_travel(shape, u, ob, length)
                blockers[oid] = {"overlap_mm3": round(ov, 3), "free_travel_mm": ft}
                travel = min(travel, ft)
    return {"check": "translation", "part": move, "direction": [round(float(x), 4) for x in u],
            "length_mm": length, "status": "infeasible" if blockers else "feasible",
            "free_travel_mm": travel, "blockers": blockers, "obstacles_checked": len(obstacles),
            "mates_skipped": mates,
            "evidence": {"level": "L2", "method": METHOD_SWEEP},
            "scope": ("this straight path at this orientation only; other paths, tools or a moved mechanism may remain. "
                      "Parts that already overlap the moving part where it sits (an engaged thread, a press fit) "
                      "are its mates and are skipped")}


def verify_tool(geo: Geometry, fastener: str, axis, tool: dict, obstacles: list[str], exclude: list[str]) -> dict:
    """Place the tool envelope on the fastener's outer face (the face it leaves towards, along axis)
    and look for overlaps with the obstacles."""
    u = np.asarray(axis, float)
    u = u / np.linalg.norm(u)
    shape = geo.shape(fastener)
    box = _box(shape)
    corners = np.array([[box[i, 0], box[j, 1], box[k, 2]] for i in (0, 1) for j in (0, 1) for k in (0, 1)])
    # the fastener's own centre line: through its centroid of volume
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    c = props.CentreOfMass()
    centre = np.array([c.X(), c.Y(), c.Z()])
    top = float(max((corners - centre) @ u))
    origin = centre + u * (top + 0.01)
    solid = tool_solid(tool, origin, u)
    tb = _box(solid)
    blockers = {}
    for oid in obstacles:
        if oid == fastener or oid in exclude:
            continue
        for ob in geo.shapes(oid):
            if _boxes_overlap(tb, _box(ob)):
                ov = common_volume(solid, ob)
                if ov > EPS_VOL:
                    blockers[oid] = round(ov, 3)
    return {"check": "tool", "fastener": fastener, "tool": tool, "axis": [round(float(x), 4) for x in u],
            "status": "infeasible" if blockers else "feasible", "blockers_mm3": blockers,
            "evidence": {"level": "L2", "method": METHOD_TOOL},
            "scope": ("the straight tool envelope only; the hand, the swing of the handle and other tools are not "
                      "checked" + ("; tool sizes ASSUMED, not measured" if tool.get("assumed") else ""))}


def state_from_plan(plan: dict, after: int, without: list[str], add: list[str]) -> list[str]:
    ids = [x for s in plan["steps"][:after] for x in [s["item"], *s.get("with", []), *s["fasteners"]]]
    return [x for x in ids if x not in without] + [x for x in add if x not in ids]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="cad2mise-verify", description=__doc__.split("\n\n")[0])
    ap.add_argument("step")
    ap.add_argument("--plan", required=True, help="assembly_plan.json: gives the state and the directions")
    ap.add_argument("--after", type=int, required=True, help="state after this many steps of the plan")
    ap.add_argument("--without", action="append", default=[], help="an id to leave out of that state (a missing part); repeat as needed")
    ap.add_argument("--add", action="append", default=[], help="an id to add to it (a part fitted out of order); repeat as needed")
    ap.add_argument("-o", "--out", help="write the result as JSON here")
    sub = ap.add_subparsers(dest="what", required=True)
    t = sub.add_parser("translation")
    t.add_argument("--move", required=True)
    t.add_argument("--direction", nargs=3, type=float, help="default: the removal direction in the plan")
    t.add_argument("--length", type=float, default=30.0)
    k = sub.add_parser("tool")
    k.add_argument("--fastener", required=True)
    k.add_argument("--tool", default="socket", help="socket | hexkey | name:od=..,id=..,len=..")
    args = ap.parse_args(argv)
    plan = json.loads(Path(args.plan).read_text())
    items = {x["id"]: x for x in plan["items"]}
    state = state_from_plan(plan, args.after, args.without, args.add)
    geo = Geometry(args.step)
    if args.what == "translation":
        d = args.direction or items[args.move]["removal_direction"]
        res = verify_translation(geo, args.move, d, [x for x in state if x != args.move], args.length)
    else:
        f = items[args.fastener]
        fi = f.get("fastener", {})
        if fi.get("type") == "nut" and fi.get("thread") in NUT_FLATS:
            across = NUT_FLATS[fi["thread"]][0]                 # ISO 4032 width across flats
        elif "hex key" in (fi.get("tool") or ""):
            across = float(fi["tool"].split()[2])               # "hex key 2.5 mm"
        else:
            across = None
        tool = parse_tool(args.tool, across, fi.get("thread"))
        res = verify_tool(geo, args.fastener, f["removal_direction"], tool, state, exclude=[])
    res["state"] = {"after_step": args.after, "without": args.without, "add": args.add}
    text = json.dumps(res, ensure_ascii=False, indent=1)
    if args.out:
        Path(args.out).write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
