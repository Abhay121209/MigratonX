from shopkit.units import kg_to_lb


def test_kg_to_lb():
    assert kg_to_lb(1) == 2.205
