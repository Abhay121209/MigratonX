"""Merge the three ground-truth signals into per-location findings.

Signals:
  changelog     an `ast` match of a changelog-listed name
  warning       a DeprecationWarning/FutureWarning raised from that line during tests
  test-failure  a failing test's traceback passes through that line
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from .changelog import Rule
from .scanner import Site, is_test_path, rel_path
from .testrunner import TestRun

_LOC = re.compile(r"^(?P<path>[^\s:][^\n]*?\.py):(?P<line>\d+):", re.MULTILINE)
_BACKTICKED = re.compile(r"`(?:\w+\.)?(\w+)`")


@dataclass
class Finding:
    file: str
    line: int
    names: list[str] = field(default_factory=list)
    signals: set[str] = field(default_factory=set)
    messages: list[str] = field(default_factory=list)
    sites: list[Site] = field(default_factory=list)
    tests: set[str] = field(default_factory=set)      # failing tests through this line
    covered_by: list[str] = field(default_factory=list)
    is_test: bool = False

    def rules(self, rules: dict[str, Rule]) -> list[Rule]:
        return [rules[n] for n in self.names if n in rules]


def failure_locations(project: Path, text: str) -> list[tuple[str, int]]:
    seen: list[tuple[str, int]] = []
    for m in _LOC.finditer(text):
        rel = rel_path(project, m.group("path").strip())
        if rel and (rel, int(m.group("line"))) not in seen:
            seen.append((rel, int(m.group("line"))))
    return seen


def error_lines(text: str, limit: int = 2) -> str:
    lines = [ln[1:].strip() for ln in text.splitlines() if ln.startswith("E ")]
    return " | ".join(lines[:limit])


def build_findings(project: Path, sites: list[Site], run: TestRun, rules: dict[str, Rule]) -> list[Finding]:
    found: dict[tuple[str, int], Finding] = {}

    def get(rel: str, line: int) -> Finding:
        key = (rel, line)
        if key not in found:
            found[key] = Finding(rel, line, is_test=is_test_path(rel))
        return found[key]

    for s in sites:
        f = get(s.file, s.line)
        f.signals.add("changelog")
        f.sites.append(s)
        if s.old not in f.names:
            f.names.append(s.old)
        cov = run.coverage.get((os.path.normcase(os.path.abspath(project / s.file)), s.line))
        if cov:
            f.covered_by = sorted(set(f.covered_by) | {c or "(module import)" for c in cov})

    for w in run.deprecation_warnings():
        rel = rel_path(project, w.file)
        if not rel:
            continue
        f = get(rel, w.line)
        f.signals.add("warning")
        msg = f"{w.category}: {w.message}"
        if msg not in f.messages:
            f.messages.append(msg)
        for name in _BACKTICKED.findall(w.message):
            if name in rules and name not in f.names:
                f.names.append(name)
        if w.nodeid and w.nodeid not in f.covered_by:
            f.covered_by.append(w.nodeid)

    for nodeid, text in run.failure_items():
        for rel, line in failure_locations(project, text):
            if is_test_path(rel):
                continue
            f = get(rel, line)
            f.signals.add("test-failure")
            f.tests.add(nodeid)
            if nodeid not in f.covered_by:
                f.covered_by.append(nodeid)
            msg = error_lines(text)
            if msg and msg not in f.messages:
                f.messages.append(msg)
            for name in _BACKTICKED.findall(msg):
                if name in rules and name not in f.names:
                    f.names.append(name)

    return sorted(found.values(), key=lambda f: (f.file, f.line))
