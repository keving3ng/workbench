import math
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from statistics import median

from workbench.errors import Problem, require

RUN_OUTCOMES = ('succeeded', 'failed')
TABLE = 'agent_run_loop'
RUN_KEY_LIMIT = 200
MINUTE_SECONDS = 60
REPORT_DAYS = 30
MINUTES_RULE = (
    'Agent run time: minutes from claim to last activity of each reported run, by the UTC day it started. '
    'Runs with no turns are left out, and runs stopped by a release are never reported.'
)


def ensure_run_metrics_table(db: sqlite3.Connection) -> None:
    db.execute(f'''
        CREATE TABLE IF NOT EXISTS {TABLE} (
            agent TEXT NOT NULL,
            run_key TEXT NOT NULL,
            task_id TEXT,
            turns INTEGER NOT NULL,
            tool_calls INTEGER NOT NULL,
            outcome TEXT NOT NULL,
            duration_seconds REAL NOT NULL,
            started_at REAL NOT NULL,
            day TEXT NOT NULL,
            recorded_at REAL NOT NULL,
            PRIMARY KEY (agent, run_key)
        )
    ''')
    db.execute(f'CREATE INDEX IF NOT EXISTS {TABLE}_day_agent ON {TABLE}(day, agent)')


def count_field(data: dict, field: str) -> int:
    value = data.get(field)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise Problem(400, f'{field} must be a whole number of zero or more')
    return value


def duration_field(data: dict) -> float:
    value = data.get('duration_seconds')
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise Problem(400, 'duration_seconds must be a number of zero or more')
    return float(value)


def started_field(data: dict) -> float:
    value = data.get('started_at')
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise Problem(400, 'started_at must be an epoch time')
    return float(value)


def run_key_field(data: dict) -> str:
    value = data.get('run_key')
    if not isinstance(value, str) or not value.strip() or len(value) > RUN_KEY_LIMIT:
        raise Problem(400, 'run_key must be text of 1 to 200 characters')
    return value


def validate_run(data: dict, actor: str) -> dict:
    named = data.get('agent', actor)
    require(named == actor, 'A run can only be recorded for the authenticated agent', 403)
    outcome = data.get('outcome')
    require(outcome in RUN_OUTCOMES, 'outcome must be succeeded or failed')
    task_id = data.get('task_id')
    require(task_id is None or isinstance(task_id, str), 'task_id must be text')
    started_at = started_field(data)
    return {
        'agent': actor,
        'run_key': run_key_field(data),
        'task_id': task_id,
        'turns': count_field(data, 'turns'),
        'tool_calls': count_field(data, 'tool_calls'),
        'outcome': outcome,
        'duration_seconds': duration_field(data),
        'started_at': started_at,
        'day': datetime.fromtimestamp(started_at, tz=UTC).strftime('%Y-%m-%d'),
    }


def insert_run(db: sqlite3.Connection, row: dict) -> dict:
    existing = db.execute(
        f'SELECT run_key FROM {TABLE} WHERE agent=? AND run_key=?', (row['agent'], row['run_key'])
    ).fetchone()
    require(existing is None, 'This run is already recorded', 409)
    stored = {**row, 'recorded_at': time.time()}
    db.execute(
        f'''INSERT INTO {TABLE} (agent, run_key, task_id, turns, tool_calls, outcome,
           duration_seconds, started_at, day, recorded_at)
           VALUES (:agent, :run_key, :task_id, :turns, :tool_calls, :outcome, :duration_seconds,
           :started_at, :day, :recorded_at)''',
        stored,
    )
    return stored


def summary(db: sqlite3.Connection) -> list[dict]:
    rows = db.execute(
        f'''SELECT day, agent,
              COUNT(*) AS runs,
              SUM(CASE WHEN outcome = 'failed' THEN 1 ELSE 0 END) AS failed,
              SUM(turns) AS turns,
              SUM(tool_calls) AS tool_calls,
              AVG(duration_seconds) AS mean_duration_seconds
           FROM {TABLE}
           GROUP BY day, agent
           ORDER BY day DESC, agent'''
    ).fetchall()
    return [dict(row) for row in rows]


def minutes_report(db: sqlite3.Connection, now: float) -> dict:
    today = datetime.fromtimestamp(now, tz=UTC)
    span = tuple(day.strftime('%Y-%m-%d') for day in (today - timedelta(days=REPORT_DAYS - 1), today))
    minutes: dict[str, list[float]] = {}
    for row in db.execute(f'SELECT day, duration_seconds FROM {TABLE} WHERE turns > 0 AND day BETWEEN ? AND ?', span):
        minutes.setdefault(row['day'], []).append(row['duration_seconds'] / MINUTE_SECONDS)
    daily = [{'day': day, 'median_minutes': round(median(values), 1), 'longest_minutes': round(max(values), 1)}
             for day, values in sorted(minutes.items())]
    return {'rule': MINUTES_RULE, 'daily': daily}
