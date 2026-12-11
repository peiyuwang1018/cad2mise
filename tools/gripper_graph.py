#!/usr/bin/env python3
"""Write the relation graph of the Remibot gripper for the handbook page "夹爪关系图".

    python tools/gripper_graph.py local/remibot_simplified_with_gripper.step

Contacts and fastener groups are computed from the STEP with cad2mise 0.1 (contact pairs,
screw axes). Joint types, part roles, the drawing layout and the reference order are written by
hand below: this is what the 0.2 relation graph should later find on its own. Output:
wiki/assets/data/gripper-graph.json and the same data as gripper-graph.js for the page.
"""
from __future__ import annotations

import collections
import fnmatch

import numpy as np
import json
import pickle
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cad2mise.blocking import screw_axis  # noqa: E402
from cad2mise.semantics import build_items, contact_pairs  # noqa: E402
from cad2mise.step_io import read_step  # noqa: E402

# Hand annotation. key: (label prefix, instance order by x then z); x, y: drawing position.
NODES = {
    # id         label match            pick                     x     y    step  role
    "base":    ("零部件1",              None,                    0,  560, 1, "舵机座，基件：同时固定舵机和两根导轨"),
    "servo":   ("Servo",               None,                    0,  455, 2, "舵机（外购单元：舵机本体 + 舵机板）"),
    "railA":   ("MGN7R",               ("z", "max"),         -150,  455, 3, "MGN7 导轨 A（上），连同两个滑块按一件处理"),
    "railB":   ("MGN7R",               ("z", "min"),          150,  455, 3, "MGN7 导轨 B（下），连同两个滑块按一件处理"),
    "crank":   ("Servo_Crank_Arm",     None,                    0,  350, 3, "舵机曲柄，装在舵机输出轴上；可与导轨并行装"),
    "connL":   ("Slider_Connector",    ("x", "min"),         -330,  350, 4, "左滑块连接件，骑在两根导轨各一个滑块上"),
    "connR":   ("Slider_Connector",    ("x", "max"),          330,  350, 4, "右滑块连接件"),
    "linkL":   ("Middle_Link",         ("x", "min"),         -175,  215, 5, "左中间连杆"),
    "linkR":   ("Middle_Link",         ("x", "max"),          175,  215, 5, "右中间连杆"),
    "fbL":     ("Finger_Base",         ("x", "min"),         -330,  150, 6, "左手指基座，固定在连接件上"),
    "fbR":     ("Finger_Base",         ("x", "max"),          330,  150, 6, "右手指基座"),
    "fmL":     ("Finger_Middle_Layer", ("x", "min"),         -330,   80, 7, "左手指中间层"),
    "fmR":     ("Finger_Middle_Layer", ("x", "max"),          330,   80, 7, "右手指中间层"),
    "fL":      ("Finger_",             ("x", "min"),         -330,   15, 7, "左外层：软的高摩擦接触层，计划粘在中间层上（标准答案未单列）"),
    "fR":      ("Finger_",             ("x", "max"),          330,   15, 7, "右外层：软的高摩擦接触层，计划粘在中间层上"),
}
# Pivot shaft systems: pin + needle cage + flanged bronze bushing (+ lock nut), between two links.
PIVOTS = {
    "pCR": ("右曲柄轴系", "crank", "linkR", ("x", "max", "z", "max"), 80, 285),
    "pCL": ("左曲柄轴系", "crank", "linkL", ("x", "min"), -80, 285),
    "pSR": ("右连接件轴系", "linkR", "connR", ("x", "max"), 260, 285),
    "pSL": ("左连接件轴系", "linkL", "connL", ("x", "min"), -260, 285),
}
ROLES = {"5909K1": "滚针轴承的滚动体组件（滚针保持架）", "零部件4": "带法兰的铜衬套，压入曲柄或连接件",
         "MSB04-10": "台阶螺钉，作转轴", "ISO 7040": "防松螺母"}
# Kinematic joints (hand annotation): type, a, b, note.
JOINTS = [
    ("revolute", "servo", "crank", "舵机输出轴，主动转动副"),
    ("prismatic", "connL", "railA", "滑块沿导轨 A 移动"), ("prismatic", "connL", "railB", "滑块沿导轨 B 移动"),
    ("prismatic", "connR", "railA", "滑块沿导轨 A 移动"), ("prismatic", "connR", "railB", "滑块沿导轨 B 移动"),
]
# Planned joints that the CAD does not show (hand annotation): type, a, b, note.
BONDS = [
    ("bonded", "fmL", "fL", "胶粘（计划）：外层是软的高摩擦接触层，粘在中间层上"),
    ("bonded", "fmR", "fR", "胶粘（计划）：外层是软的高摩擦接触层，粘在中间层上"),
]
REFERENCE = [
    [1, "舵机座 零部件1:1", "基件"], [2, "舵机", "曲柄可与下一步并行"], [3, "两根导轨及导轨螺钉", "先装直接相连的零件"],
    [4, "两个滑块连接件", "骑在滑块上"], [5, "连杆，逐个轴系装好", "留扳手位；防松螺母用套筒或钳子夹住"],
    [6, "Finger_Base", "在主体上装"], [7, "Finger_Middle_Layer", "同上"],
]


def short(label: str) -> str:
    return label.split(" (unit")[0].replace("内六角头螺钉 ", "").split(" 钢")[0]


def main(step: str) -> None:
    cache = ROOT / "local/out/gripper_graph_cache.pkl"  # local/ is not committed
    if cache.exists() and cache.stat().st_mtime > Path(step).stat().st_mtime:
        items, touch = pickle.loads(cache.read_bytes())
    else:
        parts = [p for p in read_step(step) if fnmatch.fnmatch(p.id, "*Gripper_New:1/*")]
        items = build_items(parts, ["*Servo:1/*", "*MGN7*"], 0.2)
        touch = collections.defaultdict(set)
        for a, b in contact_pairs([it.mesh for it in items], 0.2):
            touch[a].add(b); touch[b].add(a)
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(pickle.dumps((items, touch)))
    cen = [it.mesh.bounds.mean(axis=0) for it in items]
    solid = [k for k, it in enumerate(items) if it.kind != "fastener"]

    def pick(prefix, rule):
        ks = [k for k in solid if items[k].label.startswith(prefix) and not (prefix == "Finger_" and "_" in items[k].label[7:8])]
        ks = [k for k in ks if items[k].label.split(" (")[0].split(":")[0] == prefix or prefix in ("Servo",)] or ks
        if rule is None:
            return ks[0]
        axis = "xyz".index(rule[0])
        return (min if rule[1] == "min" else max)(ks, key=lambda k: cen[k][axis])

    k_of, nodes = {}, []
    for nid, (prefix, rule, x, y, order, role) in NODES.items():
        k = pick(prefix, rule); k_of[nid] = k
        name = short(items[k].label) + {"railA": " · A", "railB": " · B"}.get(nid, "")
        nodes.append({"id": nid, "label": name, "kind": "base" if nid == "base" else items[k].kind,
                      "x": x, "y": y, "step": order, "role": role, "source": "geometry"})
    # pivots: pins, needle cages and bushings grouped by their common axis (they are coaxial)
    pivot_parts = [k for k in solid if items[k].label.startswith(("MSB04-10", "5909K1", "零部件4"))]
    groups = collections.defaultdict(list)
    for k in pivot_parts:
        groups[(round(float(cen[k][0])), round(float(cen[k][2])))].append(k)
    node_of_k = {k: nid for nid, k in k_of.items()}
    for pid, (name, a, b, _, x, y) in PIVOTS.items():
        ka, kb = k_of[a], k_of[b]
        group = next(g for g in groups.values() if {ka, kb} <= set().union(*(touch[k] for k in g)))
        nuts = [k for g in group for k in touch[g] if items[k].kind == "fastener" and "7040" in items[k].label]
        mem = [{"label": short(items[k].label), "role": next((v for r, v in ROLES.items() if items[k].label.startswith(r)), "")}
               for k in sorted(group, key=lambda k: items[k].label)]
        mem += [{"label": short(items[k].label), "role": ROLES["ISO 7040"]} for k in sorted(set(nuts))]
        for k in group:
            node_of_k[k] = pid
        nodes.append({"id": pid, "label": name, "kind": "pivot", "x": x, "y": y, "step": 5, "members": mem,
                      "role": "轴系：销轴、滚针保持架、铜衬套和防松螺母共用一根轴线，构成" + ("曲柄与连杆" if a == "crank" else "连杆与连接件") + "之间的转动副",
                      "source": "manual"})

    edges = []
    # fastener groups: screws touching two nodes, grouped by the pair of nodes and the size
    grp = collections.defaultdict(list)
    screw_pair = {}
    for k, it in enumerate(items):
        if it.kind != "fastener" or "螺母" in it.label:
            continue
        ax, head, _ = screw_axis(it.mesh, it.axes)
        info = it.fastener
        length, radius = float(info.length or 6), float(info.thread or 3) / 2
        along = {}
        for j in touch[k]:
            if j not in node_of_k:
                continue
            rel = items[j].mesh.vertices - head
            sax = rel @ ax
            rad = np.linalg.norm(rel - np.outer(sax, ax), axis=1)
            sel = (sax < -0.3) & (sax > -length - 1.0) & (rad < radius + 1.5)
            if sel.any():
                along.setdefault(node_of_k[j], []).append(float(sax[sel].mean()))
            else:  # touches only the tip (a plain horn disk in a simplified model) or the side of the head
                tip = head - ax * length
                dh = np.linalg.norm(items[j].mesh.vertices - head, axis=1).min()
                dt = np.linalg.norm(items[j].mesh.vertices - tip, axis=1).min()
                if dt < dh:  # a part touching only the head is not clamped by the screw
                    along.setdefault(node_of_k[j], []).append(-length - 0.1)
        chain = sorted(along, key=lambda n: -np.mean(along[n]))  # from the head down the shank
        name = short(it.label).replace("ISO 4762 - ", "").replace(" x ", "×")
        for i in range(len(chain) - 1):
            pair = tuple(sorted((chain[i], chain[i + 1])))
            grp[pair].append(name)
            screw_pair[k] = pair
    for k, it in enumerate(items):  # nuts join the edge of the screw they sit on
        if it.kind == "fastener" and "螺母" in it.label:
            pair = next((screw_pair[j] for j in touch[k] if j in screw_pair), None)
            if pair:
                grp[pair].append("M3 防松螺母" if "7040" in it.label else "M3 螺母")
    for (a, b), screws in grp.items():
        c = collections.Counter(screws)
        edges.append({"type": "fastened", "a": a, "b": b, "label": " + ".join(f"{n} × {s}" for s, n in sorted(c.items())),
                      "count": len(screws), "source": "geometry"})
    fastened = {(e["a"], e["b"]) for e in edges} | {(e["b"], e["a"]) for e in edges}
    for t, a, b, note in JOINTS:
        edges.append({"type": t, "a": a, "b": b, "label": note, "source": "manual"})
    for pid, (name, a, b, *_rest) in PIVOTS.items():
        edges.append({"type": "revolute", "a": pid, "b": a, "label": "转动副（轴系）", "source": "manual"})
        edges.append({"type": "revolute", "a": pid, "b": b, "label": "转动副（轴系）", "source": "manual"})
    for t, a, b, note in BONDS:
        edges.append({"type": t, "a": a, "b": b, "label": note, "source": "manual"})
    jointed = {(e["a"], e["b"]) for e in edges if e["type"] != "fastened"}
    jointed |= {(b, a) for a, b in jointed}
    seen = set()
    for k in solid:
        for j in touch[k]:
            if j not in node_of_k or k not in node_of_k:
                continue
            a, b = sorted((node_of_k[k], node_of_k[j]))
            if a == b or (a, b) in seen or (a, b) in fastened or (a, b) in jointed:
                continue
            seen.add((a, b))
            edges.append({"type": "contact", "a": a, "b": b, "label": "只有面接触，没有紧固件", "source": "geometry"})
    out = {"source": Path(step).name, "nodes": nodes, "edges": edges, "reference": REFERENCE}
    path = ROOT / "wiki/assets/data/gripper-graph.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    # the same data as a script, so the page also works when opened straight from disk
    path.with_suffix(".js").write_text("window.GRIPPER_GRAPH = " + json.dumps(out, ensure_ascii=False) + ";\n", encoding="utf-8")
    print(f"{len(nodes)} nodes, {len(edges)} edges -> {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "local/remibot_simplified_with_gripper.step"))
