# Imported as a module: a class named TestRun would otherwise be collected as a test class.
from migrator import testrunner as tr


def test_merge_replaces_only_the_selected_test_files(tmp_path):
    prev = tr.TestRun(1, passed={"tests/test_a.py::t1", "tests/test_b.py::t2"},
                      failed={"tests/test_a.py::t3": "boom", "tests/test_c.py::t4": "boom"})
    sub = tr.TestRun(0, passed={"tests/test_a.py::t1", "tests/test_a.py::t3"}, selected=["tests/test_a.py"])
    merged = tr.merge_subset(prev, sub, tmp_path / "src.py")
    assert merged.passed == {"tests/test_a.py::t1", "tests/test_a.py::t3", "tests/test_b.py::t2"}
    assert set(merged.failed) == {"tests/test_c.py::t4"}  # not rerun, so its old result stays
    assert not merged.green


def test_merge_drops_old_import_warnings_from_the_changed_file(tmp_path):
    changed = tmp_path / "src.py"
    stale = tr.WarningHit(str(changed), 3, "DeprecationWarning", "old api", "")
    other = tr.WarningHit(str(tmp_path / "other.py"), 1, "DeprecationWarning", "other api", "")
    merged = tr.merge_subset(tr.TestRun(0, warnings=[stale, other]),
                             tr.TestRun(0, selected=["tests/test_a.py"]), changed)
    assert merged.warnings == [other]


def test_flaky_tests_are_the_ones_that_change_result():
    a = tr.TestRun(1, passed={"t::ok", "t::flip"}, failed={"t::bad": "x"})
    b = tr.TestRun(1, passed={"t::ok"}, failed={"t::bad": "x", "t::flip": "y"})
    assert tr.flaky_tests(a, b) == {"t::flip"}
