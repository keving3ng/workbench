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

from okr_github import compute_snapshot  # noqa: E402

METRIC_FIELDS = (
    'pickup_seconds_p50',
    'pickup_seconds_p90',
    'jonas_minutes_share_pct',
    'ci_minutes_per_pr_median',
)


def rows_for(snapshot: dict) -> list[dict]:
    day = snapshot['generated_at'][:10]
    return [
        {'day': day, 'metric': name, 'value': snapshot[name], 'detail': {'generated_at': snapshot['generated_at']}}
        for name in METRIC_FIELDS
    ]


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
