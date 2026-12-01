from statkit.geometry import area_under, sort_columns, stack_rows


def test_area_under():
    assert area_under([0, 1, 2]) == 2.0


def test_stack_rows():
    assert stack_rows([1, 2], [3, 4]) == [[1, 2], [3, 4]]


def test_sort_columns():
    assert sort_columns([[3, 1], [1, 2], [2, 0]]) == [[1, 0], [2, 1], [3, 2]]
