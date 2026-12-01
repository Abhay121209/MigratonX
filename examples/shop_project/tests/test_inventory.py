from shopkit.inventory import pack_volume, total_units


def test_pack_volume():
    assert pack_volume([2, 3, 4]) == 24.0


def test_total_units():
    assert total_units({"a": 3, "b": 4}) == 7
