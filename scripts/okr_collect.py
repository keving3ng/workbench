import json
import os
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from okr_github import compute_snapshot

HOUR_SECONDS = 3600
DAY_SECONDS = 86400

METRIC_INTERVAL_SECONDS = {
    'pickup_seconds_p50': HOUR_SECONDS,
    'pickup_seconds_p90': HOUR_SECONDS,
    'runner_success_pct': DAY_SECONDS,
    'jonas_minutes_share_pct': DAY_SECONDS,
    'ci_minutes_per_pr_median': DAY_SECONDS,
    'ci_minutes_per_pr_p90': DAY_SECONDS,
    'runner_queue_seconds_at_peak_p90': DAY_SECONDS,
    'runner_pickup_seconds_p95_warm': DAY_SECONDS,
    'runner_pickup_seconds_p95_cold': DAY_SECONDS,
}

METRIC_FIELDS = ('pickup_seconds_p50', 'pickup_seconds_p90')
RUNNER_SUCCESS_METRIC = 'runner_success_pct'
JONAS_SHARE_METRIC = 'jonas_minutes_share_pct'
JONAS_SHARE_MINUTES = ('jonas_minutes', 'github_hosted_minutes', 'other_self_hosted_minutes')
CI_PER_PR_METRICS = (('ci_minutes_per_pr_median', 'median_minutes'), ('ci_minutes_per_pr_p90', 'p90_minutes'))
PEAK_QUEUE_METRIC = 'runner_queue_seconds_at_peak_p90'
PICKUP_METRICS = (('runner_pickup_seconds_p95_warm', 'warm'), ('runner_pickup_seconds_p95_cold', 'cold'))
RUNNER_COUNTS = ('succeeded', 'runner_failures', 'code_failures_excluded', 'code_failures_unchecked')


SUPERVISOR_METRIC = 'bullpen_supervisor_touch_pct'
SUPERVISOR_PATH = b'src/coordinator/supervisor.ts'


def supervisor_sample(repo: Path, ref: str, window: int = 100) -> dict:
    raw = subprocess.check_output(
        ['git', 'log', '--no-color', '--no-notes', '--no-renames', '--diff-merges=first-parent',
         '--format=%x00%H', '--name-only', f'-{window}', ref, '--'], cwd=repo, timeout=30,
    )
    commits = raw.split(b'\0')[1:]
    if len(commits) != window:
        raise ValueError('Insufficient history for supervisor OKR')
    touches = sum(SUPERVISOR_PATH in entry.splitlines()[1:] for entry in commits)
    return {
        'metric': SUPERVISOR_METRIC, 'sampled_at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'value': 100 * touches / window,
        'detail': {'touches': touches, 'commits': window, 'head': commits[0].splitlines()[0].decode('ascii')},
    }


def collect_supervisor(url: str, token: str, history: list[dict], now: datetime) -> None:
    latest = last_sample_times(history).get(SUPERVISOR_METRIC)
    if latest and latest.astimezone(timezone.utc).date() == now.date():
        return
    repo = Path(__file__).resolve().parents[2] / 'bullpen'
    subprocess.run(['git', 'fetch', '--no-tags', '--no-write-fetch-head', 'origin',
                    'refs/heads/main:refs/remotes/origin/main'], check=True, cwd=repo, timeout=60)
    post_rows(url, token, [supervisor_sample(repo, 'refs/remotes/origin/main')])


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
    for entry in snapshot['pickup_by_day']:
        for metric, regime in PICKUP_METRICS:
            detail = {key: value for key, value in entry[regime].items() if key != 'p95_seconds'}
            detail.update(rule=snapshot['pickup_rule'], generated_at=generated)
            rows.append({'sampled_at': f"{entry['day']}T00:00:00Z", 'metric': metric,
                         'value': entry[regime]['p95_seconds'], 'detail': detail})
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
    history = fetch_history(url)
    now = datetime.now(timezone.utc)
    try:
        collect_supervisor(url, token, history, now)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        print(f'Supervisor OKR unavailable: {type(error).__name__}', file=sys.stderr)
    due = due_metrics(history, now)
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
