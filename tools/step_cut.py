"""List the assembly tree of a STEP file, or cut part of it into a new STEP file.

    python tools/step_cut.py tree FILE.step [--depth 3]
    python tools/step_cut.py cut FILE.step -o OUT.step --name NAME PATTERN [PATTERN ...]
    python tools/step_cut.py cut FILE.step -o OUT.step --name NAME --ids ids.txt

Patterns are fnmatch patterns on part ids (assembly path / instance name, as cad2mise prints them);
`[` in an id must be written `[[]`. The cut keeps assembly paths, instance names and placement, so
ids in the new file are the same as in the old one.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from cad2mise.step_io import extract_step, print_tree  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("tree")
    t.add_argument("step")
    t.add_argument("--depth", type=int, default=3)
    c = sub.add_parser("cut")
    c.add_argument("step")
    c.add_argument("patterns", nargs="*")
    c.add_argument("-o", "--out", required=True)
    c.add_argument("--name", default="extract")
    c.add_argument("--ids", help="file with one exact part id per line")
    a = ap.parse_args()
    if a.cmd == "tree":
        print(print_tree(a.step, a.depth))
        return
    pats = list(a.patterns)
    if a.ids:
        pats += [ln.strip().replace("[", "[[]") for ln in Path(a.ids).read_text(encoding="utf-8").splitlines() if ln.strip()]
    print(f"wrote {extract_step(a.step, pats, a.out, a.name)} solids to {a.out}")


if __name__ == "__main__":
    main()
