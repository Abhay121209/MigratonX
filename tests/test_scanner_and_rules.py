from migrator.changelog import Rule
from migrator.rules_fixer import rename_in_file
from migrator.scanner import is_test_path, scan_file

RULES = {
    "product": Rule("product", "prod", "removed", "np.product -> np.prod", 1),
    "row_stack": Rule("row_stack", "vstack", "deprecated", "np.row_stack -> np.vstack", 2),
}
SRC = ("import numpy as np\n"
       "from numpy import row_stack\n"
       "\n"
       "x = np.product([1, 2])\n"
       "y = 'np.product in a string is not code'\n")


def write(tmp_path):
    path = tmp_path / "mod.py"
    path.write_bytes(SRC.encode("utf-8"))
    return path


def test_scanner_finds_exact_positions(tmp_path):
    sites = scan_file(write(tmp_path), "mod.py", "numpy", RULES)
    assert [(s.line, s.old, s.kind) for s in sites] == [(2, "row_stack", "import"), (4, "product", "attribute")]
    attr = sites[1]
    assert SRC.splitlines()[3].encode("utf-8")[attr.col:attr.end_col] == b"product"


def test_renames_code_but_not_strings(tmp_path):
    path = write(tmp_path)
    changes = rename_in_file(path, scan_file(path, "mod.py", "numpy", RULES))
    text = path.read_bytes().decode("utf-8")
    assert "from numpy import vstack as row_stack" in text
    assert "x = np.prod([1, 2])" in text
    assert "'np.product in a string is not code'" in text
    assert [c[0] for c in changes] == [2, 4]


def test_other_modules_are_not_touched(tmp_path):
    path = tmp_path / "other.py"
    path.write_bytes(b"import mylib as np\nx = np.product(1)\n")
    assert scan_file(path, "other.py", "numpy", RULES) == []


def test_test_paths():
    for rel in ("tests/test_x.py", "pkg/test_utils.py", "conftest.py", "pkg/x_test.py", "tests/helpers.py"):
        assert is_test_path(rel), rel
    for rel in ("pkg/contest.py", "pkg/latest.py", "src/app.py"):
        assert not is_test_path(rel), rel
