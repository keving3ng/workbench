"""BENCH-214: CI time per PR (first push to all checks green), daily median and p90, last 7 days."""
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
TODAY = datetime.now(timezone.utc).date()


def run(back: int, pr: int | None, sha: str, times: str, conclusion: str = 'success') -> dict:
    """A finished workflow run; times is 'HH:MM-HH:MM' (created-updated); no PR number means a push run."""
    day = (TODAY - timedelta(days=back)).isoformat()
    start, end = times.split('-')
    return {'id': hash((pr, sha, start)) % 10**6, 'event': 'pull_request' if pr else 'push', 'head_sha': sha,
            'head_branch': f'b{pr}', 'pull_requests': [{'number': pr}] if pr else [], 'status': 'completed',
            'conclusion': conclusion, 'created_at': f'{day}T{start}:00Z', 'updated_at': f'{day}T{end}:00Z'}


RUNS = [
    # PR 1: red first push at 10:00, fixed at 10:20, last check green 10:40 -> 40 min
    run(0, 1, 'a', '10:00-10:05', 'failure'),
    run(0, 1, 'b', '10:20-10:30'), run(0, 1, 'b', '10:20-10:40'),
    run(0, 1, 'c', '10:50-10:55'),  # a later push after green does not move the PR's time
    run(0, 2, 'd', '11:00-11:10'),  # PR 2: 10 min
    run(0, 3, 'e', '12:00-12:30', 'failure'),  # PR 3: never green, left out
    run(0, None, 'f', '09:00-09:50'),  # not a PR run
    run(1, 4, 'g', '08:00-08:30', 'skipped'),  # yesterday: 30 min, skipped counts as green
]

FAKE_GH = f'''#!{sys.executable}
import json, sys
path = sys.argv[-1]
if '/jobs' in path:
    print(json.dumps({{'jobs': []}}))
elif path.startswith('repos/keving3ng/kwant/'):
    print(json.dumps({{'workflow_runs': {RUNS!r}}}))
else:
    print(json.dumps({{'workflow_runs': []}}))
'''


class CiTimePerPr(unittest.TestCase):
    def test_bench_214_push_to_green_median_and_p90_per_day_for_last_7_days(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            gh = Path(directory) / 'gh'
            gh.write_text(FAKE_GH)
            gh.chmod(0o755)
            env = {**os.environ, 'PATH': f'{directory}{os.pathsep}{os.environ["PATH"]}'}
            output = Path(directory) / 'okr.json'
            subprocess.run([sys.executable, str(ROOT / 'scripts/okr_github.py'), str(output)],
                           env=env, check=True, capture_output=True, timeout=60)
            snapshot = json.loads(output.read_text())
        days = snapshot['ci_per_pr_by_day']
        self.assertEqual([d['day'] for d in days], [(TODAY - timedelta(days=b)).isoformat() for b in range(6, -1, -1)])
        self.assertEqual([d['prs'] for d in days], [0, 0, 0, 0, 0, 1, 2])
        self.assertEqual(days[6], {'day': TODAY.isoformat(), 'median_minutes': 25.0, 'p90_minutes': 37.0, 'prs': 2})
        self.assertEqual((days[5]['median_minutes'], days[5]['p90_minutes']), (30.0, 30.0))
        self.assertEqual((snapshot['ci_minutes_per_pr_median'], snapshot['ci_minutes_per_pr_sample']), (30.0, 3))
        rows_for = runpy.run_path(str(ROOT / 'scripts/okr_collect.py'))['rows_for']
        posted = {(row['day'], row['metric']): row['value'] for row in rows_for(snapshot)
                  if row['metric'].startswith('ci_minutes_per_pr')}
        self.assertEqual(posted[(TODAY.isoformat(), 'ci_minutes_per_pr_p90')], 37.0)
        self.assertEqual(len(posted), 14)


if __name__ == '__main__':
    unittest.main()
