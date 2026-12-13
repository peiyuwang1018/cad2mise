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


def test_nut_size_from_flats_hole_name_and_screw(fixtures):
    """An M3 nut drawn with its hole at the minor diameter (Ø2.46) is M3, not M2.5: the hole allows
    both, the 5.5 mm flats only M3. A hole that fits neither the flats nor the screw stays uncertain."""
    from cad2mise.check import load_world
    from cad2mise.shapes import nut_size
    size, evidence, uncertain = nut_size(5.5, 2.46)
    assert size == 3.0 and not uncertain
    assert 2.5 in evidence[1][1] and 3.0 in evidence[1][1]       # the hole alone is ambiguous
    w = load_world(str(fixtures["nuts"]), {})
    by_label = {it.label: it for it in w.items}
    assert by_label["ISO 7040 - M3"].fastener.thread == 3.0
    assert not by_label["ISO 7040 - M3"].fastener.size_uncertain
    assert by_label["nut a"].fastener.thread == 3.0              # flats and the M3 screw agree
    nut_b = by_label["nut b"].fastener
    assert nut_b.thread == 3.0 and nut_b.size_uncertain          # Ø2.0 hole contradicts flats and screw
    assert any(what.startswith("on ") for what, _ in nut_b.size_evidence)
