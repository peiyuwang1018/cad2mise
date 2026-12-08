from cad2mise.semantics import classify_fastener, is_purchased


def test_screw_from_a_fusion_name():
    f = classify_fastener("内六角头螺钉 ISO 4762 - M2 x 6 钢 4.6 平的")
    assert (f.type, f.thread, f.length, f.standard, f.tool) == ("screw", 2.0, 6.0, "ISO 4762", "hex key 1.5 mm")


def test_lock_nut():
    f = classify_fastener("有效力矩型六角普通螺母 ISO 7040 - M3 钢 6 平的")
    assert (f.type, f.thread, f.length) == ("nut", 3.0, None)


def test_not_a_fastener():
    assert classify_fastener("Finger_Base") is None
    assert classify_fastener("MGN7C") is None


def test_purchased_by_name():
    for name in ("MGN7C", "MSB04-10", "5909K1", "ISO 4762 - M3 x 12", "deep groove bearing 625"):
        assert is_purchased(name), name
    for name in ("Finger_Base", "Link2", "零部件4"):
        assert not is_purchased(name), name
