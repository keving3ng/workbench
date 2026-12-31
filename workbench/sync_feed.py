import base64
import binascii
import json
import sqlite3

from workbench.errors import Problem, require_sqlite_integer
from workbench.event_kinds import AUTHOR_SIGNED_IN, author_signed_in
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
        event_id = int(position['event'])
        require_sqlite_integer(event_id, 'cursor')
        return {
            'task': [float(task_at), str(task_id)],
            'event': event_id,
            'run': [float(run_at), str(run_agent), str(run_key)],
        }
    except (binascii.Error, ValueError, OverflowError, TypeError, KeyError, AttributeError) as error:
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
    return [{**dict(row), AUTHOR_SIGNED_IN: author_signed_in(row)} for row in rows]


def new_runs(db: sqlite3.Connection, after: list, limit: int) -> list[dict]:
    at, agent, run_key = after
    rows = db.execute(
        f'SELECT * FROM {RUN_TABLE} WHERE recorded_at > ? OR (recorded_at = ? AND (agent > ? OR '
        '(agent = ? AND run_key > ?))) ORDER BY recorded_at, agent, run_key LIMIT ?',
        (at, at, agent, agent, run_key, limit + 1),
    ).fetchall()
    return [dict(row) for row in rows]
