"""Prompt building, response parsing and line-edit application for LLM fixes."""
from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass
from pathlib import Path

from .changelog import Rule
from .detector import Finding

SYSTEM_PROMPT = """You migrate Python code off removed or deprecated library APIs.
Make the smallest change that keeps behaviour identical. Change only what the migration needs:
the flagged lines plus lines the new API forces (imports, `async def` on enclosing functions,
exception handlers, argument units). Never edit test files. Do not reformat or refactor anything else.
One edit replaces one existing line; its "new" may contain several lines separated by \\n.
Reply with JSON only, in exactly this shape:
{"edits": [{"file": "<path as given>", "line": <line number>, "old": "<the exact current line>", "new": "<replacement line>"}],
 "explanation": "<one sentence>"}"""


@dataclass
class LineEdit:
    file: str
    line: int
    old: str
    new: str


WHOLE_FILE_LINES = 200   # small files are sent whole: structural changes (async) need full context


@dataclass(frozen=True)
class Trim:
    """How much context one prompt carries. Level 0 is the full prompt; later levels are
    used only when a model's prompt budget is too small for it."""
    whole_file: bool   # send files up to WHOLE_FILE_LINES whole
    window: int        # lines of context around each flagged line
    failures: int      # chars of failing-test output (all tests together)
    per_failure: int   # chars kept from the end of each test's output
    changelog: int     # chars of raw changelog when no rule matched
    feedback: int      # chars of the previous rejection reason


TRIMS = [Trim(True, 6, 6000, 1800, 6000, 2500),
         Trim(False, 6, 3000, 1200, 3000, 1200),
         Trim(False, 3, 1500, 800, 1500, 600),
         Trim(False, 2, 800, 600, 600, 300)]   # failures > per_failure so one test still fits


def fit_prompt(budget_tokens: int, *args, **kwargs) -> tuple[str, int]:
    """The fullest prompt (with SYSTEM_PROMPT) that fits the model's token budget.
    Returns (prompt, trim level). If even the smallest is over budget it is sent anyway."""
    from .llm import estimate_tokens
    for level in range(len(TRIMS)):
        prompt = build_prompt(*args, level=level, **kwargs)
        if estimate_tokens(SYSTEM_PROMPT + prompt) <= budget_tokens:
            break
    return prompt, level


def build_prompt(library: str, version: str, rel: str, text: str, findings: list[Finding],
                 rules: dict[str, Rule], failures: list[tuple[str, str]], feedback: str | None,
                 changelog_text: str = "", level: int = 0) -> str:
    t = TRIMS[level]
    lines = text.splitlines()
    want: set[int] = set()
    if t.whole_file and len(lines) <= WHOLE_FILE_LINES:
        want.update(range(1, len(lines) + 1))
    for f in findings:
        want.update(range(max(1, f.line - t.window), min(len(lines), f.line + t.window) + 1))
    excerpt, prev = [], None
    for i in sorted(want):
        if prev is not None and i != prev + 1:
            excerpt.append("     ...")
        excerpt.append(f"{i:>4}| {lines[i - 1]}")
        prev = i

    flagged = []
    notes = []
    for f in findings:
        names = ", ".join(f.names) or "unknown API"
        msg = "; ".join(f.messages)[:400]
        flagged.append(f"- line {f.line}: {names} [signals: {', '.join(sorted(f.signals))}] {msg}".rstrip())
        for r in f.rules(rules):
            if r.note not in notes:
                notes.append(r.note)

    fail_text, budget = [], t.failures
    for nodeid, body in failures:
        chunk = f"--- {nodeid}\n{body[-t.per_failure:]}"
        if len(chunk) > budget:
            break
        fail_text.append(chunk)
        budget -= len(chunk)

    parts = [
        f"Target: {library} {version}. File: {rel}",
        "Flagged call sites:\n" + "\n".join(flagged),
        ("Changelog excerpt:\n" + "\n".join(f"- {n}" for n in notes)) if notes else
        ("Changelog (no single entry matched, full text):\n" + changelog_text[:t.changelog]
         if changelog_text else "Changelog: (none)"),
        f"Source excerpt of {rel} (line numbers on the left are not part of the code):\n" + "\n".join(excerpt),
        "Failing test output:\n" + ("\n".join(fail_text) or "(no failing tests reference this file)"),
    ]
    if feedback:
        parts.append("Your previous attempt was rejected:\n" + feedback[-t.feedback:])
    parts.append('Return JSON with "edits" and "explanation". "old" must equal the current line exactly.')
    return "\n\n".join(parts)


def parse_edits(response: str) -> tuple[list[LineEdit], str]:
    s = response.strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s)
    start, end = s.find("{"), s.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("response contains no JSON object")
    try:
        data = json.loads(s[start:end + 1])
    except json.JSONDecodeError as e:
        raise ValueError(f"invalid JSON: {e}")
    raw = data.get("edits")
    if not isinstance(raw, list) or not raw:
        raise ValueError("no edits in response")
    edits = []
    for e in raw:
        try:
            edits.append(LineEdit(str(e["file"]).replace("\\", "/").lstrip("./"),
                                  int(e["line"]), str(e["old"]), str(e["new"])))
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"malformed edit: {e!r}")
    return edits, str(data.get("explanation", "")).strip()


def apply_line_edits(path: Path, edits: list[LineEdit]) -> list[tuple[int, str, str]]:
    """Apply whole-line replacements. Every `old` must match the current line.

    Models are inconsistent about indentation in multi-line "new" text: some give the
    first line bare and later lines fully indented, others indent everything relative
    to the first line. Both readings are tried; the first that parses wins.
    """
    if len({e.line for e in edits}) != len(edits):
        raise ValueError("more than one edit for the same line")
    text = path.read_bytes().decode("utf-8")
    error = None
    for indent_all in (True, False):
        try:
            new_text, applied = _apply(text, edits, indent_all)
            ast.parse(new_text)
        except SyntaxError as err:
            error = err
            continue
        path.write_bytes(new_text.encode("utf-8"))
        return applied
    raise ValueError(f"edit produces a syntax error: {error}")


def _apply(text: str, edits: list[LineEdit], indent_all: bool) -> tuple[str, list[tuple[int, str, str]]]:
    lines = text.splitlines(keepends=True)
    applied = []
    for e in sorted(edits, key=lambda e: e.line, reverse=True):
        idx = e.line - 1
        if not 0 <= idx < len(lines):
            raise ValueError(f"line {e.line} is out of range")
        body = lines[idx].rstrip("\r\n")
        eol = lines[idx][len(body):] or "\n"
        if body.strip() != e.old.strip():
            raise ValueError(f"line {e.line} does not match: file has {body.strip()!r}, edit expected {e.old.strip()!r}")
        indent = body[: len(body) - len(body.lstrip())]
        new_lines = e.new.replace("\r", "").split("\n")
        if indent and new_lines[0] and not new_lines[0][0].isspace():
            if indent_all:
                new_lines = [indent + ln if ln.strip() else ln for ln in new_lines]
            else:
                new_lines = [indent + new_lines[0]] + new_lines[1:]
        lines[idx: idx + 1] = [ln + eol for ln in new_lines]
        applied.append((e.line, body, "\n".join(new_lines)))
    return "".join(lines), sorted(applied)
