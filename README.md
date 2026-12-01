# API-Change Migration Agent

Upgrades a Python project to a newer library version. It finds calls to removed
or deprecated APIs, fixes them, runs the tests, retries on failure, and writes a
unified diff plus a Markdown report.

The LLM is not used to find the problems. Detection comes from ground truth:

1. **Deprecation warnings.** The test suite runs with `DeprecationWarning`
   and `FutureWarning` enabled, and a small pytest plugin
   (`migrator/pytest_plugin.py`) records each warning with its file and line.
2. **Changelog removals.** The library changelog is parsed into rules
   (`np.product` → `np.prod`), and `ast` finds those names in the project.
3. **Test failures.** Tracebacks of failing tests are mapped back to project
   source lines.

Simple renames from the changelog are applied as deterministic rewrites at the
exact `ast` positions, with no LLM involved. The LLM only sees what is left: the
flagged lines, the matching changelog entries and the failing test output. It
returns line edits as JSON.

## Hard rules (enforced in code)

| Rule | Where |
|---|---|
| Test files are never modified. LLM edits touching `tests/`, `test_*.py`, `*_test.py` or `conftest.py` are rejected, and test-file hashes are rechecked after every step. | `guard.TestLock`, `pipeline._llm_attempt` |
| The migration is accepted only if the full suite passes. Otherwise every change is rolled back. | `pipeline._settle` |
| Each run snapshots the project first. Any run can be rolled back. | `guard.snapshot`, `migrate rollback` |
| Every LLM call is logged with its prompt, response and accepted/rejected status. | `.migrate/runs/<id>/llm_calls.jsonl` |

The steps in between are gated too. A rename is kept only if it adds no new
failing test. An LLM edit is kept only if it adds no new failing test and
makes measurable progress. Otherwise it is reverted and retried with the
rejection reason, up to `--max-retries` times per file.

## Demo: NumPy 1.x → 2.0

`examples/stats_project` is a small library written against NumPy 1.x, with
tests covering every affected call. It uses 11 APIs that NumPy 2.0 removed or
deprecated:

| API | NumPy 2.0 | Fixed by |
|---|---|---|
| `np.product`, `np.cumproduct`, `np.alltrue`, `np.sometrue`, `np.round_`, `np.float_`, `np.NaN` | removed (AttributeError) | changelog rule |
| `np.trapz`, `np.in1d`, `from numpy import row_stack` | deprecated (warning) | changelog rule |
| `np.msort` | removed, replacement is `np.sort(a, axis=0)` (not a plain rename) | LLM |

### Setup

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install "numpy>=2.0" pytest
```

LLM provider: any of these works. Set the key for the ones you have.

| Provider | Key variable | Notes |
|---|---|---|
| Groq | `GROQ_API_KEY` | free tier, fast |
| Gemini | `GEMINI_API_KEY` | free tier; switches Flash model if one is retired or overloaded |
| Cerebras, OpenRouter, Mistral, DeepSeek, Together, OpenAI | `<NAME>_API_KEY` | OpenAI-compatible |
| Anthropic (Claude) | `ANTHROPIC_API_KEY` | |
| Any other OpenAI-compatible endpoint | `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | `--provider custom` |
| Ollama / LM Studio | none | local, offline |

Override a model with `<NAME>_MODEL`. `--provider auto` builds a fallback chain from every
configured provider (order: `LLM_ORDER`, default Groq, Gemini, …, Ollama). You can also give
an explicit chain: `--provider groq,ollama`.

**Tokens.** The codebase is never sent whole: detection is done without the LLM, and each call
carries one file's flagged lines, the matching changelog entries and the failing test output.
Every provider has a prompt budget (Groq 6,000 tokens, Gemini 30,000, Ollama/LM Studio 3,000,
others 8,000; override with `<NAME>_PROMPT_TOKENS`). When a fallback switches models, the prompt
is rebuilt to fit the model that answers, trimming context in steps instead of failing. Each
call's input/output token counts are logged in `llm_calls.jsonl` and totalled in `report.md`.

**Large test suites.** After each fix, only the test files that can reach the changed file
(found from a static import graph) are rerun, and their results are merged with the last full
run. Whenever that is not clearly safe (a `conftest.py` imports the change, a file can't be
parsed, nothing or everything is selected) the full suite runs instead, and the final
verification is always the full suite. Turn this off with `--full-suite-every-step`.

**Gaming guard.** Because the tests are the judge, every AI edit is checked before the tests
run, by comparing the file's syntax tree before and after. An edit is rejected if it adds code
that hides warnings (`warnings.filterwarnings` and friends), swallows errors (a broad `except`
that does nothing), skips tests or exits, or copies a list or distinctive number from the test
files into the source (hard-coding the expected answer). The report lists every rejection.

**The migrator's own tests.** `python -m pytest` in this folder runs `tests/`: changelog parsing,
scanner positions, renames, edit application, prompt trimming, provider fallback, partial-run
merging, the import graph, the gaming guard, and one end-to-end run with rollback.

**Flaky tests.** The unchanged suite is run twice before any fix. Tests that give different
results are listed in the report and ignored when judging fixes; if only those fail in the
final run, it is rerun once. Skip the check with `--no-flaky-check`.

```powershell
$env:GROQ_API_KEY = "..."
# local fallback: ollama pull qwen2.5-coder:7b
```

### Milestone 1–2: detect only (no changes, no LLM)

```powershell
python -m migrator detect examples\stats_project --library numpy --changelog changelogs\numpy-2.0.md
```

This lists every location with its signals (`changelog`, `warning`,
`test-failure`), the fix it would get, and which tests cover it. Any site no
test covers is flagged.

### Full run

```powershell
python -m migrator run examples\stats_project --library numpy --changelog changelogs\numpy-2.0.md --provider auto
```

The output goes to `examples/stats_project/.migrate/runs/<id>/`:
`report.md`, `migration.diff`, `llm_calls.jsonl`, and `before/` (the snapshot).

Roll back the latest run, or a specific one with `--run <id>`:

```powershell
python -m migrator rollback examples\stats_project
```

Options: `--provider auto|gemini|groq|ollama|none`, `--max-retries N`,
`--keep-partial` (keep changes even if the suite is not green),
`--python PATH` (an interpreter that has the new library version installed),
`--full-suite-every-step`, `--no-flaky-check`.

## Demo: affected-only test runs

`examples/shop_project` has 8 independent modules, each with its own test file. Six modules
use APIs NumPy 2 removed; `reports.py` uses `pricing` and `sales`. After each fix only the
test files that import the changed module (directly or through another module) are rerun:
fixing `pricing.py` reruns 2 of 8 test files (`test_pricing`, `test_reports`); the final check
runs all 8.

```powershell
python -m migrator run examples\shop_project --library numpy --changelog changelogs\numpy-2.0.md --provider groq
```

Compare with `--full-suite-every-step`; the report's "Test runs" line shows the time saved.

## Layout

```
migrator/
  changelog.py     changelog -> rules (simple rename only when unambiguous)
  scanner.py       ast matching of module attributes and from-imports
  testrunner.py    runs pytest with the plugin, parses results, merges partial runs, finds flaky tests
  impact.py        import graph: which test files a changed file can affect
  pytest_plugin.py records warnings, outcomes, line coverage of flagged sites
  detector.py      merges signals into per-line findings
  rules_fixer.py   deterministic renames
  llm.py           Gemini / Groq / Ollama behind one interface, with fallback chain
  llm_fixer.py     prompt, JSON edit parsing, line-edit application
  guard.py         snapshot, rollback, diff, test-file lock, logging
  pipeline.py      orchestration and acceptance policy
  report.py        Markdown report
changelogs/numpy-2.0.md   excerpt of the NumPy 2.0 release notes
examples/stats_project/   demo target
examples/shop_project/    demo for affected-only test runs
```

## Scope

Python projects only. Covers module-level functions and attributes plus simple
renames. Method calls that need type information (`df.append`) are out of
scope and will show up under "Needs a human" if a test fails on them.
