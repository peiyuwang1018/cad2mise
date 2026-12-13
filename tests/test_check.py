"""M2 checker on the fixtures: orders that work pass, orders that cannot be built are caught."""
import numpy as np

from cad2mise.check import check_sequence, load_world, steps_from_sequence


def run(path, seq, config=None):
    w = load_world(path, config or {})
    return w, check_sequence(w, steps_from_sequence(w, {"sequence": seq}))


def checks(result, step, kind):
    return [m for m in result["steps"][step - 1]["checks"] if m["check"] == kind]


def test_housing_good_order(fixtures):
    _, r = run(fixtures["housing_example"], ["*housing", "*bearing", "*end_cap", "*plate"])
    assert r["summary"]["error_steps"] == 0
    assert len(r["steps"][2]["fasteners"]) == 4             # the cap screws go in with the cap
    assert r["steps"][2]["direction"] == [0.0, 0.0, 1.0]    # cap from above: axis of its screws
    assert checks(r, 3, "hold")[0]["text"]["en"] == "fixed"


def test_housing_cap_before_bearing(fixtures):
    _, r = run(fixtures["housing_example"], ["*housing", "*end_cap", "*bearing", "*plate"])
    assert any(m["level"] == "error" for m in checks(r, 2, "lookahead"))   # the cap shuts the bearing out
    assert checks(r, 3, "insert")[0]["level"] == "error"


def test_pivot_group_and_nut(fixtures):
    _, r = run(fixtures["pivot"], ["*base", "*flanged bushing", {"group": ["*link", "*pin"]}], {"base": "base"})
    assert r["summary"]["error_steps"] == 0
    last = r["steps"][-1]
    assert any("ISO 7040" in f for f in last["fasteners"])   # the nut follows the pin
    assert all(m["level"] != "warn" for m in checks(r, 3, "hold"))   # link and pin turn as designed


def test_pivot_bushing_after_pin(fixtures):
    _, r = run(fixtures["pivot"], ["*base", "*link", "*pin", "*flanged bushing"], {"base": "base"})
    assert checks(r, 4, "insert")[0]["level"] == "error"


def test_slide_moves(fixtures):
    w, r = run(fixtures["slide"], ["rail*", "*plate"], {"unit": ["rail*"]})
    assert r["summary"]["error_steps"] == 0
    assert "meant to move" in checks(r, 2, "hold")[0]["text"]["en"]
    S = {k for k in w.solid} | set(w.needs)
    cl = w.motion_clusters(S)
    assert len(cl) == 1 and abs(abs(cl[0]["axis"][0]) - 1) < 1e-3   # the plate slides along x


def test_three_valued_status(fixtures):
    """Every check carries a status and the evidence it rests on; preferences are named terms. A
    tool found blocked only by the sampled screen is 'unknown' (and blocks the planner by default),
    not 'infeasible'."""
    from cad2mise.check import _judge
    w = load_world(str(fixtures["housing_example"]), {})
    r = check_sequence(w, steps_from_sequence(w, {"sequence": ["*housing", "*bearing", "*end_cap", "*plate"]}))
    for st in r["steps"]:
        assert st["status"] in ("feasible", "unknown", "infeasible")
        for m in st["checks"]:
            assert m["status"] in ("feasible", "unknown", "infeasible") and m["evidence"]["level"] in ("L0", "L1")
    assert sum(r["summary"]["feasibility"].values()) == len(r["steps"])
    m = {"check": "tool", "level": "error", "text": {}, "data": {"no_access": ["x"]}}
    _judge(m, w)
    assert m["status"] == "unknown" and m["blocking"]
    m = {"check": "hold", "level": "warn", "text": {}}
    _judge(m, w)
    assert m["status"] == "feasible" and m["prefs"][0]["kind"] == "curable"
