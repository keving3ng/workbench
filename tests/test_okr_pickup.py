import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from okr_snapshot import collected_rows_for, run_snapshot

ROOT = Path(__file__).resolve().parents[1]
DAY = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()


def job(job_id: int, times: str, runner: str | None = 'jonas-1',
        labels: tuple = ('self-hosted', 'jonas'), conclusion: str = 'success') -> dict:
    created, started, completed = (f'{DAY}T{clock}Z' if clock != '-' else None for clock in times.split())
    return {'id': job_id, 'labels': list(labels), 'conclusion': conclusion, 'steps': [], 'runner_name': runner,
            'status': 'completed' if completed else 'queued',
            'created_at': created, 'started_at': started, 'completed_at': completed}


JOBS = [
    job(1, '10:00:00 10:02:00 10:30:00'),
    job(2, '10:10:00 10:10:30 10:20:00'),
    job(3, '10:15:00 10:16:30 10:25:00'),
    job(4, '10:12:00 10:22:00 10:22:00', runner=None),
    job(5, '10:00:00 10:00:00 11:00:00', labels=('ubuntu-latest',)),
    job(6, '12:00:00 12:00:40 12:10:00'),
    job(7, '23:00:00 23:00:00 -', None), job(8, '13:00:00 13:00:00 13:00:00', None, conclusion='skipped'),
]

FAKE_GH = f'''#!{sys.executable}
import json, sys
path = sys.argv[-1]
if '/check-runs/' in path:
    print('[]')
elif '/jobs' in path:
    print(json.dumps({{'jobs': {JOBS[:4]!r}}}) + json.dumps({{'jobs': {JOBS[4:]!r}}}))
elif path.startswith('repos/keving3ng/kwant/'):
    print(json.dumps({{'workflow_runs': [{{'id': 99, 'event': 'push', 'head_sha': 'a',
        'created_at': '{DAY}T10:00:00Z', 'updated_at': '{DAY}T11:10:00Z', 'conclusion': 'success'}}]}}))
else:
    print(json.dumps({{'workflow_runs': []}}))
'''


class RunnerPickupTimeBench207(unittest.TestCase):
    def test_bench_207_bench_336_daily_p95_and_average_pickup_count_jobs_that_never_started(self) -> None:
        snapshot = run_snapshot(FAKE_GH, unset=('GITHUB_ACTIONS_READ_TOKEN',))
        days = {row['day']: row for row in snapshot['pickup_by_day']}
        self.assertEqual(days[DAY]['warm'], {'p95_seconds': 549.0, 'avg_seconds': 240.0, 'jobs': 3, 'never_started': 1,
                                             'target_seconds': 60, 'breached': True})
        cold = days[DAY]['cold']
        over, limit = cold['p95_seconds'] > cold['target_seconds'], cold['target_seconds']
        self.assertEqual((cold['jobs'], cold['never_started'], limit, over), (3, 1, 180, True))
        posted = {(row['metric'], row['day']): row for row in collected_rows_for()(snapshot)
                  if row['metric'].startswith('runner_pickup_seconds_')}
        self.assertEqual((len(days), len(posted)), (7, 28))
        warm = posted[('runner_pickup_seconds_p95_warm', DAY)]
        self.assertEqual((warm['value'], warm['detail']['never_started'], warm['detail']['breached']), (549.0, 1, True))
        average = posted[('runner_pickup_seconds_avg_warm', DAY)]
        self.assertEqual((average['value'], average['detail'].get('breached')), (240.0, None))


if __name__ == '__main__':
    unittest.main()
