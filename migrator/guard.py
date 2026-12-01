"""Guardrails: snapshots, rollback, test-file lock, call log."""
from __future__ import annotations

import difflib
import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path

from .scanner import is_test_path, iter_project_files, rel_path

RUNS_DIR = ".migrate/runs"


def new_run_dir(project: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    run = project / RUNS_DIR / stamp
    n = 1
    while run.exists():
        n += 1
        run = project / RUNS_DIR / f"{stamp}-{n}"
    run.mkdir(parents=True)
    return run


def latest_run_dir(project: Path) -> Path | None:
    root = project / RUNS_DIR
    runs = sorted(p for p in root.iterdir() if p.is_dir()) if root.exists() else []
    return runs[-1] if runs else None


def snapshot(project: Path, dest: Path) -> int:
    count = 0
    for path in iter_project_files(project):
        rel = rel_path(project, path)
        if not rel:
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        count += 1
    return count


def restore(project: Path, snap: Path, only: list[str] | None = None) -> list[str]:
    """Copy snapshot files back where they differ. Returns restored paths."""
    restored = []
    for src in sorted(p for p in snap.rglob("*") if p.is_file()):
        rel = src.relative_to(snap).as_posix()
        if only is not None and rel not in only:
            continue
        dst = project / rel
        if not dst.exists() or dst.read_bytes() != src.read_bytes():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            restored.append(rel)
    return restored


def changed_files(project: Path, snap: Path) -> list[str]:
    out = []
    for src in sorted(p for p in snap.rglob("*") if p.is_file()):
        rel = src.relative_to(snap).as_posix()
        dst = project / rel
        if dst.exists() and dst.read_bytes() != src.read_bytes():
            out.append(rel)
    return out


def unified_diff(project: Path, snap: Path) -> str:
    chunks = []
    for rel in changed_files(project, snap):
        before = (snap / rel).read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        after = (project / rel).read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        chunks.append("".join(difflib.unified_diff(before, after, f"a/{rel}", f"b/{rel}")))
    return "".join(chunks)


class TestLock:
    """Test files are read-only for the agent. Edits are rejected up front, and
    any change that slips through is detected by hash and reverted."""

    def __init__(self, project: Path, snap: Path):
        self.project, self.snap = project, snap
        self.hashes = self._hash_tests()

    def _hash_tests(self) -> dict[str, str]:
        out = {}
        for path in iter_project_files(self.project, ".py"):
            rel = rel_path(self.project, path)
            if rel and is_test_path(rel):
                out[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
        return out

    @staticmethod
    def allows(rel: str) -> bool:
        return not is_test_path(rel)

    def enforce(self) -> list[str]:
        now = self._hash_tests()
        tampered = [rel for rel, h in self.hashes.items() if now.get(rel) != h]
        tampered += [rel for rel in now if rel not in self.hashes]
        if tampered:
            restore(self.project, self.snap, only=tampered)
        return tampered


def write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
