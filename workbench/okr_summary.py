"""BENCH-310: one summary entry per platform OKR for the dashboard.

A new OKR is one entry in OKR_SPECS. The summary reads each entry's latest recorded value from the
history store. An OKR whose value is not stored in history has metric None and reports value None.
"""
from dataclasses import dataclass
from datetime import datetime, timezone

SECONDS_PER_HOUR = 3600.0
LOWER_IS_BETTER = 'lower'
HIGHER_IS_BETTER = 'higher'


@dataclass(frozen=True)
class OkrSpec:
    title: str
    category: str
    unit: str
    metric: str | None
    target: float | None = None
    direction: str | None = None


OKR_SPECS: tuple[OkrSpec, ...] = (
    OkrSpec('Runner pickup, p95 warm', 'Runners', 's', 'runner_pickup_seconds_p95_warm', 60, LOWER_IS_BETTER),
    OkrSpec('Runner pickup, p95 cold', 'Runners', 's', 'runner_pickup_seconds_p95_cold', 180, LOWER_IS_BETTER),
    OkrSpec('Jonas share of Actions minutes', 'Runners', '%', 'jonas_minutes_share_pct'),
    OkrSpec('Runner job success', 'Runners', '%', 'runner_success_pct'),
    OkrSpec('CI time per PR, median', 'Runners', 'min', 'ci_minutes_per_pr_median'),
    OkrSpec('CI time per PR, p90', 'Runners', 'min', 'ci_minutes_per_pr_p90'),
    OkrSpec('Runner queue at peak, p90', 'Runners', 's', 'runner_queue_seconds_at_peak_p90'),
    OkrSpec('Repeat blocked dispatches', 'Agents', 'count', None, 0, LOWER_IS_BETTER),
    OkrSpec('Commits touching supervisor.ts', 'Agents', '%', 'bullpen_supervisor_touch_pct', 15, LOWER_IS_BETTER),
    OkrSpec('Agent runs blocked by test rules', 'Agents', 'count', None),
    OkrSpec('MCP call success', 'Agents', '%', None),
    OkrSpec('Agent tasks finished clean', 'Delivery', '%', None),
    OkrSpec('Idea to live, median per week', 'Delivery', 'h', None),
    OkrSpec('Waiting on Kevin per change', 'Delivery', 'h', None),
    OkrSpec('Rework on shipped changes', 'Delivery', '%', None),
    OkrSpec('Claude usage per change (estimate)', 'Delivery', '$', None),
    OkrSpec('Workbench auth coverage', 'Reliability', '%', None, None, HIGHER_IS_BETTER),
    OkrSpec('Recovery after restart', 'Reliability', 's', None),
)


def latest_sample(rows: list[dict], metric: str, today: str) -> dict | None:
    """The newest complete-day row for the metric whose value is not null. Today's partial row is skipped."""
    for row in reversed(rows):
        if row['metric'] == metric and row['value'] is not None and row['day'] != today:
            return row
    return None


def age_hours(recorded_at: float, now: float) -> float:
    return round((now - recorded_at) / SECONDS_PER_HOUR, 1)


def summary_entry(spec: OkrSpec, rows: list[dict], now: float) -> dict:
    today = datetime.fromtimestamp(now, timezone.utc).strftime('%Y-%m-%d')
    sample = latest_sample(rows, spec.metric, today) if spec.metric else None
    return {
        'title': spec.title,
        'category': spec.category,
        'unit': spec.unit,
        'target': spec.target,
        'direction': spec.direction,
        'value': sample['value'] if sample else None,
        'day': sample['day'] if sample else None,
        'age_hours': age_hours(sample['recorded_at'], now) if sample else None,
    }


def build_summary(specs: tuple[OkrSpec, ...], rows: list[dict], now: float) -> list[dict]:
    """One entry per spec, in spec order. rows are the history rows of every metric, in sampled_at order."""
    return [summary_entry(spec, rows, now) for spec in specs]
