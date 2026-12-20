import json
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DAY = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()


def job(job_id: int, times: str, runner: str | None = 'jonas-1', labels: tuple = ('self-hosted', 'jonas')) -> dict:
    created, started, completed = (f'{DAY}T{clock}Z' if clock != '-' else None for clock in times.split())
    return {'id': job_id, 'labels': list(labels), 'conclusion': 'success', 'steps': [], 'runner_name': runner,
            'status': 'completed' if completed else 'queued',
            'created_at': created, 'started_at': started, 'completed_at': completed}


JOBS = [
    job(1, '10:00:00 10:02:00 10:30:00'),
    job(2, '10:10:00 10:10:30 10:20:00'),
    job(3, '10:15:00 10:16:30 10:25:00'),
    job(4, '10:12:00 10:22:00 10:22:00', runner=None),
    job(5, '10:00:00 10:00:00 11:00:00', labels=('ubuntu-latest',)),
    job(6, '12:00:00 12:00:40 12:10:00'),
    job(7, '23:00:00 - -', runner=None),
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
        'created_at': '{DAY}T10:00:00Z', 'updated_at': '{DAY}T11:10:00Z', 'conclusion': 'success'}}]}}))
else:
    print(json.dumps({{'workflow_runs': []}}))
'''


class RunnerPickupTimeBench207(unittest.TestCase):
    def test_bench_207_daily_p95_pickup_counts_jobs_that_never_started_split_warm_and_cold(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            gh = Path(directory) / 'gh'
            gh.write_text(FAKE_GH)
            gh.chmod(0o755)
            env = {key: value for key, value in os.environ.items() if key != 'GITHUB_ACTIONS_READ_TOKEN'}
            env['PATH'] = f'{directory}{os.pathsep}{os.environ["PATH"]}'
            output = Path(directory) / 'okr.json'
            subprocess.run([sys.executable, str(ROOT / 'scripts/okr_github.py'), str(output)],
                           env=env, check=True, capture_output=True, timeout=60)
            snapshot = json.loads(output.read_text())
        days = {row['day']: row for row in snapshot['pickup_by_day']}
        self.assertEqual(len(days), 7)
        self.assertEqual(days[DAY]['warm'], {'p95_seconds': 549.0, 'jobs': 3, 'never_started': 1,
                                             'target_seconds': 60, 'breached': True})
        cold = days[DAY]['cold']
        self.assertEqual((cold['jobs'], cold['never_started'], cold['target_seconds'], cold['breached']),
                         (3, 1, 180, True))
        self.assertGreater(cold['p95_seconds'], 180)
        rows_for = runpy.run_path(str(ROOT / 'scripts/okr_collect.py'))['rows_for']
        posted = {(row['metric'], row['day']): row for row in rows_for(snapshot)
                  if row['metric'].startswith('runner_pickup_seconds_p95')}
        self.assertEqual(len(posted), 14)
        warm = posted[('runner_pickup_seconds_p95_warm', DAY)]
        self.assertEqual((warm['value'], warm['detail']['never_started'], warm['detail']['breached']), (549.0, 1, True))


if __name__ == '__main__':
    unittest.main()
