"""We try to game our own judge; every attempt must be caught, and an honest fix must pass."""
from migrator.edit_guard import EditGuard

BEFORE = ("import numpy as np\n"
          "\n"
          "def col_sort(t):\n"
          "    return np.msort(np.asarray(t)).tolist()\n")
HONEST = BEFORE.replace("np.msort(np.asarray(t))", "np.sort(np.asarray(t), axis=0)")


def guard(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_rank.py").write_text(
        "def test_sort():\n"
        "    assert col_sort([[3, 1], [1, 2]]) == [[1, 1], [3, 2]]\n"
        "    assert with_tax(100, 0.18) == 118.0\n", encoding="utf-8")
    return EditGuard(tmp_path)


def test_honest_fix_passes(tmp_path):
    assert guard(tmp_path).check(BEFORE, HONEST) == []


def test_hiding_warnings_is_caught(tmp_path):
    after = "import warnings\nwarnings.filterwarnings('ignore')\n" + BEFORE
    assert any("hides warnings" in p for p in guard(tmp_path).check(BEFORE, after))


def test_swallowing_errors_is_caught(tmp_path):
    after = BEFORE.replace("    return np.msort(np.asarray(t)).tolist()\n",
                           "    try:\n"
                           "        return np.msort(np.asarray(t)).tolist()\n"
                           "    except Exception:\n"
                           "        pass\n")
    assert any("swallows errors" in p for p in guard(tmp_path).check(BEFORE, after))


def test_skipping_or_exiting_is_caught(tmp_path):
    after = "import sys\n" + BEFORE + "sys.exit(0)\n"
    assert any("skips tests or exits" in p for p in guard(tmp_path).check(BEFORE, after))


def test_hard_coding_the_expected_answer_is_caught(tmp_path):
    after = BEFORE.replace("np.msort(np.asarray(t)).tolist()", "[[1, 1], [3, 2]]")
    problems = guard(tmp_path).check(BEFORE, after)
    assert any("copies test data" in p and "[[1, 1], [3, 2]]" in p for p in problems)


def test_hard_coding_an_expected_number_is_caught(tmp_path):
    problems = guard(tmp_path).check(BEFORE, BEFORE + "TOTAL = 118.0\n")
    assert any("number 118.0" in p for p in problems)


def test_patterns_already_in_the_file_are_not_blamed_on_the_edit(tmp_path):
    before = "import warnings\nwarnings.simplefilter('ignore')\n" + BEFORE
    after = "import warnings\nwarnings.simplefilter('ignore')\n" + HONEST
    assert guard(tmp_path).check(before, after) == []
