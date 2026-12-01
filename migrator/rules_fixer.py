"""Deterministic fixes: apply changelog renames at exact `ast` positions."""
from __future__ import annotations

from pathlib import Path

from .scanner import Site


def rename_in_file(path: Path, sites: list[Site]) -> list[tuple[int, str, str, list[Site]]]:
    """Rewrite each site's name to its rule replacement.

    `np.product(x)`            -> `np.prod(x)`
    `from numpy import row_stack` -> `from numpy import vstack as row_stack`
    Returns [(line, before, after, sites_on_line)].
    """
    text = path.read_bytes().decode("utf-8")
    lines = text.splitlines(keepends=True)
    originals: dict[int, str] = {}
    applied: dict[int, list[Site]] = {}
    for s in sorted(sites, key=lambda s: (s.line, s.col), reverse=True):
        if not s.rule.new:
            continue
        idx = s.line - 1
        b = lines[idx].encode("utf-8")
        if b[s.col:s.end_col].decode("utf-8", errors="replace") != s.old:
            continue
        new = s.rule.new if (s.kind == "attribute" or s.has_asname) else f"{s.rule.new} as {s.old}"
        originals.setdefault(idx, lines[idx])
        lines[idx] = (b[:s.col] + new.encode("utf-8") + b[s.end_col:]).decode("utf-8")
        applied.setdefault(idx, []).append(s)
    if originals:
        path.write_bytes("".join(lines).encode("utf-8"))
    return [(idx + 1, originals[idx].rstrip("\r\n"), lines[idx].rstrip("\r\n"), applied[idx])
            for idx in sorted(originals)]
