#!/usr/bin/env python3
"""Retention policy and garbage collection utility for agent transcripts and scratch files."""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
import time
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path

SECONDS_PER_DAY = 86_400
DEFAULT_MAX_AGE_DAYS = 30
DEFAULT_BRAIN_ROOT = Path.home() / ".gemini" / "antigravity-cli" / "brain"
PROTECTED_EXTENSIONS = {".db", ".sqlite", ".sqlite3", ".sqlite-wal", ".sqlite-shm"}
PRUNABLE_DIR_NAMES = {"scratch", ".system_generated", "logs", "steps", "tasks"}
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
    candidates: list[CandidateFile]
    preserved_count: int
    deleted_count: int = 0
    reclaimed_bytes: int = 0
    errors: list[tuple[Path, str]] = dataclasses.field(default_factory=list)

    @property
    def candidate_bytes(self) -> int:
        return sum(c.size_bytes for c in self.candidates)


def category_of(path: Path, brain_root: Path | None, protected: set[Path]) -> str | None:
    """Return why a file may be pruned, or None when it must be kept."""
    resolved = path.resolve()
    if path.suffix.lower() in PROTECTED_EXTENSIONS or any(p == resolved or p in resolved.parents for p in protected):
        return None
    if "scratch" in path.parts:
        return "scratch"
    if ".system_generated" in path.parts:
        return "transcript_or_log"
    if path.name.endswith(TEMP_FILE_SUFFIXES):
        return "temp_file"
    if (
        brain_root is not None
        and path.is_relative_to(brain_root)
        and path.relative_to(brain_root).parts[:1] == ("temp",)
    ):
        return "temp_file"
    return None


@dataclasses.dataclass(frozen=True)
class CleanupOptions:
    max_age_days: float = DEFAULT_MAX_AGE_DAYS
    dry_run: bool = False
    now: float | None = None
    protected_paths: Iterable[Path] = ()
    brain_root: Path | None = None
    unlink_fn: Callable[[Path], None] = Path.unlink


def _walk_files(roots: Iterable[Path]) -> Iterable[Path]:
    for root in roots:
        for dirpath, _dirnames, filenames in os.walk(root):
            for name in filenames:
                yield Path(dirpath) / name


def _classify(path: Path, now: float, options: CleanupOptions, protected: set[Path]) -> CandidateFile | None:
    """Return a prune candidate for the file, or None when it is preserved."""
    category = category_of(path, options.brain_root, protected)
    if category is None:
        return None
    try:
        st = path.stat()
    except OSError:
        return None
    age_seconds = max(0.0, now - st.st_mtime)
    if age_seconds < options.max_age_days * SECONDS_PER_DAY:
        return None
    return CandidateFile(path, st.st_size, round(age_seconds / SECONDS_PER_DAY, 2), category)


def _delete_candidates(
    candidates: list[CandidateFile], report: CleanupReport, unlink_fn: Callable[[Path], None]
) -> None:
    for item in candidates:
        try:
            unlink_fn(item.path)
            report.deleted_count += 1
            report.reclaimed_bytes += item.size_bytes
        except OSError as exc:
            report.errors.append((item.path, str(exc)))


def _prune_empty_dirs(candidates: list[CandidateFile], root_set: set[Path]) -> None:
    """Prune empty scratch/.system_generated directories without touching roots."""
    for item in candidates:
        parent = item.path.parent
        while parent.resolve() not in root_set and parent.name in PRUNABLE_DIR_NAMES:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent


def run_cleanup(roots: Iterable[Path], options: CleanupOptions | None = None) -> CleanupReport:
    """Prune old agent transcripts, scratch files, and temporary outputs."""
    options = options or CleanupOptions()
    roots = list(roots)
    now = time.time() if options.now is None else options.now
    protected = {p.resolve() for p in options.protected_paths}
    candidates, preserved = [], 0
    for path in _walk_files(roots):
        candidate = _classify(path, now, options, protected)
        if candidate is None:
            preserved += 1
        else:
            candidates.append(candidate)
    candidates.sort(key=lambda item: str(item.path))
    report = CleanupReport(options.dry_run, options.max_age_days, candidates, preserved)
    if options.dry_run:
        return report
    _delete_candidates(candidates, report, options.unlink_fn)
    _prune_empty_dirs(candidates, {Path(r).resolve() for r in roots})
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prune old agent transcripts and scratch files.")
    parser.add_argument("--root", action="append", dest="roots", type=Path,
                        help="Root directory to scan (defaults to ~/.gemini/antigravity-cli/brain).")
    parser.add_argument("--max-age-days", type=float, default=DEFAULT_MAX_AGE_DAYS,
                        help="Minimum file age in days before pruning (default: 30).")
    parser.add_argument("--preserve", action="append", default=[], type=Path,
                        help="Path or directory to exclude from pruning.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Report candidate files and reclaimable bytes without deleting.")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON summary.")
    args = parser.parse_args(argv)

    options = CleanupOptions(
        max_age_days=args.max_age_days,
        dry_run=args.dry_run,
        protected_paths=args.preserve,
        brain_root=DEFAULT_BRAIN_ROOT,
    )
    report = run_cleanup(args.roots or [DEFAULT_BRAIN_ROOT], options)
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
            "candidates": [dataclasses.asdict(c) | {"path": str(c.path)} for c in report.candidates],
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
