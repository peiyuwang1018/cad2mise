"""End-to-end checks on assemblies whose order is known by construction (tests/fixtures)."""
import json
from pathlib import Path

import pytest

from cad2mise.plan import make_plan
from cad2mise.semantics import build_items
from cad2mise.step_io import read_step

SCHEMA = Path(__file__).parents[1] / "schemas" / "assembly_plan.schema.json"


def plan_for(path):
    return make_plan(build_items(read_step(path)), source=path)


def closure(plan):
    succ = {}
    for a, b in plan["order"]:
        succ.setdefault(a, set()).add(b)
    def reach(a):
        seen, stack = set(), list(succ.get(a, ()))
        while stack:
            x = stack.pop()
            if x not in seen:
                seen.add(x)
                stack.extend(succ.get(x, ()))
        return seen
    return reach


def valid(plan):
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.validate(plan, json.loads(SCHEMA.read_text()))


def test_housing_example(fixtures):
    plan = plan_for(fixtures["housing_example"])
    valid(plan)
    reach = closure(plan)
    assert plan["base"] == "housing"
    assert "end_cap" in reach("bearing")                       # the cap blocks the bearing's only way out
    assert all(f"ISO 4762 - M3 x 12:{i}" in reach("end_cap") for i in range(1, 5))
    assert "ISO 4762 - M3 x 10:1" in reach("plate")
    assert "plate" not in reach("bearing") and "bearing" not in reach("plate")   # independent branches
    kinds = {(c["before"], c["after"]): c["kind"] for c in plan["constraints"]}
    assert kinds[("bearing", "end_cap")] == "blocking"
    assert not plan["warnings"]


def test_motor_bracket(fixtures):
    plan = plan_for(fixtures["motor_bracket"])
    valid(plan)
    reach = closure(plan)
    assert plan["base"] == "bracket"
    screws = [f"ISO 4762 - M3 x 8:{i}" for i in range(1, 5)]
    assert all(s in reach("motor") for s in screws)
    assert "GT2 pulley 20T" in reach("motor")                  # the pulley rests only on the shaft
    assert all("GT2 pulley 20T" not in reach(s) and s not in reach("GT2 pulley 20T") for s in screws)
    step2 = plan["steps"][1]
    assert step2["item"] == "motor" and len(step2["fasteners"]) == 4 and step2["tools"] == ["hex key 2.5 mm"]
    assert not plan["warnings"]


def test_tool_access(fixtures):
    plan = plan_for(fixtures["tool_access"])
    valid(plan)
    kinds = {(c["before"], c["after"]): c["kind"] for c in plan["constraints"]}
    assert kinds[("ISO 4762 - M3 x 8:1", "bridge")] == "tool"  # the key cannot reach under the bridge
    assert not plan["warnings"]
