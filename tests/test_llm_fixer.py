import pytest

from migrator.detector import Finding
from migrator.llm_fixer import LineEdit, apply_line_edits, fit_prompt, parse_edits

SRC = b"def f(a):\n    return old(a)\n"


def test_parse_edits_strips_code_fences_and_path_prefix():
    edits, why = parse_edits('```json\n{"edits": [{"file": "./pkg/a.py", "line": 3, "old": "x", '
                             '"new": "y"}], "explanation": "why"}\n```')
    assert edits == [LineEdit("pkg/a.py", 3, "x", "y")]
    assert why == "why"


def test_parse_edits_rejects_empty_answer():
    with pytest.raises(ValueError):
        parse_edits('{"edits": []}')


def test_apply_keeps_the_line_indentation(tmp_path):
    path = tmp_path / "m.py"
    path.write_bytes(SRC)
    applied = apply_line_edits(path, [LineEdit("m.py", 2, "return old(a)", "return new(a)")])
    assert path.read_bytes() == b"def f(a):\n    return new(a)\n"
    assert applied == [(2, "    return old(a)", "    return new(a)")]


def test_apply_accepts_either_multiline_indent_style(tmp_path):
    path = tmp_path / "m.py"
    path.write_bytes(SRC)
    apply_line_edits(path, [LineEdit("m.py", 2, "return old(a)", "b = new(a)\n    return b")])
    assert path.read_bytes() == b"def f(a):\n    b = new(a)\n    return b\n"


def test_apply_rejects_a_line_that_does_not_match(tmp_path):
    path = tmp_path / "m.py"
    path.write_bytes(SRC)
    with pytest.raises(ValueError, match="does not match"):
        apply_line_edits(path, [LineEdit("m.py", 2, "return other(a)", "return new(a)")])
    assert path.read_bytes() == SRC


def test_apply_rejects_broken_syntax_and_leaves_file_alone(tmp_path):
    path = tmp_path / "m.py"
    path.write_bytes(SRC)
    with pytest.raises(ValueError, match="syntax error"):
        apply_line_edits(path, [LineEdit("m.py", 2, "return old(a)", "return (")])
    assert path.read_bytes() == SRC


def test_prompt_is_trimmed_to_fit_a_small_model():
    text = "\n".join(f"x{i} = {i}" for i in range(150))
    args = ("numpy", "2.0", "m.py", text, [Finding("m.py", 75, names=["old"])], {},
            [("tests/test_m.py::t", "E   boom\n" * 500)], None)
    full, level_full = fit_prompt(100_000, *args)
    small, level_small = fit_prompt(1_000, *args)
    assert level_full == 0
    assert level_small > 0
    assert len(small) < len(full)
