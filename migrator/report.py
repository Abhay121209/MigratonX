"""Markdown report for a migration run."""
from __future__ import annotations

from collections import Counter

from .detector import Finding
from .pipeline import Migration


def _md(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ⏎ ")


def _code(s: str) -> str:
    s = s.strip().replace("\n", " ⏎ ")
    return f"`{s.replace('`', chr(39))}`" if s else ""


def _coverage(f: Finding) -> str:
    if f.covered_by:
        names = [n.split("::")[-1] for n in f.covered_by]
        return ", ".join(names[:3]) + (f" +{len(names) - 3}" if len(names) > 3 else "")
    return "**not covered**"


def _tokens(c: dict) -> str:
    t = c.get("tokens")
    if not t:
        return "-"
    mark = "~" if t.get("estimated") else ""
    return f"{mark}{t['input']:,} / {mark}{t['output']:,}"


def _budget(c: dict) -> str:
    if c.get("prompt_budget") is None:
        return "-"
    trim = c.get("trim_level") or 0
    return f"{c['prompt_budget']:,}" + (f" (trimmed, level {trim})" if trim else "")


def _token_total(calls: list[dict]) -> str:
    used = [c["tokens"] for c in calls if c.get("tokens")]
    if not used:
        return "0 (no LLM calls answered)" if calls else "0 (no LLM calls)"
    inp, out = sum(t["input"] for t in used), sum(t["output"] for t in used)
    est = " (some estimated)" if any(t.get("estimated") for t in used) else ""
    return f"{inp + out:,} total = {inp:,} in + {out:,} out across {len(used)} answered calls{est}"


def _test_effort(m: Migration) -> list[str]:
    runs = m.test_runs
    full = [r for r in runs if r["scope"] == "full"]
    part = [r for r in runs if r["scope"] == "affected"]
    out = [f"Test runs: {len(full)} full suite, {len(part)} affected-only. "
           "The final verification is always the full suite."]
    if part:
        avg_full = sum(r["seconds"] for r in full) / len(full) if full else 0.0
        spent = sum(r["seconds"] for r in part)
        files = ", ".join(f"{r['files']}/{r['of']}" for r in part)
        out.append(f"Affected-only runs used test files {files}; they took {spent:.1f}s where full runs "
                   f"would have taken about {avg_full * len(part):.1f}s.")
    if m.flaky:
        out.append("Flaky tests (different result on two runs of the unchanged code; ignored when "
                   "judging fixes, final run retried once if only these fail): "
                   + ", ".join(f"`{t}`" for t in sorted(m.flaky)))
    elif m.flaky_check:
        out.append("Flaky-test check: the unchanged suite gave the same results twice.")
    return out + [""]


def render(m: Migration) -> str:
    b, fin = m.baseline, m.final
    methods = Counter(c.method for c in m.changes)
    out = [
        f"# Migration report: {m.project.name}",
        "",
        f"- Library: `{m.library}` {m.version} (changelog: `{m.changelog.name}`, "
        f"{len(m.rules_list)} rules, {sum(1 for r in m.rules_list if r.new)} simple renames)",
        f"- Run: `{m.run_dir.name}` started {m.started:%Y-%m-%d %H:%M:%S}",
        f"- LLM provider: {m.provider.name if m.provider else 'none'}",
        f"- LLM tokens: {_token_total(m.llm_calls)}",
        f"- **Outcome: {m.outcome}**",
        f"- Changes: {len(m.changes)} lines ({methods.get('changelog-rule', 0)} by changelog rule, "
        f"{methods.get('llm', 0)} by LLM). Test files edited: 0.",
        "",
        "## Test results",
        "",
        "| | passed | failed | errors | deprecation warnings |",
        "|---|---|---|---|---|",
        f"| Before | {len(b.passed)} | {len(b.failed)} | {len(b.errors)} | {len(b.deprecation_warnings())} |",
        f"| After  | {len(fin.passed)} | {len(fin.failed)} | {len(fin.errors)} | {len(fin.deprecation_warnings())} |",
        "",
    ]
    if b.failing:
        out += ["Failing before: " + ", ".join(f"`{n}`" for n in sorted(b.failing)), ""]
    if fin.failing:
        out += ["Still failing in the final run (before any rollback): "
                + ", ".join(f"`{n}`" for n in sorted(fin.failing)), ""]
    out += _test_effort(m)

    out += ["## What was found", "",
            "| Location | API | Signals | Covered by tests | Code |", "|---|---|---|---|---|"]
    for f in m.baseline_findings:
        out.append(f"| `{f.file}:{f.line}` | {', '.join(f.names) or '?'} | {', '.join(sorted(f.signals))} "
                   f"| {_coverage(f)} | {_code(_line(m, f))} |")
    out.append("")

    out += ["## What was changed", "",
            "| Location | Before | After | Method | Evidence | Status |", "|---|---|---|---|---|---|"]
    for c in m.changes:
        method = "changelog rule" if c.method == "changelog-rule" else f"LLM (call #{c.llm_call})"
        out.append(f"| `{c.file}:{c.line}` | {_code(c.before)} | {_code(c.after)} | {method}: {_md(c.detail)} "
                   f"| {', '.join(c.signals) or '-'} | {c.status} |")
    if not m.changes:
        out.append("| - | | | | | |")
    out.append("")

    if m.rule_rejections:
        out += ["### Changelog renames reverted", ""]
        for r in m.rule_rejections:
            out.append(f"- `{r['file']}` ({', '.join(r['renames'])}): {r['reason']}")
        out.append("")

    out += ["## LLM calls", ""]
    if m.llm_calls:
        out += ["| # | File | Attempt | Provider | Tokens in / out | Prompt budget | Status | Reason |",
                "|---|---|---|---|---|---|---|---|"]
        for c in m.llm_calls:
            out.append(f"| {c['id']} | `{c['file']}` | {c['attempt']} | {c['provider'] or '-'} | {_tokens(c)} "
                       f"| {_budget(c)} | {c['status']} "
                       f"| {_md(c['reason'].splitlines()[0][:160]) if c['reason'] else ''} |")
        out += ["", "Token counts are the provider's own; `~` marks an estimate (~3.5 characters per token) "
                "where the provider reported none. Each prompt is sized to the model that answered "
                "(trim level 0 = full context). Full prompts and responses: `llm_calls.jsonl`.", ""]
    else:
        out += ["No LLM calls were made.", ""]

    out += ["## Test-file lock", ""]
    if m.lock_events:
        for e in m.lock_events:
            out.append(f"- `{e['file']}` during {e['context']}: {e['action']}")
    else:
        out.append(f"{len(m.lock.hashes)} test files locked; no edits were attempted on them.")
    out.append("")

    out += ["## Gaming guard", ""]
    if m.guard_events:
        for e in m.guard_events:
            out.append(f"- `{e['file']}`, LLM call #{e['call']}: rejected because it "
                       + "; ".join(_md(p) for p in e["problems"]))
    elif m.llm_calls:
        out.append("No AI edit tried to hide warnings, swallow errors, skip tests or copy test data.")
    else:
        out.append("Not needed: no AI edits were made.")
    out.append("")

    out += ["## Needs a human", ""]
    lefts = m.leftovers
    if lefts or fin.failing:
        for f in lefts:
            where = "test file (locked)" if f.is_test else "source"
            out.append(f"- `{f.file}:{f.line}` [{where}] {', '.join(f.names) or 'unknown API'} "
                       f"({', '.join(sorted(f.signals))}): {_md('; '.join(f.messages)[:300])}")
        located = {n for f in lefts for n in f.tests}
        for nid in sorted(fin.failing - located):
            out.append(f"- failing test `{nid}` with no locatable source line")
        uncovered = [f for f in m.baseline_findings if not f.covered_by and not f.is_test]
        for f in uncovered:
            out.append(f"- `{f.file}:{f.line}` was changed or flagged but no test executes it; review by hand")
    else:
        out.append("Nothing. Every detected location was resolved and the suite is green.")
    out.append("")

    out += ["## Files", "",
            f"- Diff: `{m.run_dir / 'migration.diff'}`",
            f"- LLM log: `{m.run_dir / 'llm_calls.jsonl'}`",
            f"- Snapshot: `{m.run_dir / 'before'}`",
            f"- Roll back: `python -m migrator rollback \"{m.project}\" --run {m.run_dir.name}`",
            ""]
    return "\n".join(out)


def _line(m: Migration, f: Finding) -> str:
    try:
        lines = (m.snap / f.file).read_text(encoding="utf-8").splitlines()
        return lines[f.line - 1]
    except (OSError, IndexError):
        return ""
