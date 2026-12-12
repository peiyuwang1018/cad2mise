"""cad2mise FILE.step -o OUT_DIR

Reads a STEP assembly, groups fasteners and bought units, finds the joints between parts (relation
graph), derives the order constraints and writes parts.json, graph.json, assembly_plan.json and model.glb.
A project config (YAML) can hold --only, --unit and --base, and the joints a person knows about.
"""
from __future__ import annotations

import argparse
import collections
import fnmatch
import json
import sys
from pathlib import Path

from . import __version__
from .export import write_outputs
from .plan import make_plan
from .relations import analyse, annotate, to_json
from .semantics import build_items
from .step_io import read_step


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="cad2mise", description=__doc__.splitlines()[0])
    ap.add_argument("step", help="STEP assembly file")
    ap.add_argument("-o", "--out", default="out", help="output directory (default: out)")
    ap.add_argument("--base", help="id or label of the base part (default: the lowest part, largest if tied)")
    ap.add_argument("--unit", action="append", default=[], metavar="PATTERN",
                    help='parts to merge into bought units, shell pattern on part ids, e.g. "Servo:1/*" or "MGN7*"; '
                         "touching matches form one unit; repeatable")
    ap.add_argument("--only", action="append", default=[], metavar="PATTERN",
                    help='keep only parts whose id matches, e.g. "*Gripper_New:1/*"; repeatable')
    ap.add_argument("--summary", action="store_true", help="only list the parts by kind, no planning")
    ap.add_argument("--contact-tol", type=float, default=0.2, help="contact tolerance in mm (default 0.2)")
    ap.add_argument("--config", help="project YAML: only, unit, base, and annotated joints (see eval/gripper/config.yaml)")
    ap.add_argument("--version", action="version", version=f"cad2mise {__version__}")
    args = ap.parse_args(argv)
    config = {}
    if args.config:
        import yaml
        config = yaml.safe_load(Path(args.config).read_text(encoding="utf-8")) or {}
        args.only = args.only or config.get("only", [])
        args.unit = args.unit or config.get("unit", [])
        args.base = args.base or config.get("base")

    parts = read_step(args.step, split=config.get("split", []))
    if args.only:
        parts = [p for p in parts if any(fnmatch.fnmatch(p.id, pat) for pat in args.only)]
        if not parts:
            ap.error("--only matched no part")
    items = build_items(parts, args.unit, args.contact_tol)
    kinds = collections.Counter(it.kind for it in items)
    print(f"{len(parts)} parts -> {len(items)} items: " + ", ".join(f"{v} {k}" for k, v in sorted(kinds.items())))
    if args.summary:
        labels = collections.Counter((it.kind, it.label) for it in items)
        for (kind, label), c in sorted(labels.items()):
            print(f"  {kind:9s} {c:3d} × {label}")
        return 0
    rel = annotate(analyse(items, args.contact_tol), items, config)
    kinds_j = collections.Counter(j.type for j in rel["joints"])
    print("joints: " + ", ".join(f"{v} {k}" for k, v in sorted(kinds_j.items())))
    plan = make_plan(items, base=args.base, source=args.step, contact_tol=args.contact_tol)
    paths = write_outputs(args.out, items, plan)
    graph_path = Path(args.out) / "graph.json"
    graph_path.write_text(json.dumps(to_json(rel, items), ensure_ascii=False, indent=1), encoding="utf-8")
    paths["graph"] = graph_path
    for st in plan["steps"]:
        print(f"  {st['index']:2d}. {st['text']['en']}" + (f"  [after {st['after']}]" if st["after"] else ""))
    for w in plan["warnings"]:
        print(f"  warning: {w}", file=sys.stderr)
    print("wrote " + ", ".join(str(p) for p in paths.values()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
