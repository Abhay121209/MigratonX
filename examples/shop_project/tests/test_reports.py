from shopkit.reports import summary


def test_summary():
    assert summary([100, 50], [1.1, 1.2], 0.1) == {"total": 165.0, "growth": 1.32}
