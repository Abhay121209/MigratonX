"""Run the project's pytest suite with warnings enabled and collect results."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent
DEPRECATION_CATEGORIES = {"DeprecationWarning", "PendingDeprecationWarning", "FutureWarning"}


@dataclass
class WarningHit:
    file: str
    line: int
    category: str
    message: str
    nodeid: str

    @property
    def is_deprecation(self) -> bool:
        return self.category in DEPRECATION_CATEGORIES or "Deprecat" in self.category


@dataclass
class TestRun:
    returncode: int
    passed: set[str] = field(default_factory=set)
    failed: dict[str, str] = field(default_factory=dict)     # nodeid -> failure text
    errors: dict[str, str] = field(default_factory=dict)     # setup/teardown/collection errors
    skipped: set[str] = field(default_factory=set)
    warnings: list[WarningHit] = field(default_factory=list)
    coverage: dict[tuple[str, int], list[str]] = field(default_factory=dict)  # (abs file, line) -> nodeids
    output: str = ""
    duration: float = 0.0
    selected: list[str] | None = None   # test files actually run; None = the full suite

    @property
    def failing(self) -> set[str]:
        return set(self.failed) | set(self.errors)

    @property
    def green(self) -> bool:
        return self.returncode == 0 and not self.failing

    def failure_items(self):
        yield from self.failed.items()
        yield from self.errors.items()

    def deprecation_warnings(self) -> list[WarningHit]:
        return [w for w in self.warnings if w.is_deprecation]

    def summary(self) -> str:
        return (f"{len(self.passed)} passed, {len(self.failed)} failed, {len(self.errors)} errors, "
                f"{len(self.deprecation_warnings())} deprecation warnings")


def run_tests(project: Path, python: str, trace_lines: dict[str, list[int]] | None = None,
              timeout: int = 900, select: list[str] | None = None) -> TestRun:
    """Run the suite, or only the `select`ed test files (project-relative paths)."""
    tmp = Path(tempfile.mkdtemp(prefix="migrate-"))
    events = tmp / "events.jsonl"
    env = os.environ.copy()
    env["MIGRATE_EVENTS"] = str(events)
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(PKG_ROOT), str(project), env.get("PYTHONPATH", "")) if p)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if trace_lines:
        trace_file = tmp / "trace.json"
        trace_file.write_text(json.dumps(trace_lines), encoding="utf-8")
        env["MIGRATE_TRACE"] = str(trace_file)
    cmd = [
        python, "-m", "pytest", "-q", "-p", "migrator.pytest_plugin", "-p", "no:cacheprovider",
        "-W", "always::DeprecationWarning", "-W", "always::PendingDeprecationWarning",
        "-W", "always::FutureWarning", "--ignore=.migrate",
    ]
    if select:  # fixed rootdir keeps test ids identical to a full run, so results can be merged
        cmd += [f"--rootdir={project}", *select]
    start = time.monotonic()
    try:
        proc = subprocess.run(cmd, cwd=project, env=env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
        rc, output = proc.returncode, proc.stdout + proc.stderr
    except subprocess.TimeoutExpired as e:
        partial = e.stdout or ""
        if isinstance(partial, bytes):
            partial = partial.decode("utf-8", errors="replace")
        rc, output = -1, f"pytest timed out after {timeout}s\n{partial}"
    run = TestRun(returncode=rc, output=output, duration=time.monotonic() - start,
                  selected=list(select) if select else None)
    _read_events(events, run)
    if rc not in (0, 1) and not run.failing:
        run.errors["<pytest>"] = output[-4000:]
    return run


def merge_subset(prev: TestRun, sub: TestRun, changed_file: Path) -> TestRun:
    """Results of `prev` with the selected test files replaced by the fresh `sub` run.

    Warnings raised while importing modules (no test id) are kept from `prev` except those
    from the changed file, which the fresh run re-raises if they still happen.
    """
    files = set(sub.selected or [])
    changed = os.path.normcase(os.path.abspath(changed_file))

    def stale(nodeid: str) -> bool:
        return nodeid.split("::")[0] in files

    def keep_warning(w: WarningHit) -> bool:
        if w.nodeid:
            return not stale(w.nodeid)
        return os.path.normcase(os.path.abspath(w.file)) != changed

    m = TestRun(returncode=0, output=sub.output, duration=sub.duration, selected=sub.selected)
    m.passed = {t for t in prev.passed if not stale(t)} | sub.passed
    m.skipped = {t for t in prev.skipped if not stale(t)} | sub.skipped
    m.failed = {k: v for k, v in prev.failed.items() if not stale(k)} | sub.failed
    m.errors = {k: v for k, v in prev.errors.items() if not stale(k)} | sub.errors
    m.passed -= m.failing
    seen = set()
    for w in [w for w in prev.warnings if keep_warning(w)] + sub.warnings:
        key = (w.file, w.line, w.category, w.message, w.nodeid)
        if key not in seen:
            seen.add(key)
            m.warnings.append(w)
    m.coverage = {**prev.coverage, **sub.coverage}
    m.returncode = 1 if m.failing else 0
    return m


def flaky_tests(a: TestRun, b: TestRun) -> set[str]:
    """Tests whose outcome differs between two runs of the same unchanged code."""
    def outcome(run: TestRun, t: str) -> str | None:
        if t in run.passed:
            return "passed"
        if t in run.failing:
            return "failed"
        return "skipped" if t in run.skipped else None

    ids = (a.passed | a.failing | a.skipped | b.passed | b.failing | b.skipped)
    return {t for t in ids if not t.startswith("<") and outcome(a, t) != outcome(b, t)}


def _read_events(path: Path, run: TestRun) -> None:
    if not path.exists():
        return
    outcome: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        try:
            ev = json.loads(raw)
        except json.JSONDecodeError:
            continue
        t = ev.get("type")
        if t == "warning":
            run.warnings.append(WarningHit(ev["file"], int(ev["line"]), ev["category"],
                                           ev["message"], ev.get("nodeid", "")))
        elif t == "collect_error":
            run.errors[ev["nodeid"] or "<collection>"] = ev["longrepr"]
        elif t == "coverage":
            for f, line, ids in ev["hits"]:
                run.coverage[(os.path.normcase(os.path.abspath(f)), int(line))] = ids
        elif t == "test":
            nid, when, res = ev["nodeid"], ev["when"], ev["outcome"]
            if res == "failed":
                if when == "call":
                    run.failed[nid] = ev["longrepr"]
                else:
                    run.errors[nid] = ev["longrepr"]
                outcome[nid] = "failed"
            elif res == "skipped":
                outcome.setdefault(nid, "skipped")
            elif when == "call":
                outcome.setdefault(nid, "passed")
    for nid, res in outcome.items():
        if res == "passed" and nid not in run.failing:
            run.passed.add(nid)
        elif res == "skipped":
            run.skipped.add(nid)
