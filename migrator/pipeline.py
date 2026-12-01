"""Orchestrates detect -> rule fixes -> LLM fixes -> verify -> report.

Acceptance policy
  * A changelog rename is kept tentatively if it introduces no new failing test.
  * An LLM edit is kept tentatively only if it introduces no new failing test AND
    makes measurable progress (fewer failing tests, fewer deprecation warnings,
    or fewer findings in that file). Otherwise it is reverted and retried with
    the rejection reason, up to --max-retries attempts per file.
  * The migration as a whole is accepted only if the full suite passes at the
    end. If not, every change is rolled back (unless --keep-partial).
"""
from __future__ import annotations

import os
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from importlib import metadata
from pathlib import Path

from . import guard
from .changelog import Rule, parse_changelog
from .detector import Finding, build_findings, error_lines
from .edit_guard import EditGuard
from .impact import ImpactMap
from .llm import LLMError, LLMProvider, complete_fitted, estimate_tokens
from .llm_fixer import SYSTEM_PROMPT, apply_line_edits, fit_prompt, parse_edits
from .rules_fixer import rename_in_file
from .scanner import Site, scan_project
from .testrunner import TestRun, flaky_tests, merge_subset, run_tests


@dataclass
class Change:
    file: str
    line: int
    before: str
    after: str
    method: str              # "changelog-rule" | "llm"
    detail: str
    signals: list[str]
    llm_call: int | None = None
    status: str = "tentative"


@dataclass
class Migration:
    project: Path
    library: str
    changelog: Path
    provider: LLMProvider | None = None
    max_retries: int = 3
    python: str = sys.executable
    keep_partial: bool = False
    affected_only: bool = True   # fix steps run only the test files a change can reach
    flaky_check: bool = True     # run the baseline twice and ignore tests that flip
    log: callable = print

    def __post_init__(self):
        self.project = self.project.resolve()
        self.rules_list: list[Rule] = parse_changelog(self.changelog, self.library)
        self.rules = {r.old: r for r in self.rules_list}
        try:
            self.version = metadata.version(self.library)
        except metadata.PackageNotFoundError:
            self.version = "unknown"
        self.changes: list[Change] = []
        self.llm_calls: list[dict] = []
        self.lock_events: list[dict] = []
        self.rule_rejections: list[dict] = []
        self.flaky: set[str] = set()
        self.guard_events: list[dict] = []   # AI edits rejected for gaming the tests
        self.test_runs: list[dict] = []   # {"scope": "full"|"affected", "files", "of", "seconds"}
        self.started = datetime.now()

    # ---------- primitives ----------
    def scan(self) -> list[Site]:
        return scan_project(self.project, self.library, self.rules)

    def tests(self, trace: bool = False) -> TestRun:
        lines = None
        if trace:  # trace current matches plus every baseline location, so fixed lines stay traced
            found = defaultdict(set)
            for s in self.scan():
                found[str(self.project / s.file)].add(s.line)
            for f in getattr(self, "baseline_findings", []):
                if not f.is_test:
                    found[str(self.project / f.file)].add(f.line)
            lines = {k: sorted(v) for k, v in found.items()}
        run = run_tests(self.project, self.python, trace_lines=lines or None)
        self.test_runs.append({"scope": "full", "files": None, "of": None, "seconds": run.duration})
        self.log(f"    tests: {run.summary()} ({run.duration:.1f}s)")
        return run

    def tests_for(self, changed: str, prev: TestRun) -> TestRun:
        """After changing one source file: run only the test files that can reach it and merge
        with `prev` for the rest. Falls back to the full suite whenever that is not clearly safe."""
        if not self.affected_only or any(k.startswith("<") for k in prev.errors):
            return self.tests()
        impact = ImpactMap(self.project)
        selected = impact.affected_tests(changed)
        total = len(impact.test_modules)
        if not selected or len(selected) >= total:
            return self.tests()  # unsure, nothing found (maybe a dynamic import), or everything
        sub = run_tests(self.project, self.python, select=sorted(selected))
        self.test_runs.append({"scope": "affected", "files": len(selected), "of": total,
                               "seconds": sub.duration})
        merged = merge_subset(prev, sub, self.project / changed)
        self.log(f"    tests: {len(selected)} of {total} test files affected by {changed}: "
                 f"{sub.summary()} ({sub.duration:.1f}s); whole suite now: {merged.summary()}")
        return merged

    def findings(self, run: TestRun) -> list[Finding]:
        return build_findings(self.project, self.scan(), run, self.rules)

    def _check_lock(self, context: str) -> None:
        tampered = self.lock.enforce()
        for rel in tampered:
            self.lock_events.append({"file": rel, "context": context, "action": "reverted by hash check"})
            self.log(f"    LOCK: {rel} changed during {context}; reverted")

    # ---------- detect only ----------
    def detect(self) -> tuple[TestRun, list[Finding]]:
        self.log(f"Parsed {len(self.rules_list)} rules from {self.changelog.name} "
                 f"({sum(1 for r in self.rules_list if r.new)} simple renames)")
        self.log(f"Running baseline tests against {self.library} {self.version} ...")
        run = self.tests(trace=True)
        return run, self.findings(run)

    # ---------- full run ----------
    def run(self) -> dict:
        self.run_dir = guard.new_run_dir(self.project)
        self.snap = self.run_dir / "before"
        n = guard.snapshot(self.project, self.snap)
        self.lock = guard.TestLock(self.project, self.snap)
        self.log(f"Run {self.run_dir.name}: snapshot of {n} files, {len(self.lock.hashes)} test files locked")
        try:
            self.baseline, self.baseline_findings = self.detect()
            self.log(f"Detected {len(self.baseline_findings)} locations")
            if self.flaky_check:
                self.log("Flaky-test check: running the unchanged suite a second time")
                self.flaky = flaky_tests(self.baseline, self.tests())
                if self.flaky:
                    self.log(f"  {len(self.flaky)} flaky test(s) ignored when judging fixes: "
                             + ", ".join(sorted(self.flaky)))
            run = self.baseline
            self.log("Phase 1: changelog renames")
            run = self.rule_phase(run)
            if self.provider is not None:
                self.log(f"Phase 2: LLM fixes for leftovers ({self.provider.name})")
                run = self.llm_phase(run)
            else:
                self.log("Phase 2 skipped: no LLM provider")
            self.log("Final verification run")
            self.final = self.tests(trace=True)
            self._check_lock("final run")
            if not self.final.green and self.final.failing and self.final.failing <= self.flaky:
                self.log("Only known-flaky tests failed: running the full suite once more")
                self.final = self.tests(trace=True)
                self._check_lock("final rerun")
            for f in self.baseline_findings:  # coverage measured after fixes, when tests can load
                hit = self.final.coverage.get((os.path.normcase(os.path.abspath(self.project / f.file)), f.line))
                if hit:
                    f.covered_by = sorted(set(f.covered_by) | {h or "(module import)" for h in hit})
            self.leftovers = self.findings(self.final)
            self.diff = guard.unified_diff(self.project, self.snap)
            (self.run_dir / "migration.diff").write_text(self.diff, encoding="utf-8")
            self._settle()
        except BaseException:
            restored = guard.restore(self.project, self.snap)
            self.log(f"Aborted: restored {len(restored)} files from snapshot")
            self.outcome = "aborted (rolled back)"
            raise
        finally:
            guard.write_jsonl(self.run_dir / "llm_calls.jsonl", self.llm_calls)
        return {"outcome": self.outcome, "run_dir": self.run_dir}

    def _settle(self) -> None:
        if self.final.green:
            self.outcome = "green"
            final_status, llm_status = "accepted", "accepted"
        elif self.keep_partial:
            self.outcome = "partial (kept, suite not green)"
            final_status, llm_status = "kept (suite not green)", "kept (suite not green)"
        else:
            restored = guard.restore(self.project, self.snap)
            self.outcome = "rolled back (suite not green)"
            self.log(f"Suite not green: rolled back {len(restored)} files")
            final_status, llm_status = "rolled back", "rejected (suite not green, rolled back)"
        for c in self.changes:
            c.status = final_status
        for call in self.llm_calls:
            if call["status"] == "applied":
                call["status"] = llm_status
        used = [c["tokens"] for c in self.llm_calls if c.get("tokens")]
        if used:
            self.log(f"LLM tokens: {sum(t['input'] + t['output'] for t in used):,} across {len(used)} calls")
        self.log(f"Outcome: {self.outcome}")

    def _signals(self, rel: str, line: int) -> list[str]:
        for f in self.baseline_findings:
            if f.file == rel and f.line == line:
                return sorted(f.signals)
        return []

    # ---------- phase 1 ----------
    def rule_phase(self, run: TestRun) -> TestRun:
        by_file: dict[str, list[Site]] = defaultdict(list)
        for s in self.scan():
            if s.rule.new and not s.is_test:
                by_file[s.file].append(s)
        for rel, sites in by_file.items():
            path = self.project / rel
            before = path.read_bytes()
            edits = rename_in_file(path, sites)
            if not edits:
                continue
            self.log(f"  {rel}: {len(edits)} line(s) renamed")
            new_run = self.tests_for(rel, run)
            self._check_lock(f"rule fix of {rel}")
            regress = regressions(run, new_run, self.flaky)
            if regress:
                path.write_bytes(before)
                self.rule_rejections.append({"file": rel, "reason": "new failures: " + ", ".join(sorted(regress)),
                                             "renames": [f"{s.old} -> {s.rule.new}" for s in sites]})
                self.log(f"    reverted: introduced {len(regress)} new failure(s)")
                continue
            for line, b, a, line_sites in edits:
                detail = ", ".join(f"{self.library}.{s.old} -> {self.library}.{s.rule.new} "
                                   f"({s.rule.kind}; changelog line {s.rule.source_line})" for s in line_sites)
                self.changes.append(Change(rel, line, b, a, "changelog-rule", detail, self._signals(rel, line)))
            run = new_run
        return run

    # ---------- phase 2 ----------
    def llm_phase(self, run: TestRun) -> TestRun:
        attempts: dict[str, int] = defaultdict(int)
        feedback: dict[str, str] = {}
        self.edit_guard = EditGuard(self.project)  # test files are locked, so built once
        while True:
            pending = [rel for rel in self._targets(run) if attempts[rel] < self.max_retries]
            if not pending:
                break
            for rel in pending:
                attempts[rel] += 1
                current = self._targets(run).get(rel)
                if current:
                    run = self._llm_attempt(rel, current, run, attempts[rel], feedback)
        return run

    def _targets(self, run: TestRun) -> dict[str, list[Finding]]:
        """Source files to send to the LLM, with their findings.

        Usually these are files with located findings. If tests still fail but no traceback
        points into project source (e.g. a wrong return value caught by a test's assert),
        the files this run already changed are the likely culprits, so they are retried
        with the failing test output.
        """
        by_file: dict[str, list[Finding]] = defaultdict(list)
        for f in self.findings(run):
            if not f.is_test:
                by_file[f.file].append(f)
        if not by_file and run.failing:
            msg = "; ".join(filter(None, (error_lines(t) for _, t in run.failure_items())))[:400]
            for rel in guard.changed_files(self.project, self.snap):
                if self.lock.allows(rel):
                    by_file[rel].append(Finding(rel, 1, signals={"test-failure"}, messages=[msg],
                                                tests=set(run.failing)))
        return by_file

    def _llm_attempt(self, rel: str, findings: list[Finding], run: TestRun, attempt: int,
                     feedback: dict[str, str]) -> TestRun:
        path = self.project / rel
        before = path.read_bytes()
        text = before.decode("utf-8")
        failures = [(nid, body) for nid, body in run.failure_items()
                    if rel in body.replace("\\", "/") or any(nid in f.tests for f in findings)]
        changelog_text = self.changelog.read_text(encoding="utf-8")
        call = {"id": len(self.llm_calls) + 1, "time": datetime.now().isoformat(timespec="seconds"),
                "file": rel, "attempt": attempt, "provider": None, "system": SYSTEM_PROMPT,
                "prompt": None, "prompt_budget": None, "trim_level": None, "tokens": None,
                "response": None, "status": "pending", "reason": "", "edits": []}
        self.llm_calls.append(call)
        self.log(f"  {rel}: LLM attempt {attempt} for lines {[f.line for f in findings]}")

        def make_prompt(budget: int) -> str:
            """Called once per model tried, so each gets a prompt sized to its own budget."""
            prompt, level = fit_prompt(budget, self.library, self.version, rel, text, findings, self.rules,
                                       failures, feedback.get(rel), changelog_text=changelog_text)
            call["prompt"], call["prompt_budget"], call["trim_level"] = prompt, budget, level
            if level:
                self.log(f"    prompt trimmed to level {level} to fit a {budget}-token budget")
            return prompt

        def reject(reason: str, restore_file: bool = False) -> TestRun:
            if restore_file:
                path.write_bytes(before)
            call["status"], call["reason"] = "rejected", reason
            feedback[rel] = reason
            self.log(f"    rejected: {reason.splitlines()[0][:160]}")
            return run

        try:
            response, _ = complete_fitted(self.provider, SYSTEM_PROMPT, make_prompt)
        except LLMError as e:
            call["status"], call["reason"] = "error", str(e)
            self.log(f"    LLM error: {e}")
            return run
        call["provider"] = getattr(self.provider, "last_used", self.provider.name)
        call["response"] = response
        call["tokens"] = dict(getattr(self.provider, "last_usage", None) or {
            "input": estimate_tokens(SYSTEM_PROMPT + call["prompt"]),
            "output": estimate_tokens(response), "estimated": True})
        tk = call["tokens"]
        self.log(f"    tokens: {tk['input']:,} in / {tk['output']:,} out"
                 f"{' (estimated)' if tk['estimated'] else ''} via {call['provider']}")
        try:
            edits, explanation = parse_edits(response)
        except ValueError as e:
            return reject(f"unparseable response: {e}")
        call["edits"] = [e.__dict__ for e in edits]

        for e in edits:
            if not self.lock.allows(e.file):
                self.lock_events.append({"file": e.file, "context": f"LLM call {call['id']}",
                                         "action": "edit rejected (test files are locked)"})
                return reject(f"attempted to edit test file {e.file}; test files are locked")
            if e.file != rel:
                return reject(f"edit targets {e.file}, but only {rel} may be changed in this step")
        try:
            applied = apply_line_edits(path, edits)
        except ValueError as e:
            return reject(str(e))
        problems = self.edit_guard.check(text, path.read_bytes().decode("utf-8"))
        if problems:
            self.guard_events.append({"file": rel, "call": call["id"], "problems": problems})
            return reject("edit rejected before testing because it would game the tests: "
                          + "; ".join(problems) + ". Fix the API use itself instead.", restore_file=True)

        new_run = self.tests_for(rel, run)
        self._check_lock(f"LLM call {call['id']}")
        ok, reason = self._judge(run, new_run, rel, len(findings))
        if not ok:
            tail = "\n".join(new_run.output.splitlines()[-40:])
            return reject(f"{reason}\nTest output tail:\n{tail}", restore_file=True)
        call["status"] = "applied"
        call["reason"] = reason
        for line, b, a in applied:
            self.changes.append(Change(rel, line, b, a, "llm",
                                       f"{call['provider']}, attempt {attempt}: {explanation}",
                                       self._signals(rel, line), llm_call=call["id"]))
        self.log(f"    kept: {reason}")
        return new_run

    def _judge(self, prev: TestRun, new: TestRun, rel: str, findings_before: int) -> tuple[bool, str]:
        regress = regressions(prev, new, self.flaky)
        if regress:
            return False, "broke previously passing tests: " + ", ".join(sorted(regress))
        after = len([f for f in self.findings(new) if f.file == rel])
        wb, wa = len(prev.deprecation_warnings()), len(new.deprecation_warnings())
        pb, pa = len(prev.passed - self.flaky), len(new.passed - self.flaky)  # flaky tests never count
        if pa > pb:
            return True, f"passing tests {pb} -> {pa}"
        ce_prev = sum(1 for n in prev.errors if "::" not in n)
        ce_new = sum(1 for n in new.errors if "::" not in n)
        if ce_new < ce_prev:
            return True, f"test modules that fail to import {ce_prev} -> {ce_new}"
        fb, fa = len(prev.failing - self.flaky), len(new.failing - self.flaky)
        if fa < fb:
            return True, f"failing tests {fb} -> {fa}"
        if wa < wb:
            return True, f"deprecation warnings {wb} -> {wa}"
        if after < findings_before:
            return True, f"findings in file {findings_before} -> {after}"
        return False, "no measurable progress (same failures, warnings and findings)"


def regressions(prev: TestRun, new: TestRun, flaky: set[str] = frozenset()) -> set[str]:
    """Tests that passed before and do not pass now (known-flaky tests excluded).

    Tests that could not even be collected before (e.g. an ImportError in a module
    every test imports) are not regressions when they now run and fail: fixing the
    import is what made them visible.
    """
    return {t for t in prev.passed if t not in new.passed and t not in new.skipped and t not in flaky}


def rollback(project: Path, run_id: str | None = None) -> tuple[Path, list[str]]:
    project = project.resolve()
    run_dir = (project / guard.RUNS_DIR / run_id) if run_id else guard.latest_run_dir(project)
    if not run_dir or not (run_dir / "before").exists():
        raise FileNotFoundError("no snapshot found to roll back to")
    return run_dir, guard.restore(project, run_dir / "before")
