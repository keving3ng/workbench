"""BENCH-212 follow-up: post today's platform OKR values to Workbench's history store.

Thin on purpose: it computes the GitHub values (scripts/okr_github.py) and posts one row per metric.
Boardroom reads the history back from GET /api/okr/history.

Needs WORKBENCH_URL and WORKBENCH_TOKEN in the environment, and `gh` authenticated to read the runner repos.
Usage: python3 scripts/okr_collect.py
"""
import json
import os
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from okr_github import compute_snapshot

METRIC_FIELDS = (
    'pickup_seconds_p50',
    'pickup_seconds_p90',
    'ci_minutes_per_pr_median',
)


RUNNER_SUCCESS_METRIC = 'runner_success_pct'
JONAS_SHARE_METRIC = 'jonas_minutes_share_pct'
JONAS_SHARE_MINUTES = ('jonas_minutes', 'github_hosted_minutes', 'other_self_hosted_minutes')
RUNNER_COUNTS = ('succeeded', 'runner_failures', 'code_failures_excluded', 'code_failures_unchecked')


def rows_for(snapshot: dict) -> list[dict]:
    day = snapshot['generated_at'][:10]
    rows = [
        {'day': day, 'metric': name, 'value': snapshot[name], 'detail': {'generated_at': snapshot['generated_at']}}
        for name in METRIC_FIELDS
    ]
    # BENCH-210: one row per finished day in the window; later runs replace partial days.
    for entry in snapshot['runner_success_by_day']:
        detail = {key: entry[key] for key in RUNNER_COUNTS}
        detail.update(rule=snapshot['runner_failure_rule'], generated_at=snapshot['generated_at'])
        rows.append(
            {'day': entry['day'], 'metric': RUNNER_SUCCESS_METRIC, 'value': entry['rate_pct'], 'detail': detail},
        )
    # BENCH-211: the jonas minutes share is posted per finished day, not as one 7-day figure.
    for entry in snapshot['jonas_minutes_share_by_day']:
        detail = {key: entry[key] for key in JONAS_SHARE_MINUTES}
        detail['generated_at'] = snapshot['generated_at']
        rows.append({'day': entry['day'], 'metric': JONAS_SHARE_METRIC, 'value': entry['share_pct'], 'detail': detail})
    return rows


def post_rows(url: str, token: str, rows: list[dict]) -> dict:
    request = urllib.request.Request(
        url.rstrip('/') + '/api/okr/history',
        data=json.dumps({'rows': rows}).encode(),
        headers={'Content-Type': 'application/json', 'Authorization': f'Bearer {token}'},
        method='POST',
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read())


def main() -> None:
    url = os.environ['WORKBENCH_URL']
    token = os.environ['WORKBENCH_TOKEN']
    result = post_rows(url, token, rows_for(compute_snapshot()))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
