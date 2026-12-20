"""BENCH-208: post platform OKR values to Workbench's history store, each metric at its own interval.

Each metric has a collection interval (METRIC_INTERVAL_SECONDS). The job can run as often as the fastest
interval needs; on each run it posts only the metrics whose last sample is older than their interval.
Daily aggregates are posted at their day's 00:00 UTC sample time. Boardroom reads the history back from
GET /api/okr/history.

Needs WORKBENCH_URL and WORKBENCH_TOKEN in the environment, and `gh` authenticated to read the runner repos.
Usage: python3 scripts/okr_collect.py
"""
import json
import os
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from okr_github import compute_snapshot  # noqa: E402

HOUR_SECONDS = 3600
DAY_SECONDS = 86400

# Starting intervals. Pickup and queue times move within the day, so they are sampled hourly.
# The rest move slowly, so they are sampled daily. Tune these from the history.
METRIC_INTERVAL_SECONDS = {
    'pickup_seconds_p50': HOUR_SECONDS,
    'pickup_seconds_p90': HOUR_SECONDS,
    'runner_success_pct': DAY_SECONDS,
    'jonas_minutes_share_pct': DAY_SECONDS,
    'ci_minutes_per_pr_median': DAY_SECONDS,
    'ci_minutes_per_pr_p90': DAY_SECONDS,
    'runner_queue_seconds_at_peak_p90': DAY_SECONDS,
}

METRIC_FIELDS = ('pickup_seconds_p50', 'pickup_seconds_p90')
RUNNER_SUCCESS_METRIC = 'runner_success_pct'
JONAS_SHARE_METRIC = 'jonas_minutes_share_pct'
JONAS_SHARE_MINUTES = ('jonas_minutes', 'github_hosted_minutes', 'other_self_hosted_minutes')
CI_PER_PR_METRICS = (('ci_minutes_per_pr_median', 'median_minutes'), ('ci_minutes_per_pr_p90', 'p90_minutes'))
PEAK_QUEUE_METRIC = 'runner_queue_seconds_at_peak_p90'
RUNNER_COUNTS = ('succeeded', 'runner_failures', 'code_failures_excluded', 'code_failures_unchecked')


def fastest_interval_seconds() -> int:
    return min(METRIC_INTERVAL_SECONDS.values())


def parse_sample_time(text: str) -> datetime:
    parsed = datetime.fromisoformat(text.replace('Z', '+00:00'))
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def last_sample_times(history: list[dict]) -> dict[str, datetime]:
    latest: dict[str, datetime] = {}
    for row in history:
        sampled = parse_sample_time(row['sampled_at'])
        if row['metric'] not in latest or sampled > latest[row['metric']]:
            latest[row['metric']] = sampled
    return latest


def due_metrics(history: list[dict], now: datetime) -> set[str]:
    last = last_sample_times(history)
    return {
        name for name, interval in METRIC_INTERVAL_SECONDS.items()
        if name not in last or (now - last[name]).total_seconds() >= interval
    }


def rows_for(snapshot: dict) -> list[dict]:
    generated = snapshot['generated_at']
    rows = [
        {'sampled_at': generated, 'metric': name, 'value': snapshot[name], 'detail': {'generated_at': generated}}
        for name in METRIC_FIELDS
    ]
    for entry in snapshot['runner_success_by_day']:
        detail = {key: entry[key] for key in RUNNER_COUNTS}
        detail.update(rule=snapshot['runner_failure_rule'], generated_at=generated)
        rows.append({'sampled_at': f"{entry['day']}T00:00:00Z", 'metric': RUNNER_SUCCESS_METRIC,
                     'value': entry['rate_pct'], 'detail': detail})
    for entry in snapshot['jonas_minutes_share_by_day']:
        detail = {key: entry[key] for key in JONAS_SHARE_MINUTES}
        detail['generated_at'] = generated
        rows.append({'sampled_at': f"{entry['day']}T00:00:00Z", 'metric': JONAS_SHARE_METRIC,
                     'value': entry['share_pct'], 'detail': detail})
    for entry in snapshot['ci_per_pr_by_day']:
        detail = {'prs': entry['prs'], 'rule': snapshot['ci_per_pr_rule'], 'generated_at': generated}
        rows.extend({'sampled_at': f"{entry['day']}T00:00:00Z", 'metric': metric, 'value': entry[field],
                     'detail': detail} for metric, field in CI_PER_PR_METRICS)
    for entry in snapshot['peak_queue_by_day']:
        detail = {'jobs': entry['jobs'], 'peak_minutes': entry['peak_minutes'], 'max_runners': snapshot['max_runners'],
                  'rule': snapshot['peak_rule'], 'generated_at': generated}
        rows.append({'sampled_at': f"{entry['day']}T00:00:00Z", 'metric': PEAK_QUEUE_METRIC,
                     'value': entry['p90_seconds'], 'detail': detail})
    for row in rows:
        row['day'] = row['sampled_at'][:10]
    return rows


def fetch_history(url: str) -> list[dict]:
    with urllib.request.urlopen(url.rstrip('/') + '/api/okr/history', timeout=30) as response:
        return json.loads(response.read())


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
    due = due_metrics(fetch_history(url), datetime.now(timezone.utc))
    if not due:
        print(json.dumps({'written': 0, 'due': []}))
        return
    rows = [row for row in rows_for(compute_snapshot()) if row['metric'] in due]
    if not rows:
        print(json.dumps({'written': 0, 'due': sorted(due)}))
        return
    result = post_rows(url, token, rows)
    print(json.dumps({**result, 'due': sorted(due), 'fastest_interval_seconds': fastest_interval_seconds()}))


if __name__ == '__main__':
    main()
