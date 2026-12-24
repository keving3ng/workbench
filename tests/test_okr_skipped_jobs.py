import importlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

okr_github = importlib.import_module('okr_github')


def skipped_jonas_job() -> dict:
    return {
        'labels': ['self-hosted', 'jonas'], 'conclusion': 'skipped',
        'created_at': '2026-12-23T00:00:00Z', 'started_at': '2026-12-23T00:10:00Z',
        'completed_at': '2026-12-23T00:05:00Z',
    }


class SkippedJobsStayOutOfMinutes(unittest.TestCase):
    def test_skipped_job_adds_no_minutes_to_the_jonas_or_all_tally(self) -> None:
        tally = {'pickups': [], 'jonas_minutes': 0.0, 'all_minutes': 0.0, 'jobs': 0, 'never_started': 0}
        okr_github.add_job(skipped_jonas_job(), tally)
        self.assertEqual(tally['all_minutes'], 0.0)
        self.assertEqual(tally['jonas_minutes'], 0.0)
        self.assertEqual(tally['jobs'], 1)


if __name__ == '__main__':
    unittest.main()
