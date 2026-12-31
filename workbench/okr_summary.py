from dataclasses import dataclass
from datetime import datetime, timezone
from statistics import median

from workbench.completion_rate import TARGET_PCT

SECONDS_PER_HOUR = 3600.0
LOWER_IS_BETTER = 'lower'
HIGHER_IS_BETTER = 'higher'
TREND_SAMPLES = 7
TREND_MIN_SAMPLES = 3
STEADY_SHARE = 0.05


@dataclass(frozen=True)
class OkrSpec:
    title: str
    category: str
    unit: str
    metric: str | None
    target: float | None = None
    direction: str | None = None
    ticket: str = ''
    fills_in: str = ''
    graph: str = ''


ASKS = 'Asks of Kevin'
ASKS_TICKET = 'BENCH-339'
ASKS_TARGET = 40
READ_TARGET = 1500
READ_FILLS_IN = 'Fills in the day after updated agents read tickets'
ASKS_FROM = (
    ('leon', 'Leon'),
    ('bullpen', 'Bullpen'),
    ('keg_stamper', 'Keg Stamper'),
    ('threads', 'project threads (estimate)'),
    ('mac_prompts', 'Mac permission prompts'),
    ('tickets', 'tickets'),
)
ASKS_FOR = (
    ('decision', 'a decision'),
    ('approval', 'an approval'),
    ('manual_step', 'a step by hand'),
    ('permission', 'a permission click'),
    ('closing', 'closing or tidying up'),
)
ASKS_SPECS = (
    OkrSpec('Asks of Kevin per day', ASKS, 'count', 'asks_total', ASKS_TARGET, LOWER_IS_BETTER, ticket=ASKS_TICKET,
        fills_in='Fills in on days when every counted source has reported', graph='asks_total'),
    *(OkrSpec(f'Asks from {name}', ASKS, 'count', f'asks_from_{source}', None, LOWER_IS_BETTER, ticket=ASKS_TICKET,
        fills_in='Not measured yet', graph='asks_from') for source, name in ASKS_FROM),
    OkrSpec('Asks from the project chat', ASKS, 'count', None, ticket=ASKS_TICKET,
        fills_in='Not measured: Workbench cannot read that chat yet, and the total leaves it out'),
    *(OkrSpec(f'Asks for {name}', ASKS, 'count', f'asks_for_{category}', None, LOWER_IS_BETTER, ticket=ASKS_TICKET,
        fills_in='Fills in on days when every counted source has reported', graph='asks_for')
      for category, name in ASKS_FOR),
)

OKR_SPECS: tuple[OkrSpec, ...] = (
    *ASKS_SPECS,
    OkrSpec('Runner pickup, p95 busy', 'Runners', 's', 'runner_pickup_seconds_p95_warm', 60, LOWER_IS_BETTER,
        ticket='BENCH-207'),
    OkrSpec('Runner pickup, p95 idle', 'Runners', 's', 'runner_pickup_seconds_p95_cold', 180, LOWER_IS_BETTER,
        ticket='BENCH-207'),
    OkrSpec('Runner pickup, average busy', 'Runners', 's', 'runner_pickup_seconds_avg_warm', ticket='BENCH-336',
        fills_in='Fills in on the next hourly collection'),
    OkrSpec('Runner pickup, average idle', 'Runners', 's', 'runner_pickup_seconds_avg_cold', ticket='BENCH-336',
        fills_in='Fills in on the next hourly collection'),
    OkrSpec('Jonas share of Actions minutes', 'Runners', '%', 'jonas_minutes_share_pct', ticket='BENCH-211',
        fills_in='Fills in once the GitHub token can read every repo'),
    OkrSpec('Runner job success', 'Runners', '%', 'runner_success_pct', ticket='BENCH-210',
        fills_in='Fills in when every failed or cancelled job of the last full day could be checked'),
    OkrSpec('CI time per PR, median', 'Runners', 'min', 'ci_minutes_per_pr_median', ticket='BENCH-214'),
    OkrSpec('CI time per PR, p90', 'Runners', 'min', 'ci_minutes_per_pr_p90', ticket='BENCH-214'),
    OkrSpec('Runner queue at peak, p90', 'Runners', 's', 'runner_queue_seconds_at_peak_p90', ticket='BENCH-215',
        fills_in='Fills in when every runner is busy and a job still waits'),
    OkrSpec('Repeat blocked dispatches per day', 'Agents', 'count', 'repeat_blocked_dispatches', 0, LOWER_IS_BETTER,
        ticket='BENCH-253'),
    OkrSpec('Commits touching supervisor.ts', 'Agents', '%', 'bullpen_supervisor_touch_pct', 15, LOWER_IS_BETTER,
        ticket='BENCH-232'),
    OkrSpec('Agent runs blocked by test rules per day', 'Agents', 'count', 'runs_blocked_by_test_rules',
        ticket='BENCH-229'),
    OkrSpec('Agent run time, median per day', 'Agents', 'min', 'agent_run_minutes_median', 10, LOWER_IS_BETTER,
        ticket='BENCH-329'),
    OkrSpec('Agent run time, longest per day', 'Agents', 'min', 'agent_run_minutes_longest', 30, LOWER_IS_BETTER,
        ticket='BENCH-329'),
    OkrSpec('MCP call success', 'Agents', '%', 'mcp_call_success_pct', ticket='BENCH-197',
        fills_in='Fills in the day after agents first report their tool calls'),
    OkrSpec('Default ticket read, median tokens', 'Agents', 'count', 'task_read_tokens_median', READ_TARGET,
        LOWER_IS_BETTER, ticket='BENCH-344', fills_in=READ_FILLS_IN, graph='task_read_tokens'),
    OkrSpec('Default ticket read, p90 tokens', 'Agents', 'count', 'task_read_tokens_p90', READ_TARGET,
        LOWER_IS_BETTER, ticket='BENCH-344', fills_in=READ_FILLS_IN, graph='task_read_tokens'),
    OkrSpec('Changes Bullpen shipped per day', 'Delivery', 'count', 'changes_shipped', 30, HIGHER_IS_BETTER,
        ticket='BENCH-326'),
    OkrSpec('Slot-hours idle with work waiting per day', 'Delivery', 'h', 'bullpen_idle_slot_hours', 4,
        LOWER_IS_BETTER, ticket='BENCH-326', fills_in='Fills in after the first full day Bullpen reports'),
    OkrSpec('Agent tasks finished clean', 'Delivery', '%', 'agent_tasks_clean_pct', TARGET_PCT, HIGHER_IS_BETTER,
        ticket='BENCH-216'),
    OkrSpec('Idea to live, median per week', 'Delivery', 'h', 'idea_to_live_hours_median', ticket='BENCH-247'),
    OkrSpec('Waiting on Kevin per change', 'Delivery', 'h', 'waiting_on_kevin_hours_mean', ticket='BENCH-248'),
    OkrSpec('Rework on shipped changes', 'Delivery', '%', 'rework_pct', ticket='BENCH-249'),
    OkrSpec('Claude usage per change (estimate)', 'Delivery', '$', 'claude_usage_usd_mean', ticket='BENCH-250'),
    OkrSpec('Workbench auth coverage', 'Reliability', '%', 'auth_coverage_pct', None, HIGHER_IS_BETTER,
        ticket='BENCH-212'),
    OkrSpec('Recovery after restart', 'Reliability', 's', 'restart_recovery_seconds_mean', ticket='BENCH-213'),
)


def finished_samples(rows: list[dict], metric: str | None, today: str) -> list[dict]:
    mine = [row for row in rows if row['metric'] == metric]
    if mine and (mine[-1].get('detail') or {}).get('unreadable_repos'):
        return []
    finished = [row for row in mine if row['day'] != today or row.get('weekly')]
    if finished and (finished[-1].get('detail') or {}).get('code_failures_unchecked'):
        return []
    return [row for row in finished if row['value'] is not None]


def recent_trend(samples: list[dict]) -> dict | None:
    earlier = [sample['value'] for sample in samples[:-1]][-TREND_SAMPLES:]
    if len(earlier) < TREND_MIN_SAMPLES:
        return None
    middle = median(earlier)
    usual = round(middle, 2)
    moved = samples[-1]['value'] - middle
    if abs(moved) <= STEADY_SHARE * abs(middle):
        return {'change': 'flat', 'usual': usual}
    return {'change': 'up' if moved > 0 else 'down', 'usual': usual}


def age_hours(recorded_at: float, now: float) -> float:
    return round((now - recorded_at) / SECONDS_PER_HOUR, 1)


def summary_entry(spec: OkrSpec, rows: list[dict], now: float) -> dict:
    today = datetime.fromtimestamp(now, timezone.utc).strftime('%Y-%m-%d')
    samples = finished_samples(rows, spec.metric, today)
    sample = samples[-1] if samples else None
    return {
        'title': spec.title,
        'metric': spec.metric,
        'category': spec.category,
        'unit': spec.unit,
        'target': spec.target,
        'direction': spec.direction,
        'value': sample['value'] if sample else None,
        'day': sample['day'] if sample else None,
        'age_hours': age_hours(sample['recorded_at'], now) if sample else None,
        'live': bool(sample and sample.get('live')),
        'weekly': bool(sample and sample.get('weekly')),
        'fills_in': spec.fills_in,
        'trend': recent_trend(samples),
        'ticket': spec.ticket,
        'graph': spec.graph or spec.ticket,
    }


def build_summary(specs: tuple[OkrSpec, ...], rows: list[dict], now: float) -> list[dict]:
    return [summary_entry(spec, rows, now) for spec in specs]
