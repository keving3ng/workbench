import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from scripts.cleanup_artifacts import SECONDS_PER_DAY, main, run_cleanup


class RetentionPolicyTests(unittest.TestCase):
    def _write_with_age(self, path: Path, content: bytes, age_days: float, now: float) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        mtime = now - age_days * SECONDS_PER_DAY
        os.utime(path, (mtime, mtime))

    def test_boundary_dates_and_dry_run(self) -> None:
        now = 1_800_000_000.0
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "brain"
            conv = root / "conv-1"
            old_transcript = conv / ".system_generated" / "logs" / "transcript.jsonl"
            old_scratch = conv / "scratch" / "debug.py"
            fresh_scratch = conv / "scratch" / "recent.py"
            exact_boundary = conv / ".system_generated" / "tasks" / "task-1.log"

            self._write_with_age(old_transcript, b"a" * 100, 31.0, now)
            self._write_with_age(old_scratch, b"b" * 50, 45.0, now)
            self._write_with_age(fresh_scratch, b"c" * 40, 29.9, now)
            self._write_with_age(exact_boundary, b"d" * 25, 30.0, now)

            dry_report = run_cleanup([root], max_age_days=30, dry_run=True, now=now, brain_root=root)
            self.assertEqual(len(dry_report.candidates), 3)
            self.assertEqual(dry_report.candidate_bytes, 175)
            self.assertEqual(dry_report.deleted_count, 0)
            self.assertTrue(old_transcript.exists())

            live_report = run_cleanup([root], max_age_days=30, dry_run=False, now=now, brain_root=root)
            self.assertEqual(live_report.deleted_count, 3)
            self.assertEqual(live_report.reclaimed_bytes, 175)
            self.assertFalse(old_transcript.exists())
            self.assertFalse(old_scratch.exists())
            self.assertFalse(exact_boundary.exists())
            self.assertTrue(fresh_scratch.exists())

    def test_exclusion_rules_preserve_docs_databases_and_protected_paths(self) -> None:
        now = 1_800_000_000.0
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "brain"
            conv = root / "conv-2"
            artifact_md = conv / "walkthrough.md"
            db_file = conv / "scratch" / "workbench.db"
            attached_file = conv / "scratch" / "keep-attachment.txt"
            temp_file = conv / "build.tmp"

            self._write_with_age(artifact_md, b"important", 90.0, now)
            self._write_with_age(db_file, b"sqlite", 90.0, now)
            self._write_with_age(attached_file, b"keep", 90.0, now)
            self._write_with_age(temp_file, b"12345", 35.0, now)

            report = run_cleanup(
                [root],
                max_age_days=30,
                dry_run=False,
                now=now,
                protected_paths=[attached_file],
                brain_root=root,
            )
            self.assertEqual(report.deleted_count, 1)
            self.assertFalse(temp_file.exists())
            self.assertTrue(artifact_md.exists())
            self.assertTrue(db_file.exists())
            self.assertTrue(attached_file.exists())

    def test_locked_file_errors_are_skipped_safely(self) -> None:
        now = 1_800_000_000.0
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "brain"
            locked = root / "conv-3" / "scratch" / "locked.log"
            removable = root / "conv-3" / "scratch" / "old.log"
            self._write_with_age(locked, b"lock", 40.0, now)
            self._write_with_age(removable, b"ok", 40.0, now)

            def flaky_unlink(path: Path) -> None:
                if path == locked:
                    raise PermissionError("file is locked")
                path.unlink()

            report = run_cleanup(
                [root],
                max_age_days=30,
                dry_run=False,
                now=now,
                brain_root=root,
                unlink_fn=flaky_unlink,
            )
            self.assertEqual(report.deleted_count, 1)
            self.assertEqual(len(report.errors), 1)
            self.assertEqual(report.errors[0][0], locked)
            self.assertTrue(locked.exists())
            self.assertFalse(removable.exists())

    def test_cli_dry_run_json_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "scratch" / "sample.tmp"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"hello")
            old = 1_000_000.0
            os.utime(target, (old, old))

            output = io.StringIO()
            with redirect_stdout(output):
                rc = main(["--root", str(root), "--max-age-days", "30", "--dry-run", "--json"])
            self.assertEqual(rc, 0)
            self.assertTrue(target.exists())
            self.assertEqual(len(json.loads(output.getvalue())["candidates"]), 1)


if __name__ == "__main__":
    unittest.main()
