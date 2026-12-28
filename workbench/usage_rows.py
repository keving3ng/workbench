import json
import re
import sqlite3
from datetime import UTC, datetime, timedelta

from workbench.errors import Problem, require

TABLE = 'usage_rows'
UNATTRIBUTED = 'unattributed'
TOKEN_FIELDS = ('input_tokens', 'output_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens')
ADDED_COLUMNS = {'run_id': 'TEXT', 'attempt': 'INTEGER', 'model_usage': 'TEXT',
                 'chosen_model': 'TEXT'}
DETAIL_FIELDS = ('machine', 'model', *TOKEN_FIELDS, 'estimated_cost_usd', 'quality_flags', *ADDED_COLUMNS)
SLUG = re.compile(r'[a-z][a-z0-9_-]{0,39}')
KEY_LIMIT = 300
SESSION_LIMIT = 200
TASK_LIMIT = 80
MODEL_LIMIT = 300
FLAG_LIMIT = 10
MODEL_USAGE_LIMIT = 20
INTERRUPTED = 'interrupted'
FUTURE_SKEW = timedelta(minutes=10)
BODY_LIMIT = 16 * 1024
DEFAULT_DAYS = 7
MAX_DAYS = 366
ITEM_LIMIT = 100
MAX_COST_USD = 1_000_000


def ensure_usage_rows_table(db: sqlite3.Connection) -> None:
    db.execute(f'''
        CREATE TABLE IF NOT EXISTS {TABLE} (
            reporter TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            session_id TEXT NOT NULL,
            task_id TEXT,
            source TEXT NOT NULL,
            machine TEXT,
            model TEXT,
            input_tokens INTEGER,
            output_tokens INTEGER,
            cache_read_input_tokens INTEGER,
            cache_creation_input_tokens INTEGER,
            estimated_cost_usd REAL,
            quality_flags TEXT,
            recorded_at TEXT NOT NULL,
            received_at REAL NOT NULL,
            reconciled_at REAL,
            PRIMARY KEY (reporter, idempotency_key)
        )
    ''')
    db.execute(f'CREATE INDEX IF NOT EXISTS {TABLE}_recorded ON {TABLE}(recorded_at)')
    present = {column[1] for column in db.execute(f'PRAGMA table_info({TABLE})')}
    for name, column_type in ADDED_COLUMNS.items():
        if name not in present:
            db.execute(f'ALTER TABLE {TABLE} ADD COLUMN {name} {column_type}')


def text_field(data: dict, field: str, limit: int, optional: bool = False) -> str | None:
    value = data.get(field)
    if optional and value in (None, ''):
        return None
    require(isinstance(value, str) and value.strip() and len(value) <= limit,
            f'{field} must be text of 1 to {limit} characters')
    return value


def slug_field(data: dict, field: str, optional: bool = False) -> str | None:
    value = data.get(field)
    if optional and value is None:
        return None
    require(isinstance(value, str) and SLUG.fullmatch(value), f'{field} must be a lowercase name')
    return value


def count_or_unknown(data: dict, field: str) -> int | None:
    value = data.get(field)
    if value is None:
        return None
    require(not isinstance(value, bool) and isinstance(value, int) and value >= 0,
            f'{field} must be a whole number of zero or more, or null when unknown')
    return value


def cost_or_unknown(data: dict) -> float | None:
    value = data.get('estimated_cost_usd')
    if value is None:
        return None
    require(not isinstance(value, bool) and isinstance(value, (int, float)) and 0 <= value < MAX_COST_USD,
            'estimated_cost_usd must be a number of zero or more, or null when unknown')
    return float(value)


def flags_or_unknown(data: dict) -> str | None:
    value = data.get('quality_flags')
    if value is None:
        return None
    require(isinstance(value, list) and len(value) <= FLAG_LIMIT
            and all(isinstance(flag, str) and SLUG.fullmatch(flag) for flag in value),
            f'quality_flags must be a list of at most {FLAG_LIMIT} lowercase names')
    return json.dumps(sorted(set(value)))


def model_usage_or_unknown(data: dict) -> str | None:
    value = data.get('model_usage')
    if value is None:
        return None
    require(isinstance(value, dict) and 0 < len(value) <= MODEL_USAGE_LIMIT
            and all(0 < len(model) <= MODEL_LIMIT and isinstance(counts, dict) for model, counts in value.items()),
            f'model_usage must map 1 to {MODEL_USAGE_LIMIT} model names to token counts')
    kept = {model: {field: count_or_unknown(counts, field) for field in TOKEN_FIELDS}
            for model, counts in value.items()}
    return json.dumps(kept, sort_keys=True)


def recorded_field(data: dict, now: float) -> str:
    value = data.get('recorded_at')
    try:
        moment = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        moment = None
    require(moment is not None and moment.tzinfo is not None, 'recorded_at must be an ISO time with a time zone')
    moment = moment.astimezone(UTC)
    require(moment <= datetime.fromtimestamp(now, UTC) + FUTURE_SKEW, 'recorded_at is in the future')
    return moment.isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def identity_fields(data: dict) -> tuple[str, str, str | None]:
    key = text_field(data, 'idempotency_key', KEY_LIMIT)
    session = text_field(data, 'session_id', SESSION_LIMIT)
    task_id = text_field(data, 'task_id', TASK_LIMIT, optional=True)
    stem = f'{session}:{task_id or UNATTRIBUTED}'
    require(key == stem or key.startswith(stem + ':'),
            'idempotency_key must be session_id:task_id (or :unattributed), optionally followed by :turn')
    return key, session, task_id


def validate_usage_row(data: dict, actor: str, now: float) -> dict:
    require(data.get('agent', actor) == actor, 'Usage can only be reported by the authenticated agent', 403)
    key, session, task_id = identity_fields(data)
    return {
        'reporter': actor,
        'idempotency_key': key,
        'session_id': session,
        'task_id': task_id,
        'source': slug_field(data, 'source'),
        'machine': slug_field(data, 'machine', optional=True),
        'model': text_field(data, 'model', MODEL_LIMIT, optional=True),
        **{field: count_or_unknown(data, field) for field in TOKEN_FIELDS},
        'estimated_cost_usd': cost_or_unknown(data),
        'quality_flags': flags_or_unknown(data),
        'run_id': text_field(data, 'run_id', SESSION_LIMIT, optional=True),
        'attempt': count_or_unknown(data, 'attempt'),
        'model_usage': model_usage_or_unknown(data),
        'chosen_model': text_field(data, 'chosen_model', MODEL_LIMIT, optional=True),
        'recorded_at': recorded_field(data, now),
    }


def public(row: dict) -> dict:
    decoded = {name: json.loads(row[name]) if row.get(name) else row.get(name)
               for name in ('quality_flags', 'model_usage')}
    return {**row, **decoded}


def interrupted(flags: str | None) -> bool:
    return INTERRUPTED in json.loads(flags or '[]')


def resumes(stored: dict, row: dict) -> bool:
    return interrupted(stored['quality_flags']) and not interrupted(row['quality_flags']) \
        and row['output_tokens'] is not None


def resumed_fields(stored: dict, row: dict) -> dict:
    return {field: row[field] for field in DETAIL_FIELDS
            if (row[field] is not None or field == 'quality_flags') and row[field] != stored[field]}


def reconcile(db: sqlite3.Connection, stored: dict, row: dict, now: float) -> dict:
    resumed = resumes(stored, row)
    compared = () if resumed else DETAIL_FIELDS
    clashes = sorted(
        field for field in ('session_id', 'task_id', 'source', 'recorded_at', *compared)
        if stored[field] is not None and row[field] is not None and stored[field] != row[field]
    )
    if clashes:
        raise Problem(409, 'A different usage row already holds this idempotency_key; the first one is kept',
                      'usage_row_conflict', {'idempotency_key': row['idempotency_key'], 'fields': clashes})
    filled = resumed_fields(stored, row) if resumed else {
        field: row[field] for field in DETAIL_FIELDS if stored[field] is None and row[field] is not None
    }
    if not filled:
        raise Problem(409, 'This usage row is already recorded', 'usage_row_duplicate',
                      {'idempotency_key': row['idempotency_key']})
    assignments = ', '.join(f'{field}=:{field}' for field in filled)
    db.execute(
        f'UPDATE {TABLE} SET {assignments}, reconciled_at=:now WHERE reporter=:reporter AND idempotency_key=:key',
        {**filled, 'now': now, 'reporter': row['reporter'], 'key': row['idempotency_key']},
    )
    return {**stored, **filled, 'reconciled_at': now, 'reconciled': sorted(filled)}


def record_usage_row(db: sqlite3.Connection, row: dict, now: float) -> tuple[int, dict]:
    stored = db.execute(
        f'SELECT * FROM {TABLE} WHERE reporter=? AND idempotency_key=?', (row['reporter'], row['idempotency_key'])
    ).fetchone()
    if stored is not None:
        return 200, public(reconcile(db, dict(stored), row, now))
    columns = [*row, 'received_at']
    db.execute(
        f'INSERT INTO {TABLE} ({", ".join(columns)}) VALUES ({", ".join(":" + name for name in columns)})',
        {**row, 'received_at': now},
    )
    return 201, public({**row, 'received_at': now, 'reconciled_at': None})


def days_param(query: dict) -> int:
    raw = query.get('days', str(DEFAULT_DAYS))
    require(raw.isdigit() and 1 <= int(raw) <= MAX_DAYS, f'days must be a whole number from 1 to {MAX_DAYS}')
    return int(raw)


def known_sum(field: str) -> str:
    return f'SUM({field}) AS {field}, SUM({field} IS NULL) AS {field}_unknown'


def usage_report(db: sqlite3.Connection, reporter: str | None, query: dict, now: float) -> dict:
    since = (datetime.fromtimestamp(now, UTC) - timedelta(days=days_param(query))).isoformat().replace('+00:00', 'Z')
    where, params = ['recorded_at >= ?'], [since]
    if reporter is not None:
        where.append('reporter = ?')
        params.append(reporter)
    if query.get('idempotency_key'):
        where.append('idempotency_key = ?')
        params.append(query['idempotency_key'])
    clause = ' AND '.join(where)
    sums = ', '.join(known_sum(field) for field in (*TOKEN_FIELDS, 'estimated_cost_usd'))
    tickets = db.execute(
        f'''SELECT COALESCE(task_id, ?) AS ticket, COUNT(*) AS rows, COUNT(DISTINCT session_id) AS sessions, {sums},
              SUM(quality_flags IS NOT NULL AND quality_flags != '[]') AS flagged_rows
           FROM {TABLE} WHERE {clause} GROUP BY ticket ORDER BY ticket''',
        (UNATTRIBUTED, *params),
    ).fetchall()
    items = db.execute(
        f'SELECT * FROM {TABLE} WHERE {clause} ORDER BY recorded_at DESC LIMIT {ITEM_LIMIT}', params
    ).fetchall()
    return {'since': since, 'tickets': [dict(row) for row in tickets], 'items': [public(dict(row)) for row in items]}

