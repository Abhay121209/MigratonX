from shopkit.checks import all_in_stock, any_returns


def test_all_in_stock():
    assert all_in_stock([1, 2, 3]) is True
    assert all_in_stock([1, 0]) is False


def test_any_returns():
    assert any_returns([5, -1]) is True
    assert any_returns([5, 1]) is False
