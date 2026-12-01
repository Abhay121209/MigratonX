"""Find uses of changelog-listed names in project source with `ast`.

Scope: module-level attributes reached through `import lib [as x]` and names
imported with `from lib import name`. No type inference.
"""
from __future__ import annotations

import ast
import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .changelog import Rule

EXCLUDED_DIRS = {
    ".migrate", ".git", ".hg", ".venv", "venv", "env", "__pycache__", "build", "dist",
    ".tox", ".nox", ".pytest_cache", ".mypy_cache", "site-packages", "node_modules",
    "vendor", "third_party",  # vendored libraries: never ours to edit
}


@dataclass
class Site:
    file: str            # project-relative posix path
    line: int
    col: int             # utf-8 byte offset of the name
    end_col: int
    old: str
    kind: str            # "attribute" | "import"
    has_asname: bool
    rule: Rule
    is_test: bool


def iter_project_files(project: Path, suffix: str | None = None):
    for root, dirs, files in os.walk(project):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDED_DIRS and not d.endswith(".egg-info"))
        for name in sorted(files):
            if suffix and not name.endswith(suffix):
                continue
            yield Path(root) / name


def rel_path(project: Path, path: Path | str) -> str | None:
    p = Path(path)
    if not p.is_absolute():
        p = project / p
    try:
        rel = p.resolve().relative_to(project.resolve())
    except (ValueError, OSError):
        return None
    if any(part in EXCLUDED_DIRS for part in rel.parts):
        return None
    return rel.as_posix()


def is_test_path(rel: str) -> bool:
    parts = PurePosixPath(rel).parts
    if not parts:
        return False
    name = parts[-1]
    return (
        any(d in ("tests", "test", "testing") for d in parts[:-1])
        or (name.startswith("test") and name.endswith(".py"))  # test_x.py, testbilling.py
        or name.endswith(("_test.py", "_tests.py"))
        or name == "conftest.py"
    )


def scan_file(path: Path, rel: str, library: str, rules: dict[str, Rule]) -> list[Site]:
    try:
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text, filename=str(path))
    except (SyntaxError, UnicodeDecodeError, ValueError):
        return []
    lines = text.splitlines()
    test = is_test_path(rel)

    aliases: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == library:
                    aliases.add(a.asname or library)

    sites: list[Site] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == library:
            for a in node.names:
                if a.name in rules:
                    start = a.col_offset
                    end = start + len(a.name.encode("utf-8"))
                    if _segment(lines, a.lineno, start, end) == a.name:
                        sites.append(Site(rel, a.lineno, start, end, a.name, "import",
                                          a.asname is not None, rules[a.name], test))
        elif (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
              and node.value.id in aliases and node.attr in rules):
            line = node.end_lineno
            end = node.end_col_offset
            start = end - len(node.attr.encode("utf-8"))
            if _segment(lines, line, start, end) == node.attr:
                sites.append(Site(rel, line, start, end, node.attr, "attribute", False,
                                  rules[node.attr], test))
    sites.sort(key=lambda s: (s.line, s.col))
    return sites


def scan_project(project: Path, library: str, rules: dict[str, Rule]) -> list[Site]:
    out: list[Site] = []
    for path in iter_project_files(project, ".py"):
        rel = rel_path(project, path)
        if rel:
            out.extend(scan_file(path, rel, library, rules))
    return out


def _segment(lines: list[str], line: int, start: int, end: int) -> str:
    if not 1 <= line <= len(lines):
        return ""
    return lines[line - 1].encode("utf-8")[start:end].decode("utf-8", errors="replace")
