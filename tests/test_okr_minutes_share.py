import importlib
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from okr_snapshot import collected_rows_for, run_snapshot

from workbench.okr_summary import finished_samples

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
TODAY = datetime.now(timezone.utc).date()


def job(back: int, minutes: int, labels: tuple) -> dict:
    day = (TODAY - timedelta(days=back)).isoformat()
    return {
        'id': back * 100 + minutes, 'labels': list(labels), 'conclusion': 'success', 'steps': [],
        'created_at': f'{day}T00:00:00Z', 'started_at': f'{day}T00:00:00Z',
        'completed_at': f'{day}T00:{minutes:02d}:00Z',
    }


JONAS, HOSTED, OTHER = ('self-hosted', 'jonas'), ('ubuntu-latest',), ('self-hosted', 'mac')


def skipped_job(back: int) -> dict:
    day = (TODAY - timedelta(days=back)).isoformat()
    return {
        'id': 900 + back, 'labels': list(HOSTED), 'conclusion': 'skipped', 'steps': [],
        'created_at': f'{day}T00:00:00Z', 'started_at': f'{day}T00:10:00Z',
        'completed_at': f'{day}T00:05:00Z',
    }


JOBS = [
    job(0, 10, JONAS), job(0, 30, HOSTED),
    job(1, 20, JONAS), job(1, 20, HOSTED), job(1, 40, OTHER),
    job(6, 6, HOSTED),
    job(8, 50, JONAS),
    skipped_job(2),
]

FAKE_GH = f'''#!{sys.executable}
import json, sys
path = sys.argv[-1]
if '/check-runs/' in path:
    print('[]')
elif '/jobs' in path:
    print(json.dumps({{'jobs': {JOBS!r}}}))
elif path.startswith('repos/keving3ng/kwant/'):
    print(json.dumps({{'workflow_runs': [{{'id': 99, 'event': 'push', 'head_sha': 'a',
        'created_at': '2026-12-16T10:00:00Z', 'updated_at': '2026-12-16T10:05:00Z', 'conclusion': 'success'}}]}}))
else:
    print(json.dumps({{'workflow_runs': []}}))
'''


class JonasMinutesShareBench211(unittest.TestCase):
    def test_bench_211_share_of_minutes_on_jonas_per_day_for_last_7_days(self) -> None:
        snapshot = run_snapshot(FAKE_GH)
        days = snapshot['jonas_minutes_share_by_day']
        expected_days = [(TODAY - timedelta(days=back)).isoformat() for back in range(6, -1, -1)]
        self.assertEqual([d['day'] for d in days], expected_days)
        self.assertEqual([d['share_pct'] for d in days], [0.0, None, None, None, None, 25.0, 25.0])
        self.assertEqual(days[4], {'day': expected_days[4], 'share_pct': None, 'jonas_minutes': 0.0,
                                   'github_hosted_minutes': 0.0, 'other_self_hosted_minutes': 0.0})
        self.assertEqual(days[5], {'day': expected_days[5], 'share_pct': 25.0, 'jonas_minutes': 20.0,
                                   'github_hosted_minutes': 20.0, 'other_self_hosted_minutes': 40.0})
        rows_for = collected_rows_for()
        posted = [row for row in rows_for(snapshot) if row['metric'] == 'jonas_minutes_share_pct']
        self.assertEqual([(row['day'], row['value']) for row in posted], [(d['day'], d['share_pct']) for d in days])
        denied = "if '/workbench/' in path:\n    sys.exit(1)\nif '/check-runs/'"
        narrow = run_snapshot(FAKE_GH.replace("if '/check-runs/'", denied))['jonas_minutes_share_by_day']
        self.assertEqual({d['share_pct'] for d in narrow}, {None}, 'unread repo: no share')
        rows = [{'metric': 'm', 'value': 95, 'day': '2026-01-01', 'detail': {}},
                {'metric': 'm', 'value': None, 'day': '2026-01-09', 'detail': {'unreadable_repos': 1}}]
        self.assertEqual(finished_samples(rows, 'm', '2026-01-09'), [], 'no older share shown')

    def test_skipped_job_adds_no_minutes_and_is_still_counted_as_a_job(self) -> None:
        okr_github = importlib.import_module('okr_github')
        tally = {'pickups': [], 'jonas_minutes': 0.0, 'all_minutes': 0.0, 'jobs': 0, 'never_started': 0}
        skipped_on_jonas = {**skipped_job(2), 'labels': list(JONAS)}
        okr_github.add_job(skipped_on_jonas, tally)
        self.assertEqual(tally['all_minutes'], 0.0)
        self.assertEqual(tally['jonas_minutes'], 0.0)
        self.assertEqual(tally['jobs'], 1)


if __name__ == '__main__':
    unittest.main()
