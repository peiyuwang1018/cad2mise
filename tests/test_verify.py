import numpy as np

from cad2mise.verify import Geometry, default_tool, verify_tool, verify_translation


def test_translation_sweep_is_continuous(fixtures):
    """The cap screw under the bridge can leave upwards only until its head meets the roof (the
    roof's underside is at z = 30, the head's top at z = 13): free travel 17 mm, then blocked."""
    geo = Geometry(fixtures["tool_access"])
    screw = next(i for i in geo.leaves if "M3 x 8" in i)
    others = [i for i in geo.leaves if i != screw]
    r = verify_translation(geo, screw, [0, 0, 1], others, 30.0)
    assert r["status"] == "infeasible" and abs(r["free_travel_mm"] - 17.0) < 0.1
    assert r["evidence"]["level"] == "L2" and "scope" in r
    r = verify_translation(geo, screw, [0, 0, 1], others, 15.0)
    assert r["status"] == "feasible"
    # the base plate the screw goes into overlaps it where it sits: a mate, skipped
    base = next(i for i in geo.leaves if i.endswith("base") or "/base" in i)
    assert base in r["mates_skipped"] or not r["blockers"]


def test_tool_envelope(fixtures):
    """A straight hex key on the same screw reaches the roof of the bridge."""
    geo = Geometry(fixtures["tool_access"])
    screw = next(i for i in geo.leaves if "M3 x 8" in i)
    others = [i for i in geo.leaves if i != screw]
    key = default_tool("hexkey", 2.5, 3.0)
    assert key["assumed"]
    r = verify_tool(geo, screw, [0, 0, 1], key, others, exclude=[])
    assert r["status"] == "infeasible" and any("bridge" in b for b in r["blockers_mm3"])
    short = dict(key, len=10.0)
    assert verify_tool(geo, screw, [0, 0, 1], short, others, exclude=[])["status"] == "feasible"
    assert np.isclose(key["od"], 2.5 / np.cos(np.radians(30)), atol=0.01)
