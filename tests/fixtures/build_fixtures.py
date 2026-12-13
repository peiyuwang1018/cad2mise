"""Build the STEP test assemblies whose assembly order is known by construction.

    python tests/fixtures/build_fixtures.py [out_dir]

Needs cadquery (pip install "cad2mise[dev]"). All dimensions in mm.
"""
import sys
from pathlib import Path

import cadquery as cq
import numpy as np


def screw(d, length, head_d, head_h):
    """Socket head screw along -z: head on top (z in [0, head_h]), shank below (z in [-length, 0])."""
    head = cq.Workplane("XY").circle(head_d / 2).extrude(head_h)
    shank = cq.Workplane("XY").circle(d / 2).extrude(-length)
    return head.union(shank)


def housing_example():
    """Figure 2 of the handbook page: housing, bearing, end cap with 4 screws, side plate with 1 screw.

    Expected order (i -> j: i before j): housing -> bearing -> end_cap -> 4 cap screws;
    housing -> plate -> plate screw; no relation between the two branches.
    """
    housing = (cq.Workplane("XY").box(60, 60, 40, centered=(True, True, False))
               .faces(">Z").workplane().hole(30, 25))
    for x in (-22, 22):
        for y in (-22, 22):
            housing = housing.cut(cq.Workplane("XY").center(x, y).circle(1.5).extrude(40))
    housing = housing.cut(cq.Workplane("YZ").center(0, 20).circle(1.5).extrude(40))  # plate screw hole, +x side
    bearing = (cq.Workplane("XY").circle(15).circle(7.5).extrude(10)).translate((0, 0, 30))
    cap = cq.Workplane("XY").box(60, 60, 4, centered=(True, True, False)).translate((0, 0, 40))
    for x in (-22, 22):
        for y in (-22, 22):
            cap = cap.cut(cq.Workplane("XY").center(x, y).circle(1.5).extrude(50))
    plate = cq.Workplane("YZ").rect(30, 20).extrude(3).translate((30, 0, 20))
    plate = plate.cut(cq.Workplane("YZ").center(0, 20).circle(1.5).extrude(40))
    a = cq.Assembly(name="housing_example")
    a.add(housing, name="housing")
    a.add(bearing, name="bearing")
    a.add(cap, name="end_cap")
    i = 1
    for x in (-22, 22):
        for y in (-22, 22):
            a.add(screw(3, 12, 5.5, 3).translate((x, y, 44)), name=f"ISO 4762 - M3 x 12:{i}")
            i += 1
    side = screw(3, 10, 5.5, 3).rotate((0, 0, 0), (0, 1, 0), 90).translate((33, 0, 20))
    a.add(side, name="ISO 4762 - M3 x 10:1")
    a.add(plate, name="plate")
    return a


def motor_bracket():
    """NEMA 17 style motor on an L bracket with 4 screws and a timing pulley.

    Expected order: bracket -> motor -> {4 screws, pulley}; screws and pulley independent.
    """
    base = cq.Workplane("XY").box(60, 50, 4, centered=(True, False, False))
    wall = cq.Workplane("XZ").rect(60, 60, centered=(True, False)).extrude(-4)  # y in [0, 4], z in [0, 60]
    bracket = base.union(wall)
    bracket = bracket.cut(cq.Workplane("XZ").center(0, 30).circle(11.5).extrude(-10))
    for x in (-15.5, 15.5):
        for z in (14.5, 45.5):
            bracket = bracket.cut(cq.Workplane("XZ").center(x, z).circle(1.6).extrude(-10))
    motor = cq.Workplane("XZ").rect(42, 42).extrude(40).translate((0, 4, 30))  # behind the wall: y in [4, 44]
    motor = motor.translate((0, 40, 0))  # extrude(40) on XZ goes to -y; move to y in [4, 44]
    shaft = cq.Workplane("XZ").center(0, 30).circle(2.5).extrude(24).translate((0, 4, 0))  # y in [-20, 4]
    motor = motor.union(shaft)
    for x in (-15.5, 15.5):
        for z in (14.5, 45.5):
            motor = motor.cut(cq.Workplane("XZ").center(x, z).circle(1.5).extrude(-10).translate((0, 4, 0)))
    pulley = (cq.Workplane("XZ").center(0, 30).circle(8).extrude(8)
              .union(cq.Workplane("XZ").center(0, 30).circle(6).extrude(14))
              .cut(cq.Workplane("XZ").center(0, 30).circle(2.5).extrude(14))).translate((0, -4, 0))
    a = cq.Assembly(name="motor_bracket")
    a.add(bracket, name="bracket")
    a.add(motor, name="motor")
    i = 1
    for x in (-15.5, 15.5):
        for z in (14.5, 45.5):
            s = screw(3, 8, 5.5, 3).rotate((0, 0, 0), (1, 0, 0), 90).translate((x, 0, z))  # head in front of the wall
            a.add(s, name=f"ISO 4762 - M3 x 8:{i}")
            i += 1
    a.add(pulley, name="GT2 pulley 20T")
    return a


def tool_access():
    """A screw under a bridge: parts do not block each other, but the hex key cannot reach.

    Expected order: base -> screw -> bridge.
    """
    base = cq.Workplane("XY").box(60, 30, 10, centered=(True, True, False)).cut(
        cq.Workplane("XY").circle(1.5).extrude(10))
    bridge = (cq.Workplane("XY").box(50, 20, 25, centered=(True, True, False))
              .cut(cq.Workplane("XY").box(30, 20, 20, centered=(True, True, False)))).translate((0, 0, 10))
    a = cq.Assembly(name="tool_access")
    a.add(base, name="base")
    a.add(screw(3, 8, 5.5, 3).translate((0, 0, 10)), name="ISO 4762 - M3 x 8:1")
    a.add(bridge, name="bridge")
    return a


def pivot():
    """A link on a pin: a bushing pressed into the base plate, the pin through bushing and link, a nut.

    Expected joints: press (bushing in base), revolute (base and link, through pin and bushing).
    """
    base = cq.Workplane("XY").box(40, 20, 6, centered=(True, True, False)).faces(">Z").workplane().hole(8)
    bushing = cq.Workplane("XY").circle(4).circle(2).extrude(6)
    link = (cq.Workplane("XY").box(30, 12, 4, centered=(True, True, False))
            .faces(">Z").workplane().hole(4)).translate((0, 0, 6))
    pin = (cq.Workplane("XY").circle(2).extrude(14).translate((0, 0, -2))
           .union(cq.Workplane("XY").circle(3.5).extrude(2).translate((0, 0, -4))))
    nut = cq.Workplane("XY").polygon(6, 7).circle(2).extrude(2.4).translate((0, 0, 10))
    a = cq.Assembly(name="pivot")
    a.add(base, name="base")
    a.add(bushing, name="flanged bushing")
    a.add(link, name="link")
    a.add(pin, name="pin")
    a.add(nut, name="ISO 7040 - M4:1")
    return a


def slide():
    """A carriage on a rail (one bought unit, --unit "rail*") and a plate screwed to the carriage.

    Expected joints: threaded (plate on carriage), prismatic (plate along the rail, x).
    """
    rail = cq.Workplane("XY").box(100, 8, 6, centered=(True, True, False))
    carriage = (cq.Workplane("XY").box(20, 16, 10, centered=(True, True, False))
                .cut(cq.Workplane("XY").box(20, 8, 6, centered=(True, True, False))))
    carriage = carriage.cut(cq.Workplane("XY").center(0, 5).circle(1).extrude(10))
    plate = (cq.Workplane("XY").box(30, 24, 3, centered=(True, True, False)).translate((0, 0, 10))
             .cut(cq.Workplane("XY").center(0, 5).circle(1).extrude(20)))
    a = cq.Assembly(name="slide")
    a.add(rail, name="rail")
    a.add(carriage, name="rail carriage")
    a.add(plate, name="plate")
    a.add(screw(2, 6, 3.8, 2).translate((0, 5, 13)), name="ISO 4762 - M2 x 6:1")
    return a


def nuts():
    """Three M3 nuts on M3 screws through a plate. Hexagons are 5.5 mm across flats (ISO 4032 M3).
    "ISO 7040 - M3:1" has its hole at the minor diameter, Ø2.46, which is also within 2 % of M2.5;
    "nut a" is unnamed with the same geometry; "nut b" is unnamed with a Ø2.0 hole that fits neither
    the flats nor its screw."""
    plate = cq.Workplane("XY").box(60, 20, 4, centered=(True, True, False))
    for x in (-20, 0, 20):
        plate = plate.cut(cq.Workplane("XY").center(x, 0).circle(1.6).extrude(4))
    a = cq.Assembly(name="nuts")
    a.add(plate, name="plate")
    flats = 5.5 / np.cos(np.radians(30))
    for x, hole, name in ((-20, 2.46, "ISO 7040 - M3:1"), (0, 2.46, "nut a"), (20, 2.0, "nut b")):
        a.add(screw(3, 8, 5.5, 3).translate((x, 0, 4)), name=f"ISO 4762 - M3 x 8:{int(x) + 30}")
        nut = cq.Workplane("XY").polygon(6, flats).circle(hole / 2).extrude(2.4).translate((x, 0, -2.4))
        a.add(nut, name=name)
    return a


FIXTURES = {"housing_example": housing_example, "motor_bracket": motor_bracket, "tool_access": tool_access,
            "pivot": pivot, "slide": slide, "nuts": nuts}


def build(out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = {}
    for name, fn in FIXTURES.items():
        p = out / f"{name}.step"
        fn().export(str(p))
        paths[name] = p
    return paths


if __name__ == "__main__":
    for name, p in build(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent / "out").items():
        print(name, p)
