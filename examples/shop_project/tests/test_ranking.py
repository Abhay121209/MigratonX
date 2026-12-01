from shopkit.ranking import sort_by_column


def test_sort_by_column():
    assert sort_by_column([[3, 1], [1, 2], [2, 0]]) == [[1, 0], [2, 1], [3, 2]]
