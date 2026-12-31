import json
import re
import sqlite3

from workbench.errors import Problem, require

NAME_PATTERN = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,99}')
SCHEDULE_PREFIX = 'schedule:'
SKIPPED_DETAIL = 'run skipped: '
DEFAULT_GRACE_SECONDS = 300.0
MAX_GRACE_SECONDS = 7 * 86400.0
MAX_DETAIL_LENGTH = 2000


def ensure_heartbeat_table(db: sqlite3.Connection) -> None:
    db.execute('''CREATE TABLE IF NOT EXISTS heartbeats (
        name TEXT PRIMARY KEY,
        beat_at REAL NOT NULL,
        next_due_at REAL,
        detail TEXT NOT NULL DEFAULT '',
        updated_by TEXT NOT NULL,
        skipped INTEGER NOT NULL DEFAULT 0)''')
    if 'skipped' not in {row[1] for row in db.execute('PRAGMA table_info(heartbeats)')}:
        db.execute('ALTER TABLE heartbeats ADD COLUMN skipped INTEGER NOT NULL DEFAULT 0')
        db.execute('UPDATE heartbeats SET skipped=1 WHERE name LIKE ? AND detail LIKE ?',
                   (SCHEDULE_PREFIX + '%', SKIPPED_DETAIL + '%'))


def write_heartbeat(db: sqlite3.Connection, beat: dict, actor: str, now: float) -> None:
    db.execute('''INSERT INTO heartbeats(name, beat_at, next_due_at, detail, updated_by, skipped)
        VALUES(?,?,?,?,?,?)
        ON CONFLICT(name) DO UPDATE SET beat_at=excluded.beat_at, next_due_at=excluded.next_due_at,
        detail=excluded.detail, updated_by=excluded.updated_by, skipped=excluded.skipped''',
               (beat['name'], now, beat['next_due_at'], beat['detail'], actor, beat.get('skipped', False)))


def _number(value: object, message: str) -> float:
    require(isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0, message)
    return float(value)


def validate_heartbeat(data: object, now: float) -> dict:
    require(isinstance(data, dict), 'Heartbeat payload must be a JSON object')
    name = data.get('name')
    require(isinstance(name, str) and NAME_PATTERN.fullmatch(name) is not None,
            'name must be 1-100 letters, digits, ".", "_", ":" or "-"')
    require(not name.startswith(SCHEDULE_PREFIX), 'schedule: heartbeats are written by schedule runs')
    has_due, has_every = data.get('next_due_at') is not None, data.get('every_seconds') is not None
    require(has_due != has_every, 'Send next_due_at (timestamp of the next expected run) or every_seconds, not both')
    if has_due:
        next_due_at = _number(data['next_due_at'], 'next_due_at must be a timestamp')
        require(next_due_at > now, 'next_due_at must be in the future')
    else:
        next_due_at = now + _number(data['every_seconds'], 'every_seconds must be a positive number')
    detail = data.get('detail', '')
    require(isinstance(detail, str) and len(detail) <= MAX_DETAIL_LENGTH, 'detail must be a short string')
    return {'name': name, 'next_due_at': next_due_at, 'detail': detail}


def grace_of(query: dict) -> float:
    raw = query.get('grace_seconds')
    if raw in (None, ''):
        return DEFAULT_GRACE_SECONDS
    try:
        grace = float(raw)
    except (TypeError, ValueError) as error:
        raise Problem(400, 'grace_seconds must be a number') from error
    require(0 <= grace <= MAX_GRACE_SECONDS, 'grace_seconds must be between 0 and 604800')
    return grace


def _item(name: str, beat_at: float | None, next_due_at: float | None, detail: str, clock: tuple[float, float]) -> dict:
    now, grace = clock
    late_by = None if next_due_at is None else now - next_due_at
    late = late_by is not None and late_by > grace
    return {'name': name, 'beat_at': beat_at, 'next_due_at': next_due_at, 'detail': detail,
            'late': late, 'late_by_seconds': round(late_by) if late else 0, 'skipped': False}


def heartbeat_report(db: sqlite3.Connection, now: float, grace: float) -> dict:
    clock = (now, grace)
    beats = {row['name']: row for row in db.execute('SELECT * FROM heartbeats')}
    items = []
    for row in db.execute('''SELECT id, title, next_run_at, last_run_at, recurrence FROM schedules
            WHERE status='enabled' AND enabled=1 ORDER BY id'''):
        beat = beats.get(SCHEDULE_PREFIX + row['id'])
        label = json.loads(row['recurrence']).get('label', '')
        item = _item(SCHEDULE_PREFIX + row['id'], beat['beat_at'] if beat else row['last_run_at'],
                     row['next_run_at'], f"{row['title']} ({label})", clock)
        items.append({**item, 'skipped': bool(beat and beat['skipped'])})
    for name in sorted(beats):
        if not name.startswith(SCHEDULE_PREFIX):
            row = beats[name]
            items.append(_item(name, row['beat_at'], row['next_due_at'], row['detail'], clock))
    return {'checked_at': now, 'grace_seconds': grace, 'late': [item['name'] for item in items if item['late']],
            'items': items}
