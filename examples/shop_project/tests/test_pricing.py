from shopkit.pricing import round_price, with_tax


def test_round_price():
    assert round_price(19.999) == 20.0


def test_with_tax():
    assert with_tax(100, 0.18) == 118.0
