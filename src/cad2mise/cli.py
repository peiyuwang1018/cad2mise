"""cad2mise FILE.step -o OUT_DIR

Reads a STEP assembly, groups fasteners and bought units, derives the order constraints and writes
parts.json, assembly_plan.json and model.glb.
"""
from __future__ import annotations

import argparse
import collections
import fnmatch
import sys

from . import __version__
from .export import write_outputs
from .plan import make_plan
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
    ap.add_argument("--version", action="version", version=f"cad2mise {__version__}")
    args = ap.parse_args(argv)

    parts = read_step(args.step)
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
    plan = make_plan(items, base=args.base, source=args.step, contact_tol=args.contact_tol)
    paths = write_outputs(args.out, items, plan)
    for st in plan["steps"]:
        print(f"  {st['index']:2d}. {st['text']['en']}" + (f"  [after {st['after']}]" if st["after"] else ""))
    for w in plan["warnings"]:
        print(f"  warning: {w}", file=sys.stderr)
    print("wrote " + ", ".join(str(p) for p in paths.values()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
