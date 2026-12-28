import json
import unittest
from datetime import datetime, timedelta, timezone

from okr_snapshot import collected_rows_for, gh_script, run_snapshot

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

FAKE_GH = gh_script(json.dumps({'jobs': JOBS}), f'{DAY}T10:00:00Z', f'{DAY}T11:10:00Z')


class PeakQueueTimeBench215(unittest.TestCase):
    def test_bench_215_p90_wait_counts_only_jobs_queued_while_every_runner_slot_was_busy(self) -> None:
        snapshot = run_snapshot(FAKE_GH, env={'MAX_RUNNERS': '2'})
        days = {row['day']: row for row in snapshot['peak_queue_by_day']}
        self.assertEqual(len(days), 7)
        self.assertEqual(days[DAY], {'day': DAY, 'p90_seconds': 840.0, 'jobs': 3, 'peak_minutes': 25.0})
        self.assertEqual(snapshot['max_runners'], 2)
        rows_for = collected_rows_for()
        posted = [row for row in rows_for(snapshot) if row['metric'] == 'runner_queue_seconds_at_peak_p90']
        self.assertEqual(len(posted), 7)
        self.assertIn((DAY, 840.0, 25.0), [(row['day'], row['value'], row['detail']['peak_minutes']) for row in posted])
