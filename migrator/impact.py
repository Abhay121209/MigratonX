"""Pick the test files a source change can affect, so retries don't rerun the whole suite.

A test module is affected if it imports the changed file, directly or through other project
modules (static import graph built with `ast`). When unsure, this selects more, never fewer,
or gives up and asks for the full suite. The final verification always runs the full suite,
so a missed test can delay a failure but never let one through.
"""
from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path, PurePosixPath

from .scanner import is_test_path, iter_project_files, rel_path


def _module_names(rel: str) -> list[str]:
    """a/b/c.py -> a.b.c, b.c, c (any of them may be importable, depending on sys.path)."""
    parts = list(PurePosixPath(rel).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return [".".join(parts[i:]) for i in range(len(parts))]


def _prefixes(dotted: str) -> list[str]:
    """Importing a.b.c also runs a/__init__ and a/b/__init__."""
    parts = dotted.split(".")
    return [".".join(parts[:i]) for i in range(1, len(parts) + 1)]


def _imports(tree: ast.AST, rel: str) -> set[str]:
    pkg = list(PurePosixPath(rel).parent.parts)
    out: set[str] = set()
    for node in ast.walk(tree):  # includes imports inside functions
        if isinstance(node, ast.Import):
            for a in node.names:
                out.update(_prefixes(a.name))
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # relative import: resolve against this file's package
                up = node.level - 1
                base = pkg[:len(pkg) - up] if up <= len(pkg) else []
                mod = ".".join(base + (node.module.split(".") if node.module else []))
            else:
                mod = node.module or ""
            if mod:
                out.update(_prefixes(mod))
            for a in node.names:  # `from pkg import submodule`
                if a.name != "*":
                    out.add(f"{mod}.{a.name}" if mod else a.name)
    return out


def _is_test_module(rel: str) -> bool:
    name = PurePosixPath(rel).name
    return is_test_path(rel) and name != "conftest.py" and (
        name.startswith("test") or name.endswith(("_test.py", "_tests.py")))


class ImpactMap:
    def __init__(self, project: Path):
        index: dict[str, set[str]] = defaultdict(set)
        imports: dict[str, set[str] | None] = {}
        for path in iter_project_files(project, ".py"):
            rel = rel_path(project, path)
            if rel is None:
                continue
            for name in _module_names(rel):
                index[name].add(rel)
            try:
                imports[rel] = _imports(ast.parse(path.read_bytes()), rel)
            except (SyntaxError, ValueError):
                imports[rel] = None  # unreadable: its imports are unknown
        self.users: dict[str, set[str]] = defaultdict(set)   # file -> files that import it
        for rel, names in imports.items():
            for name in names or ():
                for target in index.get(name, ()):
                    if target != rel:
                        self.users[target].add(rel)
        self.unknown = {rel for rel, names in imports.items() if names is None}
        self.test_modules = sorted(rel for rel in imports if _is_test_module(rel))

    def affected_tests(self, changed: str) -> set[str] | None:
        """Test modules that may execute `changed`, or None when only the full suite is safe."""
        if any(not _is_test_module(u) for u in self.unknown):
            return None  # a source file we cannot parse might import anything
        seen, queue = {changed}, [changed]
        while queue:
            for user in self.users.get(queue.pop(), ()):
                if user not in seen:
                    seen.add(user)
                    queue.append(user)
        if any(PurePosixPath(r).name == "conftest.py" for r in seen):
            return None  # a conftest that uses the change can affect every test below it
        return {r for r in seen if r in self.test_modules} | self.unknown
