#!/usr/bin/env python3
"""Print the joints of graph.json grouped by type, with short names, for checking by eye.

    python tools/show_graph.py local/out            # or a path to graph.json
    python tools/show_graph.py local/out --type revolute
"""
from __future__ import annotations

import argparse
import collections
import json
import re
from pathlib import Path

TITLE = {"threaded": "螺钉固定（钉头压住的零件 -> 拧入的零件）", "press": "压入（套 -> 孔所在的零件）",
         "revolute": "转动副", "prismatic": "移动副", "bonded": "胶粘", "contact": "仅接触"}


def short(iid: str) -> str:
    name = iid.split("/")[-1]
    name = re.sub(r"^内六角头螺钉 |^有效力矩型六角普通螺母 |^六角普通螺母 ", "", name)
    return re.sub(r" 钢 [\d.]+ 平的", "", name)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", help="output folder of cad2mise, or graph.json")
    ap.add_argument("--type", help="only this joint type")
    args = ap.parse_args()
    p = Path(args.out)
    g = json.loads((p / "graph.json" if p.is_dir() else p).read_text(encoding="utf-8"))
    labels = {n["id"]: n["label"].split(" (unit")[0] for n in g["nodes"]}

    def name(iid: str) -> str:  # instances without a readable name (e.g. "=>[0:1:1:15]") use their label
        s = short(iid)
        return labels[iid] if s.startswith("=>") and iid in labels else s

    by = collections.defaultdict(list)
    for j in g["joints"]:
        by[j["type"]].append(j)
    roles = {n["id"]: n["role"] for n in g["nodes"] if n.get("role")}
    if roles and not args.type:
        print("零件角色：" + "，".join(f"{name(k)} = {v}" for k, v in sorted(roles.items(), key=lambda kv: short(kv[0]))))
    for t in ["threaded", "press", "revolute", "prismatic", "bonded", "contact"]:
        if args.type and t != args.type or not by[t]:
            continue
        print(f"\n{TITLE[t]}：{len(by[t])}")
        for j in by[t]:
            els = collections.Counter(short(e).rsplit(":", 1)[0] for e in j["elements"])
            line = f"  {name(j['a'])} -> {name(j['b'])}"
            if els:
                line += "   [" + ", ".join(f"{n}×{k}" for k, n in els.items()) + "]"
            if j.get("axis"):
                line += f"   轴 {j['axis']}"
            flags = [s for s in ("已确认" if j.get("confirmed") else "", "标注" if j["source"] == "annotation" else "") if s]
            if flags:
                line += "   (" + "，".join(flags) + ")"
            if j.get("note"):
                line += f"\n      {j['note']}"
            print(line)


if __name__ == "__main__":
    main()
