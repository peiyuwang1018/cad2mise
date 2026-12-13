"""Scoring a plan against a reference."""
from cad2mise.evaluate import evaluate

REFERENCE = {"stages": [
    {"id": "base", "items": ["base"], "after": []},
    {"id": "a", "items": ["a"], "after": ["base"], "removal": [0, 0, 1]},
    {"id": "b", "items": ["b"], "after": ["a"]},
]}


def plan(order, touches, removal=None):
    items = [{"id": i, "kind": "made", "touches": touches.get(i, []),
              **({"removal_direction": removal[i]} if removal and i in removal else {})} for i in order]
    steps = [{"index": k + 1, "item": i, "fasteners": []} for k, i in enumerate(order)]
    return {"items": items, "steps": steps}


def test_good_order():
    r = evaluate(plan(["base", "a", "b"], {"base": ["a"], "a": ["base", "b"], "b": ["a"]}, {"a": [0, 0, 1]}), REFERENCE)
    assert r["order"]["violations"] == 0 and r["order"]["pairs"] == 3
    assert r["floating"]["count"] == 0 and r["directions"]["wrong"] == 0


def test_floating_and_wrong_order():
    r = evaluate(plan(["base", "b", "a"], {"base": ["a"], "a": ["base", "b"], "b": ["a"]}, {"a": [1, 0, 0]}), REFERENCE)
    assert r["order"]["violations"] == 1                       # b before a
    assert [s["step"] for s in r["floating"]["steps"]] == [2]  # b touches nothing fitted yet
    assert r["directions"]["wrong"] == 1


def test_direct_transitive_and_fasteners():
    """b fitted before base breaks base->a? no; it breaks a->b (direct) and base->b (through the
    closure). A screw missing from the steps, or fitted before the part it fastens, is reported."""
    p = plan(["b", "base", "a"], {"base": ["a"], "a": ["base", "b"], "b": ["a"]})
    r = evaluate(p, REFERENCE)
    assert r["order"]["violations"] == 2 and r["order"]["direct"] == 1 and r["order"]["transitive"] == 1
    p = plan(["base", "a", "b"], {"base": ["a"], "a": ["base", "b"], "b": ["a"]})
    p["items"] += [{"id": "s1", "kind": "fastener", "touches": ["a", "b"], "fastens": ["a", "b"]},
                   {"id": "s2", "kind": "fastener", "touches": ["a"], "fastens": ["a"]}]
    p["steps"][1]["fasteners"] = ["s1"]                       # s1 with a, but it also fastens b (step 3)
    r = evaluate(p, REFERENCE)
    assert r["fasteners"]["missing"] == ["s2"]
    assert [e["fastener"] for e in r["fasteners"]["before_their_parts"]] == ["s1"]
