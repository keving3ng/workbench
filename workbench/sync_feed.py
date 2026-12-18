"""BENCH-222: the change feed Boardroom pulls on a schedule. Workbench only answers reads; it never writes to Boardroom.

One call returns what changed after a cursor: tasks by (updated_at, id), task events by id (dispatch events carry the
usage record) and agent run metrics by (recorded_at, agent, run_key). The cursor is opaque to callers: pass back the
`cursor` of the previous page, or nothing for the first pull. Each stream is capped at `limit` rows per page and
`more` says whether any stream had rows left over. Writes take their timestamp inside the write lock, so a later
commit never carries an earlier updated_at than one already returned.
"""
import base64
import binascii
import json
import sqlite3

from workbench.errors import Problem
from workbench.run_metrics import TABLE as RUN_TABLE

DEFAULT_LIMIT = 200
MAX_LIMIT = 1000
START = {'task': [0.0, ''], 'event': 0, 'run': [0.0, '', '']}


def encode_cursor(position: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(position, sort_keys=True).encode()).decode()


def decode_cursor(value: str | None) -> dict:
    if not value:
        return dict(START)
    try:
        position = json.loads(base64.urlsafe_b64decode(value.encode()))
        task_at, task_id = position['task']
        run_at, run_agent, run_key = position['run']
        return {
            'task': [float(task_at), str(task_id)],
            'event': int(position['event']),
            'run': [float(run_at), str(run_agent), str(run_key)],
        }
    except (binascii.Error, ValueError, TypeError, KeyError, AttributeError) as error:
        raise Problem(400, 'cursor is not one this feed issued') from error


def page_limit(value: str | None) -> int:
    if value is None:
        return DEFAULT_LIMIT
    try:
        limit = int(value)
    except ValueError as error:
        raise Problem(400, f'limit must be a whole number from 1 to {MAX_LIMIT}') from error
    if not 1 <= limit <= MAX_LIMIT:
        raise Problem(400, f'limit must be a whole number from 1 to {MAX_LIMIT}')
    return limit


def changed_task_ids(db: sqlite3.Connection, after: list, limit: int) -> list[sqlite3.Row]:
    at, task_id = after
    return db.execute(
        'SELECT id, updated_at FROM tasks WHERE updated_at > ? OR (updated_at = ? AND id > ?) '
        'ORDER BY updated_at, id LIMIT ?',
        (at, at, task_id, limit + 1),
    ).fetchall()


def new_events(db: sqlite3.Connection, after: int, limit: int) -> list[dict]:
    rows = db.execute('SELECT * FROM events WHERE id > ? ORDER BY id LIMIT ?', (after, limit + 1)).fetchall()
    return [dict(row) for row in rows]


def new_runs(db: sqlite3.Connection, after: list, limit: int) -> list[dict]:
    at, agent, run_key = after
    rows = db.execute(
        f'SELECT * FROM {RUN_TABLE} WHERE recorded_at > ? OR (recorded_at = ? AND (agent > ? OR '
        '(agent = ? AND run_key > ?))) ORDER BY recorded_at, agent, run_key LIMIT ?',
        (at, at, agent, agent, run_key, limit + 1),
    ).fetchall()
    return [dict(row) for row in rows]
