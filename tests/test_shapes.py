"""Shape recognition of standard parts on the fixtures."""
from cad2mise.shapes import recognise
from cad2mise.step_io import read_step


def by_name(path):
    return {p.id.split("/")[-1]: p for p in read_step(path)}


def test_pivot_shapes(fixtures):
    parts = by_name(fixtures["pivot"])
    nut = recognise(parts["ISO 7040 - M4:1"])
    assert nut.kind == "nut" and nut.thread == 4.0          # hole drawn at the nominal size
    pin = recognise(parts["pin"])
    assert pin.kind == "pin"                                 # a head but nothing to turn it by
    assert recognise(parts["flanged bushing"]) is None       # a sleeve is not a fastener
    assert recognise(parts["link"]) is None


def test_split_bodies(fixtures):
    whole = read_step(fixtures["housing_example"])
    assert all(p.solids >= 1 for p in whole)
    assert all(p.surfaces for p in whole)
