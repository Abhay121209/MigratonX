import pytest

from migrator import testrunner as tr
from migrator.pipeline import Migration, regressions, rollback


def test_regressions_count_only_tests_that_passed_before_and_ignore_flaky():
    prev = tr.TestRun(1, passed={"a", "b", "c"})
    new = tr.TestRun(1, passed={"a"}, failed={"b": "x", "c": "y", "d": "newly visible"})
    assert regressions(prev, new) == {"b", "c"}
    assert regressions(prev, new, {"c"}) == {"b"}


def test_end_to_end_rule_fix_keeps_tests_locked_and_rolls_back(tmp_path):
    pytest.importorskip("numpy")
    proj = tmp_path / "proj"
    (proj / "pkg").mkdir(parents=True)
    (proj / "tests").mkdir()
    (proj / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (proj / "pkg" / "calc.py").write_text(
        "import numpy as np\n\n\ndef volume(d):\n    return float(np.product(d))\n", encoding="utf-8")
    test_src = "from pkg.calc import volume\n\n\ndef test_volume():\n    assert volume([2, 3, 4]) == 24.0\n"
    (proj / "tests" / "test_calc.py").write_text(test_src, encoding="utf-8")
    (proj / "pyproject.toml").write_text('[tool.pytest.ini_options]\npythonpath = ["."]\n', encoding="utf-8")
    notes = tmp_path / "notes.md"
    notes.write_text("## Removed\n- `np.product` was removed. Use `np.prod` instead.\n", encoding="utf-8")

    m = Migration(proj, "numpy", notes, provider=None, log=lambda *a: None)
    result = m.run()

    assert m.outcome == "green"
    assert "np.prod(d)" in (proj / "pkg" / "calc.py").read_text(encoding="utf-8")
    assert (proj / "tests" / "test_calc.py").read_text(encoding="utf-8") == test_src
    assert [c.method for c in m.changes] == ["changelog-rule"]

    rollback(proj, result["run_dir"].name)
    assert "np.product(d)" in (proj / "pkg" / "calc.py").read_text(encoding="utf-8")
