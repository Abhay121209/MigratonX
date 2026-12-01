from shopkit.sales import growth_curve, total


def test_growth_curve():
    assert growth_curve([1.5, 2.0]) == [1.5, 3.0]


def test_total():
    assert total([1, 2, 3.5]) == 6.5
