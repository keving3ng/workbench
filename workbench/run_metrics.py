"""BENCH-176: loop metrics for each agent run, and the per-agent, per-day summary the Boardroom reads."""

import sqlite3
import time
from datetime import UTC, datetime

from workbench.errors import Problem, require, string

RUN_OUTCOMES = ('succeeded', 'failed')


def ensure_run_metrics_table(db: sqlite3.Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS agent_run_metrics (
            run_key TEXT PRIMARY KEY,
            agent TEXT NOT NULL,
            task_id TEXT,
            turns INTEGER NOT NULL,
            tool_calls INTEGER NOT NULL,
            outcome TEXT NOT NULL,
            duration_seconds REAL NOT NULL,
            started_at REAL NOT NULL,
            day TEXT NOT NULL,
            recorded_at REAL NOT NULL
        )
    ''')
    db.execute('CREATE INDEX IF NOT EXISTS agent_run_metrics_day_agent ON agent_run_metrics(day, agent)')


def count_field(data: dict, field: str) -> int:
    value = data.get(field)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise Problem(400, f'{field} must be a whole number of zero or more')
    return value


def duration_field(data: dict) -> float:
    value = data.get('duration_seconds')
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise Problem(400, 'duration_seconds must be a number of zero or more')
    return float(value)


def started_field(data: dict) -> float:
    value = data.get('started_at')
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise Problem(400, 'started_at must be an epoch time')
    return float(value)


def validate_run(data: dict) -> dict:
    """Check one run report and return the row to store. Raises Problem on any bad field."""
    outcome = data.get('outcome')
    require(outcome in RUN_OUTCOMES, 'outcome must be succeeded or failed')
    task_id = data.get('task_id')
    require(task_id is None or isinstance(task_id, str), 'task_id must be text')
    started_at = started_field(data)
    return {
        'run_key': string(data, 'run_key', required=True, limit=200),
        'agent': string(data, 'agent', required=True, limit=100),
        'task_id': task_id,
        'turns': count_field(data, 'turns'),
        'tool_calls': count_field(data, 'tool_calls'),
        'outcome': outcome,
        'duration_seconds': duration_field(data),
        'started_at': started_at,
        'day': datetime.fromtimestamp(started_at, tz=UTC).strftime('%Y-%m-%d'),
    }


def insert_run(db: sqlite3.Connection, row: dict) -> dict:
    """Store one run. A run key can be recorded once, so a retried report is refused rather than counted twice."""
    existing = db.execute('SELECT run_key FROM agent_run_metrics WHERE run_key=?', (row['run_key'],)).fetchone()
    require(existing is None, 'This run is already recorded', 409)
    stored = {**row, 'recorded_at': time.time()}
    db.execute(
        '''INSERT INTO agent_run_metrics (run_key, agent, task_id, turns, tool_calls, outcome,
           duration_seconds, started_at, day, recorded_at)
           VALUES (:run_key, :agent, :task_id, :turns, :tool_calls, :outcome, :duration_seconds,
           :started_at, :day, :recorded_at)''',
        stored,
    )
    return stored


def summary(db: sqlite3.Connection) -> list[dict]:
    """Runs per agent per day: counts, failures, totals and the mean duration."""
    rows = db.execute(
        '''SELECT day, agent,
              COUNT(*) AS runs,
              SUM(CASE WHEN outcome = 'failed' THEN 1 ELSE 0 END) AS failed,
              SUM(turns) AS turns,
              SUM(tool_calls) AS tool_calls,
              AVG(duration_seconds) AS mean_duration_seconds
           FROM agent_run_metrics
           GROUP BY day, agent
           ORDER BY day DESC, agent'''
    ).fetchall()
    return [dict(row) for row in rows]
