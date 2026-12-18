"""BENCH-210: runner job success rate per day counts only runner-caused failures (approved rule)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETUP_OK = [{'name': 'Set up job', 'conclusion': 'success'}, {'name': 'Run tests', 'conclusion': 'failure'}]
SETUP_FAILED = [{'name': 'Set up job', 'conclusion': 'failure'}]
LOST = 'The self-hosted runner: jonas-3 lost communication with the server. Verify the machine is running.'


def job(job_id: int, day: str, conclusion: str, steps: list, labels: tuple = ('self-hosted', 'jonas')) -> dict:
    return {
        'id': job_id, 'labels': list(labels), 'conclusion': conclusion, 'steps': steps,
        'created_at': f'{day}T10:00:00Z', 'started_at': f'{day}T10:00:30Z', 'completed_at': f'{day}T10:05:00Z',
    }


JOBS = [
    job(1, '2026-12-16', 'success', SETUP_OK[:1]),
    job(2, '2026-12-16', 'success', SETUP_OK[:1]),
    job(3, '2026-12-16', 'failure', SETUP_FAILED),          # died during runner setup: runner failure
    job(4, '2026-12-16', 'failure', SETUP_OK),              # test step failed: code failure, left out
    job(5, '2026-12-16', 'failure', SETUP_OK, ('ubuntu-latest',)),  # not a jonas job
    job(6, '2026-12-17', 'success', SETUP_OK[:1]),
    job(7, '2026-12-17', 'failure', SETUP_OK),              # runner lost mid-job (annotation): runner failure
    job(8, '2026-12-17', 'cancelled', SETUP_OK),            # cancelled without a lost runner: not counted
    job(9, '2026-12-17', 'failure', SETUP_OK),              # annotations unreadable: code, flagged unchecked
]

FAKE_GH = f'''#!{sys.executable}
import json, sys
path = sys.argv[-1]
if '/check-runs/9/' in path:
    sys.exit(1)
if '/check-runs/7/' in path:
    print(json.dumps([{{'message': {LOST!r}}}]))
elif '/check-runs/' in path:
    print('[]')
elif '/jobs' in path:
    print(json.dumps({{'jobs': {JOBS!r}}}))
elif path.startswith('repos/keving3ng/kwant/'):
    print(json.dumps({{'workflow_runs': [{{'id': 99, 'event': 'push', 'head_sha': 'a',
        'created_at': '2026-12-16T10:00:00Z', 'updated_at': '2026-12-16T10:05:00Z', 'conclusion': 'success'}}]}}))
else:
    print(json.dumps({{'workflow_runs': []}}))
'''


class RunnerSuccessRate(unittest.TestCase):
    def test_bench_210_rate_per_day_counts_only_lost_runner_and_setup_failures(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            gh = Path(directory) / 'gh'
            gh.write_text(FAKE_GH)
            gh.chmod(0o755)
            env = {**os.environ, 'PATH': f'{directory}{os.pathsep}{os.environ["PATH"]}'}
            output = Path(directory) / 'okr.json'
            subprocess.run([sys.executable, str(ROOT / 'scripts/okr_github.py'), str(output)],
                           env=env, check=True, capture_output=True, timeout=60)
            snapshot = json.loads(output.read_text())
        self.assertEqual(snapshot['runner_success_by_day'], [
            {'day': '2026-12-16', 'rate_pct': 66.7, 'succeeded': 2, 'runner_failures': 1,
             'code_failures_excluded': 1, 'code_failures_unchecked': 0},
            {'day': '2026-12-17', 'rate_pct': 50.0, 'succeeded': 1, 'runner_failures': 1,
             'code_failures_excluded': 1, 'code_failures_unchecked': 1},
        ])
        self.assertIn('GitHub loses the runner', snapshot['runner_failure_rule'])


if __name__ == '__main__':
    unittest.main()
