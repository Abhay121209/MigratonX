"""Parse a library changelog into removal / deprecation rules.

Each bullet or table row that names a module-level attribute (`np.X` or
`numpy.X`) becomes a Rule. A rule carries a simple replacement name only when
the entry names exactly one replacement identifier followed by nothing but
"instead" -- anything else (extra arguments, alternatives, prose) is left for
the LLM, with the entry text as context.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_IDENT = re.compile(r"^[A-Za-z_]\w*$")
_BACKTICK = re.compile(r"``?([^`]+?)``?")
_ALIASES = {"numpy": "np", "pandas": "pd"}  # conventional import names used in changelogs
_KEYWORD = re.compile(r"\b(?:use|replaced by|in favou?r of)\b|->|→", re.IGNORECASE)


@dataclass(frozen=True)
class Rule:
    old: str                 # attribute name on the module, e.g. "product"
    new: str | None          # simple replacement attribute, e.g. "prod", or None
    kind: str                # "removed" | "deprecated"
    note: str                # the changelog entry text
    source_line: int


def _strip_module(token: str, prefixes: tuple[str, ...]) -> str | None:
    token = token.strip()
    for p in prefixes:
        if token.startswith(p + "."):
            rest = token[len(p) + 1:]
            return rest if _IDENT.match(rest) else None
    return None


def parse_changelog(path: Path, library: str) -> list[Rule]:
    prefixes = tuple(dict.fromkeys([library, _ALIASES.get(library, library)]))
    rules: dict[str, Rule] = {}
    kind = "removed"
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if line.startswith("#"):
            low = line.lower()
            if "remov" in low or "expired" in low:
                kind = "removed"
            elif "deprecat" in low:
                kind = "deprecated"
            continue
        if not (line.startswith(("-", "*", "|")) or re.match(r"^\d+\.", line)):
            continue
        spans = list(_BACKTICK.finditer(line))
        old = None
        old_end = 0
        for m in spans:
            old = _strip_module(m.group(1), prefixes)
            if old:
                old_end = m.end()
                break
        if not old:
            continue
        new = _simple_replacement(line[old_end:], prefixes)
        text = line.lstrip("-*| ").replace("|", " ").strip()
        rules[old] = Rule(old=old, new=new, kind=kind, note=text, source_line=lineno)
    return list(rules.values())


def _simple_replacement(rest: str, prefixes: tuple[str, ...]) -> str | None:
    kw = _KEYWORD.search(rest)
    if not kw:
        return None
    after = rest[kw.end():]
    spans = list(_BACKTICK.finditer(after))
    if len(spans) != 1:
        return None
    name = _strip_module(spans[0].group(1), prefixes)
    if not name:
        return None
    trailing = after[spans[0].end():].strip(" .|").lower()
    if trailing not in ("", "instead"):
        return None
    return name
