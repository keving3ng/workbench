import json
import sqlite3
from datetime import date

from workbench.errors import Problem, require, string

TABLE = 'follow_ups'
TITLE_LIMIT = 300
SOURCE_LIMIT = 1000
KEY_LIMIT = 200


def ensure_follow_up_table(db: sqlite3.Connection) -> None:
    db.execute(f'''CREATE TABLE IF NOT EXISTS {TABLE} (
        key TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), title TEXT NOT NULL,
        due TEXT NOT NULL, source TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0, created_by TEXT NOT NULL,
        created_at REAL NOT NULL, updated_at REAL NOT NULL)''')


def calendar_day(value: object) -> str:
    message = 'due must be a date like 2027-01-31'
    try:
        require(date.fromisoformat(value).isoformat() == value, message)
    except (TypeError, ValueError) as error:
        raise Problem(400, message) from error
    return value


def find(db: sqlite3.Connection, key: str) -> dict | None:
    row = db.execute(f'SELECT * FROM {TABLE} WHERE key=?', (key,)).fetchone()
    return None if row is None else {**dict(row), 'done': bool(row['done'])}


def merged(old: dict | None, data: dict) -> dict:
    values = {'done': False, **(old or {}), **{name: value for name, value in data.items() if value is not None}}
    require(isinstance(values['done'], bool), 'done must be true or false')
    return {
        'project_id': string(values, 'project_id', required=True),
        'title': string(values, 'title', required=True, limit=TITLE_LIMIT),
        'due': calendar_day(values.get('due')),
        'source': string(values, 'source', required=True, limit=SOURCE_LIMIT),
        'done': values['done'],
    }


def write(db: sqlite3.Connection, key: str, fields: dict, actor: str, now: float) -> None:
    db.execute(
        f'INSERT INTO {TABLE}(key,project_id,title,due,source,done,created_by,created_at,updated_at) '
        'VALUES(:key,:project_id,:title,:due,:source,:done,:actor,:now,:now) ON CONFLICT(key) DO UPDATE SET '
        'project_id=excluded.project_id,title=excluded.title,due=excluded.due,source=excluded.source,'
        'done=excluded.done,updated_at=excluded.updated_at',
        {**fields, 'key': key, 'actor': actor, 'now': now},
    )


def event_body(key: str, fields: dict) -> str:
    return json.dumps({'follow_up': key, **fields})


def every_follow_up(db: sqlite3.Connection) -> list[dict]:
    return [find(db, row['key']) for row in db.execute(f'SELECT key FROM {TABLE} ORDER BY key').fetchall()]
