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


def job(job_id: int, times: str, labels: tuple = ('self-hosted', 'jonas')) -> dict:
    created, started, completed = (f'{DAY}T{clock}:00Z' for clock in times.split())
    return {'id': job_id, 'labels': list(labels), 'conclusion': 'success', 'steps': [],
            'created_at': created, 'started_at': started, 'completed_at': completed}


JOBS = [
    job(1, '10:00 10:00 10:30'),
    job(2, '10:00 10:00 10:20'),
    job(3, '10:00 10:10 10:40'),
    job(4, '10:05 10:20 10:50'),
    job(5, '10:25 10:30 10:35'),
    job(6, '10:55 11:00 11:10'),
    job(7, '10:00 10:00 11:00', ('ubuntu-latest',)),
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


class PeakQueueTimeBench215(unittest.TestCase):
    def test_bench_215_p90_wait_counts_only_jobs_queued_while_every_runner_slot_was_busy(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            gh = Path(directory) / 'gh'
            gh.write_text(FAKE_GH)
            gh.chmod(0o755)
            env = {**os.environ, 'PATH': f'{directory}{os.pathsep}{os.environ["PATH"]}', 'MAX_RUNNERS': '2'}
            output = Path(directory) / 'okr.json'
            subprocess.run([sys.executable, str(ROOT / 'scripts/okr_github.py'), str(output)],
                           env=env, check=True, capture_output=True, timeout=60)
            snapshot = json.loads(output.read_text())
        days = {row['day']: row for row in snapshot['peak_queue_by_day']}
        self.assertEqual(len(days), 7)
        self.assertEqual(days[DAY], {'day': DAY, 'p90_seconds': 840.0, 'jobs': 3, 'peak_minutes': 25.0})
        self.assertEqual(snapshot['max_runners'], 2)
        rows_for = runpy.run_path(str(ROOT / 'scripts/okr_collect.py'))['rows_for']
        posted = [row for row in rows_for(snapshot) if row['metric'] == 'runner_queue_seconds_at_peak_p90']
        self.assertEqual(len(posted), 7)
        self.assertIn((DAY, 840.0, 25.0), [(row['day'], row['value'], row['detail']['peak_minutes']) for row in posted])


if __name__ == '__main__':
    unittest.main()
