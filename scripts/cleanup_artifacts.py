#!/usr/bin/env python3
"""Retention policy and garbage collection utility for agent transcripts and scratch files."""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
import time
from pathlib import Path
from typing import Callable, Iterable, Sequence

SECONDS_PER_DAY = 86_400
DEFAULT_MAX_AGE_DAYS = 30
PROTECTED_EXTENSIONS = {".db", ".sqlite", ".sqlite3", ".sqlite-wal", ".sqlite-shm"}
SCRATCH_DIR_NAMES = {"scratch", ".system_generated"}
TEMP_FILE_SUFFIXES = (".tmp", ".bak", ".part")


@dataclasses.dataclass(frozen=True)
class CandidateFile:
    path: Path
    size_bytes: int
    age_days: float
    category: str


@dataclasses.dataclass
class CleanupReport:
    dry_run: bool
    max_age_days: float
    candidates: list[CandidateFile] = dataclasses.field(default_factory=list)
    deleted_count: int = 0
    reclaimed_bytes: int = 0
    preserved_count: int = 0
    errors: list[tuple[Path, str]] = dataclasses.field(default_factory=list)

    @property
    def candidate_bytes(self) -> int:
        return sum(c.size_bytes for c in self.candidates)


def _is_protected(path: Path, protected_paths: set[Path]) -> bool:
    if path.suffix.lower() in PROTECTED_EXTENSIONS:
        return True
    resolved = path.resolve()
    for protected in protected_paths:
        if resolved == protected or protected in resolved.parents:
            return True
    return False


def _classify_candidate(path: Path, brain_root: Path | None) -> str | None:
    parts = set(path.parts)
    if "scratch" in parts:
        return "scratch"
    if ".system_generated" in parts:
        return "transcript_or_log"
    if path.name.endswith(TEMP_FILE_SUFFIXES):
        return "temp_file"
    if brain_root is not None:
        try:
            rel = path.relative_to(brain_root)
            if rel.parts and rel.parts[0] == "temp":
                return "temp_file"
        except ValueError:
            pass
    return None


def collect_candidates(
    roots: Iterable[Path],
    *,
    max_age_days: float = DEFAULT_MAX_AGE_DAYS,
    now: float | None = None,
    protected_paths: Sequence[Path] = (),
    brain_root: Path | None = None,
) -> tuple[list[CandidateFile], int]:
    """Scan roots and return (prunable_candidates, preserved_count)."""
    current_time = time.time() if now is None else now
    cutoff_seconds = max_age_days * SECONDS_PER_DAY
    protected_set = {p.resolve() for p in protected_paths}
    candidates: list[CandidateFile] = []
    preserved = 0

    for root in roots:
        if not root.exists():
            continue
        for dirpath, _dirnames, filenames in os.walk(root):
            base = Path(dirpath)
            for name in filenames:
                file_path = base / name
                if _is_protected(file_path, protected_set):
                    preserved += 1
                    continue
                category = _classify_candidate(file_path, brain_root)
                if category is None:
                    preserved += 1
                    continue
                try:
                    st = file_path.stat()
                except OSError:
                    preserved += 1
                    continue
                age_seconds = max(0.0, current_time - st.st_mtime)
                if age_seconds >= cutoff_seconds:
                    candidates.append(
                        CandidateFile(
                            path=file_path,
                            size_bytes=st.st_size,
                            age_days=round(age_seconds / SECONDS_PER_DAY, 2),
                            category=category,
                        )
                    )
                else:
                    preserved += 1

    candidates.sort(key=lambda item: str(item.path))
    return candidates, preserved


def run_cleanup(
    roots: Iterable[Path],
    *,
    max_age_days: float = DEFAULT_MAX_AGE_DAYS,
    dry_run: bool = False,
    now: float | None = None,
    protected_paths: Sequence[Path] = (),
    brain_root: Path | None = None,
    unlink_fn: Callable[[Path], None] | None = None,
) -> CleanupReport:
    """Prune old agent transcripts, scratch files, and temporary outputs."""
    candidates, preserved = collect_candidates(
        roots,
        max_age_days=max_age_days,
        now=now,
        protected_paths=protected_paths,
        brain_root=brain_root,
    )
    report = CleanupReport(
        dry_run=dry_run,
        max_age_days=max_age_days,
        candidates=candidates,
        preserved_count=preserved,
    )
    if dry_run:
        return report

    remove_file = unlink_fn or (lambda p: p.unlink())
    for item in candidates:
        try:
            remove_file(item.path)
            report.deleted_count += 1
            report.reclaimed_bytes += item.size_bytes
        except OSError as exc:
            report.errors.append((item.path, str(exc)))

    # Prune empty scratch/.system_generated directories without touching roots.
    root_set = {r.resolve() for r in roots}
    for item in candidates:
        parent = item.path.parent
        while parent.resolve() not in root_set and parent.name in SCRATCH_DIR_NAMES | {"logs", "steps", "tasks"}:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent

    return report


def default_brain_root() -> Path:
    return Path.home() / ".gemini" / "antigravity-cli" / "brain"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prune old agent transcripts and scratch files.")
    parser.add_argument(
        "--root",
        action="append",
        dest="roots",
        type=Path,
        help="Root directory to scan (defaults to ~/.gemini/antigravity-cli/brain).",
    )
    parser.add_argument(
        "--max-age-days",
        type=float,
        default=DEFAULT_MAX_AGE_DAYS,
        help="Minimum file age in days before pruning (default: 30).",
    )
    parser.add_argument(
        "--preserve",
        action="append",
        default=[],
        type=Path,
        help="Path or directory to exclude from pruning.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report candidate files and reclaimable bytes without deleting.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON summary.",
    )
    args = parser.parse_args(argv)

    brain_root = default_brain_root()
    roots = args.roots if args.roots else [brain_root]
    report = run_cleanup(
        roots,
        max_age_days=args.max_age_days,
        dry_run=args.dry_run,
        protected_paths=args.preserve,
        brain_root=brain_root,
    )

    if args.json:
        payload = {
            "dry_run": report.dry_run,
            "max_age_days": report.max_age_days,
            "candidate_count": len(report.candidates),
            "candidate_bytes": report.candidate_bytes,
            "deleted_count": report.deleted_count,
            "reclaimed_bytes": report.reclaimed_bytes,
            "preserved_count": report.preserved_count,
            "errors": [{"path": str(p), "error": err} for p, err in report.errors],
            "candidates": [
                {
                    "path": str(c.path),
                    "size_bytes": c.size_bytes,
                    "age_days": c.age_days,
                    "category": c.category,
                }
                for c in report.candidates
            ],
        }
        print(json.dumps(payload, indent=2))
    else:
        mode = "DRY RUN" if report.dry_run else "CLEANUP"
        print(
            f"[{mode}] max_age_days={report.max_age_days} "
            f"candidates={len(report.candidates)} ({report.candidate_bytes} bytes) "
            f"deleted={report.deleted_count} ({report.reclaimed_bytes} bytes) "
            f"preserved={report.preserved_count} errors={len(report.errors)}"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
