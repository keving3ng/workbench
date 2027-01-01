import json
import unittest

from okr_snapshot import gh_script, run_snapshot

SETUP_OK = [{'name': 'Set up job', 'conclusion': 'success'}, {'name': 'Run tests', 'conclusion': 'failure'}]
SETUP_FAILED = [{'name': 'Set up job', 'conclusion': 'failure'}]
LOST = 'The self-hosted runner: jonas-3 lost communication with the server. Verify the machine is running.'


def job(job_id: int, day: str, conclusion: str, steps: list, labels: tuple = ('self-hosted', 'jonas')) -> dict:
    return {'id': job_id, 'labels': list(labels), 'conclusion': conclusion, 'steps': steps,
        'created_at': f'{day}T10:00:00Z', 'started_at': f'{day}T10:00:30Z', 'completed_at': f'{day}T10:05:00Z', }


JOBS = [
    job(1, '2026-12-16', 'success', SETUP_OK[:1]), job(2, '2026-12-16', 'success', SETUP_OK[:1]),
    job(3, '2026-12-16', 'failure', SETUP_FAILED), job(4, '2026-12-16', 'failure', SETUP_OK),
    job(5, '2026-12-16', 'failure', SETUP_OK, ('ubuntu-latest',)), job(6, '2026-12-17', 'success', SETUP_OK[:1]),
    job(7, '2026-12-17', 'failure', SETUP_OK), job(8, '2026-12-17', 'cancelled', SETUP_OK),
    job(9, '2026-12-17', 'failure', SETUP_OK),
    job(10, '2026-12-17', 'failure', [*SETUP_OK[:1], {'name': 'Run tests', 'status': 'in_progress'}]),
    job(11, '2026-12-18', 'success', SETUP_OK[:1]), job(9, '2026-12-18', 'cancelled', SETUP_OK),
]

LOST_CHECKS = f'''if '/check-runs/9/' in path:
    sys.exit(1)
if '/check-runs/7/' in path:
    print(json.dumps([{{'message': {LOST!r}}}]))
el'''
FAKE_GH = gh_script(json.dumps({'jobs': JOBS}), '2026-12-16T10:00:00Z', '2026-12-16T10:05:00Z', LOST_CHECKS)


class RunnerSuccessRateBench210(unittest.TestCase):
    def test_bench_210_bench_414_only_runner_failures_count_and_an_unchecked_job_leaves_no_rate(self) -> None:
        snapshot = run_snapshot(FAKE_GH)
        self.assertEqual(snapshot['runner_success_by_day'], [
            {'day': '2026-12-16', 'rate_pct': 66.7, 'succeeded': 2, 'runner_failures': 1,
             'code_failures_excluded': 1, 'code_failures_unchecked': 0},
            {'day': '2026-12-17', 'rate_pct': None, 'succeeded': 1, 'runner_failures': 2,
             'code_failures_excluded': 1, 'code_failures_unchecked': 1},
            {'day': '2026-12-18', 'rate_pct': None, 'succeeded': 1, 'runner_failures': 0,
             'code_failures_excluded': 0, 'code_failures_unchecked': 1},
        ])
        self.assertIn('GitHub loses the runner', snapshot['runner_failure_rule'])
