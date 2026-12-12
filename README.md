# cad2mise

**cad2mise** — from a CAD assembly to *mise en place* for a human assembler: which part goes where,
in what order, with which tool, and when to check it.

[中文说明](README_CN.md)

*Mise en place* is the kitchen rule of having everything prepared and in its place before cooking
starts. cad2mise reads a STEP assembly and works out the same for assembling a product nobody has seen:
the order constraints between parts, a step plan, the tools per step and a reason for every constraint.
It is the offline half of the [Remibot collaborative assembly demo](https://peiyuwang1018.github.io/remibot/guides/assembly-demo/);
the online half (perception, task executive, the arm staging parts) reads its `assembly_plan.json`.

Status: **0.1, early.** The rules below are tested on small assemblies whose answer is known by
construction. Real assemblies with closed linkages still produce cycles (see *Known limits*).

## Install

```bash
uv venv && uv pip install -e ".[dev]"      # or: pip install -e ".[dev]"
```

Python 3.10 or newer. The CAD kernel is OpenCascade through `cadquery-ocp`; `cadquery` is only needed
to build the test assemblies. `pip install -e ".[fast]"` adds Embree (`embreex`) for ray casting,
which makes blocking analysis and checks 10–20 times faster.

## Use

```bash
cad2mise assembly.step -o out/                       # plan with defaults
cad2mise assembly.step --summary                     # list parts by kind, no planning
# one sub-assembly only, two bought units handled as one item each, an explicit base part
# (the default base is the lowest part, the largest if tied)
cad2mise gripper.step -o out/ --only "*Gripper_New:1/*" \
    --unit "*Servo:1/*" --unit "*MGN7*" --base "零部件1"
# the same from a project file, which also holds joints the CAD cannot show (glue, servo output)
cad2mise gripper.step -o out/ --config eval/gripper/config.yaml
# score a plan against a reference order written by a person
cad2mise-eval out/ eval/gripper/reference.yaml
# check a plan step by step: insertion, contact, hold, tool access, later parts (writes out/check.json)
cad2mise-check gripper.step --config eval/gripper/config.yaml --plan out/assembly_plan.json
# check an order written by hand, and write a plan the viewer can play
cad2mise-check gripper.step --config eval/gripper/config.yaml --sequence eval/gripper/sequence.yaml \
    -o out_ref/ --model out/model.glb
```

Outputs in `out/`:

| File | Content |
| --- | --- |
| `parts.json` | every solid: id, assembly path, size, volume, the item it belongs to |
| `assembly_plan.json` | items, order constraints with reasons, the reduced partial order, steps, warnings; format in [`schemas/assembly_plan.schema.json`](schemas/assembly_plan.schema.json) |
| `model.glb` | one node per item, coloured by kind (made, purchased, fastener) |
| `graph.json` | joints between parts with their source: threaded, press (candidate until confirmed), revolute, prismatic, bonded, contact |

## View the plan

`viewer/index.html` plays the plan step by step: the parts of the current step fly in from their
removal direction, earlier parts stay, later parts are faded, and the panel shows the step, the
tools and the reason for every constraint on it. It needs a local web server (browsers do not load
files from `file://`) and an internet connection for three.js:

```bash
cad2mise tests/fixtures/out/housing_example.step -o out/housing_example
python -m http.server 8000
# then open http://localhost:8000/viewer/?dir=../out/housing_example/
```

← / → change steps; drag to rotate, right-drag to pan, scroll to zoom.

## How the order is derived

Parts are first grouped into **items**, the things a person handles in one go: fasteners are recognised
from standard numbers in their names (ISO 4762, ISO 4032, DIN 912, ...), and parts matched by `--unit`
that touch each other become one bought unit (a rail with its carriages, a servo).

For each item, candidate removal directions are the six axis directions plus the axes of its
cylindrical faces. Blocking `B_d(i, j)` is tested with rays from surface samples: a sample of `i`
moving along `d` that enters `j`, or a sample of `j` moving along `-d` that enters `i`. Samples are
pulled 0.25 mm into their own part so that coincident surfaces tessellated differently (a shaft in its
bore) do not count as collisions.

Order rules (`i -> j`: `i` goes in before `j`), each kept with its reason in `constraints[].text`:

| Rule | Meaning |
| --- | --- |
| blocking | among the directions the base leaves open for `i`, `j` blocks all of them, so `j` must come off first |
| fastener | a fastener goes in after every part it touches |
| nut | a nut goes on after its screw |
| support | a part touching exactly one other part (not the base) needs that part first |
| tool | a screw goes in before a part that would sit in the space its key needs |

Fasteners join the step of the last part they depend on. Finally the reversed order is checked as a
sequence of straight removals.

## Tests

```bash
pytest
```

`tests/fixtures/build_fixtures.py` builds three STEP assemblies with CadQuery whose order is known:

| Fixture | Expected | Checks |
| --- | --- | --- |
| `housing_example` | housing → bearing → end cap → 4 screws; housing → plate → screw; the two branches independent | blocking, fastener, independence |
| `motor_bracket` | bracket → motor → {4 screws, pulley}; screws and pulley independent | fastener grouping, support, hex key per step |
| `tool_access` | base → screw → bridge | tool access |

## Known limits

- **Pairwise rules only.** Disjunctions (“remove A or B first”) and sub-assemblies are not decided;
  they show up as warnings. Use a full planner for those, for example
  [Assemble Them All](https://github.com/yunshengtian/Assemble-Them-All) or
  [ASAP](https://asap.csail.mit.edu) (not included; check their licences before vendoring).
- **Closed linkages and stacked layers.** On the Remibot gripper (101 solids, 69 fasteners) the plan
  comes out in about a minute, but parts of the finger stack form a cycle of fastener, support and tool
  constraints, and the middle links and the servo get no straight removal path in the planned order. The warnings name the parts involved.
- **Names are hints.** Fasteners and bought parts are recognised by name; parts named “Body1” get no
  semantics. Shoulder screws used as pivots (e.g. MSB04-10) count as bought parts, not fasteners.
- **No stability check yet.** A part held only by gravity is not checked against falling.

## Next

Testing on the Remibot gripper showed that 0.1 only guarantees "no geometric conflict", not "a person
would assemble it this way": parts left hanging, a rail slid in along its axis, screws grouped with
the wrong step. Version 0.2 plans forward, from the base part, one checked step at a time:

1. done: a known-answer test for the gripper and an evaluation script (M0); a relation graph of
   threaded, press, glued and moving joints (M1); a step checker for insertion along the preferred
   direction, contact, hold under gravity, graded tool access and later parts, which can move the
   mechanism (push a slide, turn the crank) to make room (M2). The hand-written gripper order passes
   it, the 0.1 plan fails 16 of 27 steps;
2. next: a forward rule planner on top of the checker, replacing the 0.1 topological sort (M3),
   then an LLM planner compared against it (M4);
3. later: closed-loop installation configurations, optional modules and parallel branches, component
   recipes (linear guide, pin joint, servo).

The analysis and the design are in the handbook (below).

## Handbook

The handbook is at <https://peiyuwang1018.github.io/cad2mise/>: quick start, the 0.1 pipeline, the
gripper findings, the 0.2 design, references and a dated work log (Chinese for now; English to
follow). Its sources are in `wiki/`; `python tools/build_wiki.py` builds it into `site/`, and
`tools/publish_wiki.sh` commits the build to the `gh-pages` branch.

## Licence

MIT, see [LICENSE](LICENSE). Do not commit real customer or vendor CAD: `.gitignore` excludes all STEP
files and the `local/` folder.
