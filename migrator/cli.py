"""Command line: detect | run | rollback."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .llm import LLMError, make_provider
from .pipeline import Migration, rollback


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("project", type=Path, help="path to the project to migrate")
    p.add_argument("--library", default="numpy", help="import name of the upgraded library")
    p.add_argument("--changelog", type=Path, required=True, help="changelog / release-notes file")
    p.add_argument("--python", default=sys.executable,
                   help="interpreter that has the NEW library version installed (default: this one)")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="migrate", description="Upgrade a project to a newer library API.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("detect", help="report deprecated/removed call sites only (no changes, no LLM)")
    _common(d)

    r = sub.add_parser("run", help="detect, fix, verify with tests, write diff and report")
    _common(r)
    r.add_argument("--provider", default="auto",
                   help="auto, none, one provider (groq, gemini, openai, anthropic, openrouter, mistral, "
                        "deepseek, together, cerebras, lmstudio, ollama, custom) or an ordered list "
                        "like groq,ollama")
    r.add_argument("--max-retries", type=int, default=4, help="LLM attempts per file")
    r.add_argument("--keep-partial", action="store_true",
                   help="keep changes even if the suite is not fully green")
    r.add_argument("--full-suite-every-step", action="store_true",
                   help="run the whole suite after every fix, not only the affected test files "
                        "(the final check is always the whole suite)")
    r.add_argument("--no-flaky-check", action="store_true",
                   help="skip the second baseline run that finds flaky tests")

    rb = sub.add_parser("rollback", help="restore the project from a run snapshot")
    rb.add_argument("project", type=Path)
    rb.add_argument("--run", default=None, help="run id (default: latest)")

    args = ap.parse_args(argv)

    if args.cmd == "rollback":
        try:
            run_dir, restored = rollback(args.project, args.run)
        except FileNotFoundError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        print(f"Restored {len(restored)} files from {run_dir}")
        for rel in restored:
            print(f"  {rel}")
        return 0

    if not args.project.is_dir() or not args.changelog.is_file():
        print("error: project must be a directory and --changelog an existing file", file=sys.stderr)
        return 2

    if args.cmd == "detect":
        m = Migration(args.project, args.library, args.changelog, python=args.python)
        run, findings = m.detect()
        collect_errors = [n for n in run.errors if "::" not in n]
        print(f"\nBaseline: {run.summary()}")
        if collect_errors:
            print(f"Note: {len(collect_errors)} test module(s) failed to import, so their tests never ran "
                  f"and coverage below is incomplete: {', '.join(collect_errors)}")
        print(f"\n{len(findings)} locations")
        for f in findings:
            rules = f.rules(m.rules)
            fix = ", ".join(f"{r.old} -> {r.new}" if r.new else f"{r.old} -> (LLM: {r.note})" for r in rules)
            if f.covered_by:
                cov = f"covered by {len(f.covered_by)} test(s)"
            elif collect_errors:
                cov = "coverage unknown (tests did not load)"
            else:
                cov = "NOT COVERED BY TESTS"
            tag = " [test file, locked]" if f.is_test else ""
            print(f"  {f.file}:{f.line}{tag}  {', '.join(f.names) or '?'}  "
                  f"signals={','.join(sorted(f.signals))}  {cov}")
            if fix:
                print(f"      fix: {fix}")
            for msg in f.messages[:2]:
                print(f"      {msg[:200]}")
        uncovered = [f for f in findings if not f.covered_by and not f.is_test]
        if uncovered and not collect_errors:
            print(f"\nWarning: {len(uncovered)} location(s) are not exercised by any test.")
        return 0

    try:
        provider = make_provider(args.provider)
    except LLMError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    m = Migration(args.project, args.library, args.changelog, provider=provider,
                  max_retries=args.max_retries, python=args.python, keep_partial=args.keep_partial,
                  affected_only=not args.full_suite_every_step, flaky_check=not args.no_flaky_check)
    result = m.run()

    from .report import render
    report_path = result["run_dir"] / "report.md"
    report_path.write_text(render(m), encoding="utf-8")
    print(f"\nReport: {report_path}\nDiff:   {result['run_dir'] / 'migration.diff'}")
    return 0 if m.outcome == "green" else 1


if __name__ == "__main__":
    raise SystemExit(main())
