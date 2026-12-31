import json
import unittest
from datetime import datetime, timedelta, timezone

from okr_snapshot import collected_rows_for, gh_script, run_snapshot

DAY = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()


def job(job_id: int, times: str, runner: str | None = 'jonas-1', labels: tuple = (), conclusion: str = 'success') -> dict:
    created, started, completed = (f'{DAY}T{clock}Z' if clock != '-' else None for clock in times.split())
    return {'id': job_id, 'labels': list(labels or ('self-hosted', 'jonas')), 'conclusion': conclusion, 'steps': [], 'runner_name': runner,
            'status': 'completed' if completed else 'queued',
            'created_at': created, 'started_at': started, 'completed_at': completed}


JOBS = [
    job(1, '10:00:00 10:02:00 10:30:00'), job(2, '10:10:00 10:10:30 10:20:00'), job(3, '10:15:00 10:16:30 10:25:00'),
    job(4, '10:12:00 10:22:00 10:22:00', runner=None),
    job(5, '10:00:00 10:00:00 11:00:00', labels=('ubuntu-latest',)), job(6, '12:00:00 12:00:40 12:10:00'),
    *({**job(9, f'10:17:00 {begun} {ended}', None if begun == '-' else 'jonas-1'), 'name': f'{name} (0)'}
      for name, begun, ended in map(str.split, (
          'b 10:17:07 10:19:00', 'b 10:19:02 10:21:00', 'b - 10:18:00', 'c 10:17:07 10:19:00', 'c 10:17:09 10:19:00',
          'c 10:19:02 10:21:00', 'd 10:17:07 10:19:00', 'd 10:20:00 10:21:00', 'e 10:00:00 10:05:00'))),
    job(7, '23:00:00 23:00:00 -', None), job(8, '13:00:00 13:00:00 13:00:00', None, conclusion='skipped'),
]

PAGES = ''.join(json.dumps({'jobs': part}) for part in (JOBS[:4], JOBS[4:]))
FAKE_GH = gh_script(PAGES, f'{DAY}T10:00:00Z', f'{DAY}T11:10:00Z')


class RunnerPickupTimeBench207(unittest.TestCase):
    def test_bench_207_bench_336_daily_p95_and_average_pickup_count_jobs_that_never_started(self) -> None:
        snapshot = run_snapshot(FAKE_GH, unset=('GITHUB_ACTIONS_READ_TOKEN',))
        days = {row['day']: row for row in snapshot['pickup_by_day']}
        self.assertEqual(days[DAY]['warm'], {'p95_seconds': 411.0, 'avg_seconds': 105.4, 'jobs': 10, 'never_started': 1,
                                             'target_seconds': 60, 'breached': True})
        cold, limit = days[DAY]['cold'], days[DAY]['cold']['target_seconds']
        self.assertEqual((cold['jobs'], cold['never_started'], limit, cold['p95_seconds'] > limit), (3, 1, 180, True))
        posted = {(row['metric'], row['day']): row for row in collected_rows_for()(snapshot)
                  if row['metric'].startswith('runner_pickup_seconds_')}
        self.assertEqual((len(days), len(posted)), (7, 28))
        warm = posted[('runner_pickup_seconds_p95_warm', DAY)]
        self.assertEqual((warm['value'], warm['detail']['never_started'], warm['detail']['breached']), (411.0, 1, True))
        self.assertIsNone(posted[('runner_pickup_seconds_avg_warm', DAY)]['detail'].get('breached'))
