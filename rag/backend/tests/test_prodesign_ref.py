from app.prodesign_ref import ref_level_label, ref_segment_depth


def test_ref_segment_depth():
    assert ref_segment_depth("2.1.1.3.2.2.1") == 7
    assert ref_segment_depth("2.1") == 2
    assert ref_segment_depth("") is None
    assert ref_segment_depth(None) is None


def test_ref_level_label_from_depth():
    assert ref_level_label(None, "2.1.1.3.2.2.1") == "Measured item"
    assert ref_level_label(None, "2.1.1.3") == "Location"
    assert ref_level_label("measured_item", "x") == "Measured item"


def test_prefers_db_level_over_depth():
    assert ref_level_label("system", "2.1.1.3.2") == "System"
