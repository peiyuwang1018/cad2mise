"""Joints found on the fixtures, whose connections are known by construction."""
from cad2mise.relations import analyse
from cad2mise.semantics import build_items
from cad2mise.step_io import read_step


def joints_for(path, units=None):
    items = build_items(read_step(path), units)
    rel = analyse(items)
    label = [it.label for it in items]
    return {(j.type, label[j.a], label[j.b]): j for j in rel["joints"]}, rel, label


def test_housing_joints(fixtures):
    joints, _, label = joints_for(fixtures["housing_example"])
    cap = joints[("threaded", "end_cap", "housing")]          # head on the cap, thread in the housing
    assert len(cap.elements) == 4
    assert len(joints[("threaded", "plate", "housing")].elements) == 1
    assert ("press", "bearing", "housing") in joints           # a ring in a hole of the same size: candidate
    assert not joints[("press", "bearing", "housing")].confirmed


def test_shaft_hub_is_a_fit_to_confirm(fixtures):
    joints, _, _ = joints_for(fixtures["motor_bracket"])
    assert len(joints[("threaded", "bracket", "motor")].elements) == 4
    hub = next(j for k, j in joints.items() if k[0] == "contact" and {"motor", "GT2 pulley 20T"} == set(k[1:]))
    assert "cylindrical fit" in hub.note


def test_pivot(fixtures):
    joints, rel, label = joints_for(fixtures["pivot"])
    assert ("press", "flanged bushing", "base") in joints
    rev = next(j for k, j in joints.items() if k[0] == "revolute")
    assert {label[rev.a], label[rev.b]} == {"base", "link"}
    assert {"pin", "flanged bushing", "ISO 7040 - M4"} <= {label[e] for e in rev.elements}
    assert rev.axis is not None and abs(abs(rev.axis[2]) - 1) < 1e-3


def test_slide(fixtures):
    joints, _, label = joints_for(fixtures["slide"], ["rail*"])
    pri = next(j for k, j in joints.items() if k[0] == "prismatic")
    assert label[pri.a] == "plate"
    assert abs(abs(pri.axis[0]) - 1) < 1e-2                    # along the rail
    assert any(k[0] == "threaded" and k[1] == "plate" for k in joints)
