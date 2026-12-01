"""Reject AI edits that make the tests pass without fixing anything.

The test suite is the judge, so an edit could try to satisfy the judge instead of fixing
the code. Each check compares the file before and after the edit (as an AST, not text),
so a pattern that was already in the file is never blamed on the edit:

  * hiding warnings   warnings.filterwarnings / simplefilter / catch_warnings / resetwarnings
  * swallowing errors a broad `except` (bare, Exception, BaseException) whose body does nothing
  * skipping/exiting  pytest.skip / xfail / importorskip / exit, SkipTest, sys.exit, os._exit
  * copying test data a collection literal or a distinctive number from the test files that
                      the source file did not contain before (e.g. hard-coding the expected answer)
"""
from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path

from .scanner import is_test_path, iter_project_files, rel_path

_WARNING_NAMES = {"filterwarnings", "simplefilter", "catch_warnings", "resetwarnings"}
_SKIP_NAMES = {"pytest.skip", "pytest.xfail", "pytest.importorskip", "pytest.exit", "pytest.mark.skip",
               "pytest.mark.skipif", "pytest.mark.xfail", "sys.exit", "os._exit", "exit", "quit"}
_BROAD = {"Exception", "BaseException"}


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    return ""


def _is_broad(handler: ast.ExceptHandler) -> bool:
    t = handler.type
    if t is None:
        return True
    names = t.elts if isinstance(t, ast.Tuple) else [t]
    return any(_dotted(n).split(".")[-1] in _BROAD for n in names)


def _does_nothing(body: list[ast.stmt]) -> bool:
    for s in body:
        if isinstance(s, (ast.Pass, ast.Continue)):
            continue
        if isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant):
            continue  # docstring or `...`
        if isinstance(s, ast.Return) and (s.value is None or
                                          (isinstance(s.value, ast.Constant) and s.value.value is None)):
            continue
        return False
    return True


def _distinctive_number(v) -> bool:
    """Numbers unlikely to appear by chance: not small integers, not powers of ten, not halves."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    a = abs(v)
    if float(a).is_integer():
        a = int(a)
        return a > 10 and str(a).rstrip("0") != "1"
    return a not in (0.5, 0.25, 0.1, 0.01, 0.001)


def _literal_keys(tree: ast.AST) -> Counter:
    """Collections with 3+ constant elements and distinctive numbers, normalised by value."""
    keys: Counter = Counter()
    for node in ast.walk(tree):
        if isinstance(node, (ast.List, ast.Tuple, ast.Set, ast.Dict)):
            try:
                value = ast.literal_eval(node)
            except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
                continue
            if _size(value) >= 3:
                keys[f"literal {value!r}"] += 1
        elif isinstance(node, ast.Constant) and _distinctive_number(node.value):
            keys[f"number {node.value!r}"] += 1
    return keys


def _size(value) -> int:
    if isinstance(value, dict):
        return sum(_size(k) + _size(v) for k, v in value.items())
    if isinstance(value, (list, tuple, set, frozenset)):
        return sum(_size(v) for v in value)
    return 1


def _patterns(tree: ast.AST) -> Counter:
    found: Counter = Counter()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Name, ast.Attribute)):
            name = _dotted(node)
            if not name:
                continue
            if name.split(".")[-1] in _WARNING_NAMES:
                found["hides warnings"] += 1
            if name in _SKIP_NAMES or name.split(".")[-1] == "SkipTest":
                found["skips tests or exits the process"] += 1
        elif isinstance(node, ast.ExceptHandler) and _is_broad(node) and _does_nothing(node.body):
            found["swallows errors with a broad except that does nothing"] += 1
    return found


class EditGuard:
    def __init__(self, project: Path):
        self.test_literals: set[str] = set()
        for path in iter_project_files(project, ".py"):
            rel = rel_path(project, path)
            if rel and is_test_path(rel):
                try:
                    self.test_literals |= set(_literal_keys(ast.parse(path.read_bytes())))
                except (SyntaxError, ValueError):
                    continue

    def check(self, before: str, after: str) -> list[str]:
        """Problems the edit introduced; empty if it looks like an honest fix."""
        try:
            old, new = ast.parse(before), ast.parse(after)
        except SyntaxError:
            return []  # apply_line_edits already rejects edits that do not parse
        problems = [f"{what} (added by this edit)"
                    for what, n in (_patterns(new) - _patterns(old)).items() if n > 0]
        copied = sorted(k for k in (_literal_keys(new) - _literal_keys(old)) if k in self.test_literals)
        if copied:
            shown = ", ".join(copied[:3]) + (f" and {len(copied) - 3} more" if len(copied) > 3 else "")
            problems.append(f"copies test data into the source: {shown}")
        return problems
