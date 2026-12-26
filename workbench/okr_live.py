import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from statistics import mean

from workbench import redispatches
from workbench.ask_rows import CATEGORIES
from workbench.asks_of_kevin import SOURCES
from workbench.auth import AuthStore
from workbench.store import Store

REPORT_DAYS = 30


@dataclass(frozen=True)
class LiveMetric:
    read_periods: Callable[[Store], list[dict]]
    period_field: str
    value_field: str


def redispatch_days(store: Store) -> list[dict]:
    with store.connect() as db:
        return redispatches.report(db)['daily']


def restart_days(store: Store) -> list[dict]:
    seconds_by_day: dict[str, list[float]] = {}
    now = time.time()
    for restart in store.restarts(REPORT_DAYS)['restarts']:
        if restart['recovery_seconds'] is not None and restart['started_at'] <= now:
            day = datetime.fromtimestamp(restart['started_at'], timezone.utc).strftime('%Y-%m-%d')
            seconds_by_day.setdefault(day, []).append(restart['recovery_seconds'])
    return [{'day': day, 'mean_seconds': round(mean(seconds), 1)} for day, seconds in seconds_by_day.items()]


def asks_days(store: Store) -> list[dict]:
    return [{'day': day['day'], 'total': day['total'],
             **{f'from_{source}': count for source, count in day['sources'].items()},
             **{f'for_{category}': count for category, count in day['categories'].items()}}
            for day in store.asks_of_kevin()['daily']]


LIVE_METRICS: dict[str, LiveMetric] = {
    'repeat_blocked_dispatches': LiveMetric(redispatch_days, 'day', 'repeats'),
    'runs_blocked_by_test_rules': LiveMetric(
        lambda store: store.test_restriction_report()['daily'], 'day', 'blocked'),
    'agent_tasks_clean_pct': LiveMetric(
        lambda store: store.agent_completion(REPORT_DAYS)['daily'], 'day', 'rate_pct'),
    'idea_to_live_hours_median': LiveMetric(lambda store: store.idea_to_live()['weekly'], 'week', 'median_hours'),
    'waiting_on_kevin_hours_mean': LiveMetric(lambda store: store.waiting_on_kevin()['weekly'], 'week', 'mean_hours'),
    'changes_shipped': LiveMetric(lambda store: store.shipped_per_day()['daily'], 'day', 'shipped'),
    'agent_run_minutes_median': LiveMetric(lambda store: store.run_minutes()['daily'], 'day', 'median_minutes'),
    'agent_run_minutes_longest': LiveMetric(lambda store: store.run_minutes()['daily'], 'day', 'longest_minutes'),
    'rework_pct': LiveMetric(lambda store: store.rework_rate()['weekly'], 'week', 'rework_pct'),
    'claude_usage_usd_mean': LiveMetric(lambda store: store.claude_usage()['weekly'], 'week', 'mean_usd'),
    'auth_coverage_pct': LiveMetric(lambda store: AuthStore(store).auth_coverage_daily(), 'day', 'coverage_pct'),
    'restart_recovery_seconds_mean': LiveMetric(restart_days, 'day', 'mean_seconds'),
    'asks_total': LiveMetric(asks_days, 'day', 'total'),
    **{f'asks_from_{source}': LiveMetric(asks_days, 'day', f'from_{source}') for source in SOURCES},
    **{f'asks_for_{category}': LiveMetric(asks_days, 'day', f'for_{category}') for category in CATEGORIES},
}


def rows_of(metric: str, source: LiveMetric, periods: list[dict]) -> list[dict]:
    now = time.time()
    rows = [{
        'metric': metric, 'sampled_at': f'{period[source.period_field]}T00:00:00Z', 'day': period[source.period_field],
        'value': period[source.value_field], 'detail': {}, 'recorded_at': now, 'live': True,
        'weekly': source.period_field == 'week',
    } for period in periods]
    return sorted(rows, key=lambda row: row['day'])


def live_rows(store: Store, metric: str) -> list[dict]:
    source = LIVE_METRICS[metric]
    return rows_of(metric, source, source.read_periods(store))


def all_live_rows(store: Store) -> list[dict]:
    readers = {source.read_periods for source in LIVE_METRICS.values()}
    periods = {read: read(store) for read in readers}
    return [
        row
        for metric, source in LIVE_METRICS.items()
        for row in rows_of(metric, source, periods[source.read_periods])
    ]
