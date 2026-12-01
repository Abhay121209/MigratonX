from statkit.aggregate import all_positive, any_negative, running_product, total_product


def test_total_product():
    assert total_product([1, 2, 3, 4]) == 24.0


def test_running_product():
    assert running_product([1, 2, 3]) == [1, 2, 6]


def test_all_positive():
    assert all_positive([1, 2])
    assert not all_positive([1, -2])


def test_any_negative():
    assert any_negative([1, -2])
    assert not any_negative([1, 2])
