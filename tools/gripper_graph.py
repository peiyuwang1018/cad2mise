#!/usr/bin/env python3
"""Write the relation graph of the Remibot gripper for the handbook page "夹爪关系图".

    cad2mise local/remibot_simplified_with_gripper.step -o local/out --config eval/gripper/config.yaml
    python tools/gripper_graph.py local/out

Every joint comes from local/out/graph.json, that is from cad2mise itself: geometry, or the
annotations in eval/gripper/config.yaml. Only the drawing (where each node sits), the short
descriptions and the reference order are written here. Output: wiki/assets/data/gripper-graph.json and
the same data as gripper-graph.js for the page.
"""
from __future__ import annotations

import collections
import fnmatch
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
G = "*/Gripper_New:1/"
# node id: (item id pattern, x, y, reference step, description)
NODES = {
    "base":  (G + "零部件1:1", 0, 560, 1, "舵机座，基件：同时固定舵机和两根导轨"),
    "servo": (G + "Servo:1/*", 0, 455, 2, "舵机（外购单元：舵机本体 + 舵机板）"),
    "railA": (G + "MGN7R:1+*", -150, 455, 3, "MGN7 导轨 A，连同两个滑块按一件处理"),
    "railB": (G + "MGN7R:2+*", 150, 455, 3, "MGN7 导轨 B，连同两个滑块按一件处理"),
    "crank": (G + "Servo_Crank_Arm:1", 0, 350, 3, "舵机曲柄，装在舵机输出轴上；可与导轨并行装"),
    "connL": (G + "Slider_Connector:2", -330, 350, 4, "左滑块连接件，骑在两根导轨各一个滑块上"),
    "connR": (G + "Slider_Connector:1", 330, 350, 4, "右滑块连接件"),
    "linkL": (G + "Middle_Link:2", -175, 215, 5, "左中间连杆"),
    "linkR": (G + "Middle_Link:1", 175, 215, 5, "右中间连杆"),
    "fbL":   (G + "Finger_Base:1", -330, 150, 6, "左手指基座，固定在连接件上"),
    "fbR":   (G + "Finger_Base:2", 330, 150, 6, "右手指基座"),
    "fmL":   (G + "Finger_Middle_Layer:1", -330, 80, 7, "左手指中间层"),
    "fmR":   (G + "Finger_Middle_Layer:2", 330, 80, 7, "右手指中间层"),
    "fL":    (G + "Finger_:2", -330, 15, 7, "左外层：软的高摩擦接触层，计划粘在中间层上（标准答案未单列）"),
    "fR":    (G + "Finger_:1", 330, 15, 7, "右外层：软的高摩擦接触层，计划粘在中间层上"),
}
PIVOT_POS = {("crank", "linkR"): ("右曲柄轴系", 80, 285), ("crank", "linkL"): ("左曲柄轴系", -80, 285),
             ("connR", "linkR"): ("右连接件轴系", 260, 285), ("connL", "linkL"): ("左连接件轴系", -260, 285)}
ROLE_TEXT = {"pin": "销轴（台阶螺钉作转轴）", "sleeve": "套：衬套或轴承套圈", "ring": "环：推力滚针保持架或垫圈"}
NAMES = {"5909K1": "滚针轴承的滚动体组件（推力滚针保持架）", "零部件4": "带法兰的铜衬套",
         "MSB04-10": "台阶螺钉，作转轴", "7040": "防松螺母"}
TYPE_TEXT = {"threaded": "螺钉固定", "press": "压入", "revolute": "转动副", "prismatic": "移动副",
             "bonded": "胶粘", "contact": "仅接触"}
REFERENCE = [
    [1, "舵机座 零部件1:1", "基件"], [2, "舵机", "曲柄可与下一步并行"], [3, "两根导轨及导轨螺钉", "先装直接相连的零件"],
    [4, "两个滑块连接件", "骑在滑块上"], [5, "连杆，逐个轴系装好", "留扳手位；防松螺母用套筒或钳子夹住"],
    [6, "Finger_Base", "在连杆之后：否则连接件轴系的螺母只能用钳子夹"], [7, "Finger_Middle_Layer", "同上"],
]


def short(label: str) -> str:
    return label.split(" (unit")[0].replace("内六角头螺钉 ", "").replace("有效力矩型六角普通螺母 ", "").split(" 钢")[0]


def main(out_dir: str) -> None:
    out = Path(out_dir)
    graph = json.loads((out / "graph.json").read_text(encoding="utf-8"))
    plan = json.loads((out / "assembly_plan.json").read_text(encoding="utf-8"))
    label = {it["id"]: it["label"] for it in plan["items"]}
    node_of = {}
    nodes = []
    for nid, (pat, x, y, step, role) in NODES.items():
        iid = next(n["id"] for n in graph["nodes"] if fnmatch.fnmatch(n["id"], pat))
        node_of[iid] = nid
        name = short(label[iid]) + {"railA": " · A", "railB": " · B"}.get(nid, "")
        nodes.append({"id": nid, "item": iid, "label": name, "kind": "base" if nid == "base" else
                      next(n["kind"] for n in graph["nodes"] if n["id"] == iid), "x": x, "y": y, "step": step, "role": role})
    roles = {n["id"]: n.get("role") for n in graph["nodes"]}
    press_of = collections.defaultdict(list)
    for j in graph["joints"]:
        if j["type"] == "press":
            press_of[j["a"]].append(j)

    edges, pivots = [], 0
    for j in graph["joints"]:
        a, b = node_of.get(j["a"]), node_of.get(j["b"])
        if j["type"] == "revolute" and j["elements"]:          # a pin system: draw it as its own node
            pa, pb = sorted((a, b), key=lambda n: n not in ("crank", "connL", "connR"))
            name, x, y = PIVOT_POS[(pa, pb)]
            pid = "p" + pa + pb
            members = []
            for e in j["elements"]:
                n = next((v for k, v in NAMES.items() if k in label[e]), ROLE_TEXT.get(roles.get(e), ""))
                pj = press_of.get(e)
                if pj:
                    host = node_of.get(pj[0]["b"], "")
                    n += "；压入" + {"crank": "曲柄", "connL": "左连接件", "connR": "右连接件"}.get(host, host) + \
                         ("（已确认）" if pj[0]["confirmed"] else "（候选）")
                members.append({"label": short(label[e]), "role": n})
            nodes.append({"id": pid, "label": name, "kind": "pivot", "x": x, "y": y, "step": 5, "members": members,
                          "role": "轴系：销轴、推力滚针保持架、铜衬套和防松螺母共用一根轴线，构成两个零件之间的转动副。由同轴圆柱面自动识别。",
                          "source": j["source"]})
            for n in (pa, pb):
                edges.append({"type": "revolute", "a": pid, "b": n, "label": "转动副（轴系）", "source": j["source"]})
            pivots += 1
            continue
        if j["type"] == "press" or a is None or b is None:
            continue                                          # press joints are listed inside their pin system
        if j["type"] == "threaded":
            c = collections.Counter(short(label[e]).replace("ISO 4762 - ", "").replace(" x ", "×") for e in j["elements"])
            text = " + ".join(f"{n} × {s}" for s, n in sorted(c.items()))
            edges.append({"type": "fastened", "a": a, "b": b, "label": text, "count": len(j["elements"]), "source": j["source"]})
        else:
            note = {"prismatic": "随滑块沿导轨移动", "contact": "只有面接触，没有紧固件"}.get(j["type"], "")
            if j["type"] in ("bonded", "revolute"):
                note = {"bonded": "胶粘（计划）：外层是软的高摩擦接触层，粘在中间层上",
                        "revolute": "舵机输出轴，主动转动副（CAD 里没有舵盘，来自项目标注）"}[j["type"]]
            edges.append({"type": j["type"], "a": a, "b": b, "label": note, "source": j["source"]})
    merged = {}
    for e in edges:  # screws from both sides between the same two parts: one edge
        if e["type"] == "fastened":
            key = tuple(sorted((e["a"], e["b"])))
            if key in merged:
                merged[key]["label"] += " + " + e["label"]
                merged[key]["count"] += e["count"]
                e["drop"] = True
            else:
                merged[key] = e
    edges = [e for e in edges if not e.pop("drop", False)]
    for n in nodes:
        n.setdefault("source", "geometry")
    data = {"source": plan.get("source", ""), "nodes": nodes, "edges": edges, "reference": REFERENCE,
            "counts": collections.Counter(j["type"] for j in graph["joints"])}
    path = ROOT / "wiki/assets/data/gripper-graph.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    path.with_suffix(".js").write_text("window.GRIPPER_GRAPH = " + json.dumps(data, ensure_ascii=False) + ";\n", encoding="utf-8")
    print(f"{len(nodes)} nodes ({pivots} pin systems), {len(edges)} edges -> {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "local/out"))
