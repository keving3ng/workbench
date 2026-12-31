import json
import logging
import re
import sqlite3
import time
from datetime import datetime, timedelta
from typing import NamedTuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from workbench.errors import Problem, page_numbers, require, require_choice, require_current_version, string
from workbench.heartbeats import SCHEDULE_PREFIX, SKIPPED_DETAIL, heartbeat_report, validate_heartbeat, write_heartbeat
from workbench.paused import project_is_active
from workbench.search_index import index_search_item
from workbench.work_types import WORK_TYPES

LOG = logging.getLogger('workbench.schedules')

CRON_FIELD_COUNT = 5
DECEMBER = 12
MAX_CLOCK_SECONDS = 100_000_000_000
MAX_COMPLEXITY = 10
MAX_HOUR = 23
MAX_LABELS = 30
MAX_LABEL_LENGTH = 100
MAX_MINUTE = 59
MIN_CLOCK_SECONDS = 0
MIN_INTERVAL_SECONDS = 60
SUNDAY_ALIAS = 7

SCHEDULE_STATES = ('enabled', 'paused')
SCHEDULE_PRIORITIES = (1, 2)
CRON_ALIASES = {
    '@hourly': '0 * * * *',
    '@daily': '0 0 * * *',
    '@midnight': '0 0 * * *',
    '@weekly': '0 0 * * 0',
    '@monthly': '0 0 1 * *',
}


def _parse_hhmm(value: object) -> tuple[str, int, int]:
    require(isinstance(value, str), 'Daily recurrence time must be HH:MM')
    match = re.fullmatch(r'(\d{1,2}):(\d{2})', value.strip())
    require(match is not None, 'Daily recurrence time must be HH:MM (00:00 to 23:59)')
    hour, minute = int(match.group(1)), int(match.group(2))
    require(0 <= hour <= MAX_HOUR and 0 <= minute <= MAX_MINUTE, 'Daily recurrence time must be HH:MM (00:00 to 23:59)')
    return f'{hour:02d}:{minute:02d}', hour, minute


def _parse_cron_field(field: str, minimum: int, maximum: int, is_dow: bool = False) -> list[int]:
    values = set()
    for part in field.split(','):
        part = part.strip()
        require(bool(part), 'Invalid cron expression field')
        step = 1
        if '/' in part:
            base, step_str = part.split('/', 1)
            require(step_str.isdigit() and int(step_str) > 0, f'Invalid cron step: {part}')
            step = int(step_str)
        else:
            base = part
        if base == '*':
            start, end = minimum, maximum
        elif '-' in base:
            lo_str, hi_str = base.split('-', 1)
            require(lo_str.isdigit() and hi_str.isdigit(), f'Invalid cron range: {part}')
            start, end = int(lo_str), int(hi_str)
        else:
            require(base.isdigit(), f'Invalid cron value: {part}')
            val = int(base)
            if is_dow and val == SUNDAY_ALIAS:
                val = 0
            start = end = val
        max_allowed = 7 if is_dow else maximum
        require(minimum <= start <= max_allowed and minimum <= end <= max_allowed and start <= end,
                f'Cron value out of range ({minimum}-{maximum}): {part}')
        for v in range(start, end + 1, step):
            values.add(0 if (is_dow and v == SUNDAY_ALIAS) else v)
    require(bool(values), 'Cron field matched no values')
    return sorted(values)


def parse_cron(expression: str) -> dict:
    require(isinstance(expression, str) and bool(expression.strip()), 'Cron expression must be a non-empty string')
    raw = expression.strip()
    normalized = CRON_ALIASES.get(raw.lower(), raw)
    parts = normalized.split()
    require(len(parts) == CRON_FIELD_COUNT, 'Cron expression must have 5 fields (minute hour day month weekday)')
    minutes = _parse_cron_field(parts[0], 0, 59)
    hours = _parse_cron_field(parts[1], 0, 23)
    days = _parse_cron_field(parts[2], 1, 31)
    months = _parse_cron_field(parts[3], 1, 12)
    weekdays = _parse_cron_field(parts[4], 0, 6, is_dow=True)
    return {
        'minutes': set(minutes),
        'hours': set(hours),
        'days': set(days),
        'months': set(months),
        'weekdays': set(weekdays),
        'dom_wild': parts[2].strip() == '*',
        'dow_wild': parts[4].strip() == '*',
    }


INTERVAL_KEYS = (
    'hours',
    'every_hours',
    'interval_hours',
    'minutes',
    'every_minutes',
    'interval_minutes',
    'seconds',
    'interval_seconds',
)
DAILY_RE = re.compile(r'(?:daily(?:\s+at|\s*@)?\s*)(\d{1,2}:\d{2})(\s*utc)?')
INTERVAL_RE = re.compile(
    r'(?:every\s+)?(\d+(?:\.\d+)?)\s*(h|hr|hrs|hour|hours|m|min|mins|minute|minutes|d|day|days)'
)
MAX_INTERVAL_SECONDS = 366 * 86400
INTERVAL_RANGE = 'Interval recurrence must be between 60 seconds and 366 days'
SECONDS_PER_HOUR = 3600
SECONDS_PER_MINUTE = 60


def _recurrence_from_string(raw: str) -> dict:
    text = raw.strip()
    require(bool(text), 'recurrence is required')
    lower = text.lower()
    daily_match = DAILY_RE.fullmatch(lower)
    if daily_match:
        daily = {'kind': 'daily', 'time': daily_match.group(1)}
        return {**daily, 'timezone': 'UTC'} if daily_match.group(2) else daily
    interval_match = INTERVAL_RE.fullmatch(lower)
    if not interval_match:
        return {'kind': 'cron', 'cron': text}
    amount = float(interval_match.group(1))
    unit = interval_match.group(2)[0]
    if unit == 'd':
        return {'kind': 'interval', 'hours': amount * 24}
    if unit == 'h':
        return {'kind': 'interval', 'hours': amount}
    return {'kind': 'interval', 'minutes': amount}


def _recurrence_text(value: object, field: str) -> str:
    require(value is None or isinstance(value, str), f'{field} must be text')
    return (value or '').strip()


def _recurrence_kind(raw: dict) -> str:
    kind = _recurrence_text(raw.get('kind') or raw.get('type'), 'recurrence.kind').lower()
    if kind:
        return kind
    if any(key in raw for key in INTERVAL_KEYS):
        return 'interval'
    if any(key in raw for key in ('time', 'at')):
        return 'daily'
    if any(key in raw for key in ('cron', 'expression')):
        return 'cron'
    return kind


def _positive_number(value: object, message: str) -> float:
    require(isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0, message)
    require(value <= MAX_INTERVAL_SECONDS, INTERVAL_RANGE)
    return float(value)


def _interval_total_seconds(raw: dict) -> float:
    hours = raw.get('hours', raw.get('every_hours', raw.get('interval_hours')))
    minutes = raw.get('minutes', raw.get('every_minutes', raw.get('interval_minutes')))
    seconds = raw.get('seconds', raw.get('interval_seconds'))
    total_seconds = 0.0
    if hours is not None or minutes is not None:
        if hours is not None:
            total_seconds += _positive_number(hours, 'Interval hours must be a positive number') * SECONDS_PER_HOUR
        if minutes is not None:
            total_seconds += (
                _positive_number(minutes, 'Interval minutes must be a positive number') * SECONDS_PER_MINUTE
            )
    elif seconds is not None:
        total_seconds += _positive_number(seconds, 'Interval seconds must be a positive number')
    return total_seconds


def _normalize_interval(raw: dict) -> dict:
    total_seconds = _interval_total_seconds(raw)
    require(
        MIN_INTERVAL_SECONDS <= total_seconds <= MAX_INTERVAL_SECONDS,
        INTERVAL_RANGE,
    )
    total_seconds_int = round(total_seconds)
    result = {'kind': 'interval', 'seconds': total_seconds_int}
    if total_seconds_int % SECONDS_PER_HOUR == 0:
        hrs = total_seconds_int // SECONDS_PER_HOUR
        result['hours'] = hrs
        result['label'] = f'Every {hrs} hour' + ('' if hrs == 1 else 's')
    elif total_seconds_int % SECONDS_PER_MINUTE == 0:
        mins = total_seconds_int // SECONDS_PER_MINUTE
        result['minutes'] = mins
        result['label'] = f'Every {mins} minute' + ('' if mins == 1 else 's')
    else:
        result['label'] = f'Every {total_seconds_int} seconds'
    return result


def _zone_name(raw: dict) -> str:
    name = raw.get('timezone', 'UTC')
    require(isinstance(name, str) and name.strip() != '', 'recurrence.timezone must be an IANA zone name')
    name = name.strip()
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise Problem(400, f'Unknown recurrence.timezone {name!r}; use an IANA zone such as America/Toronto') from error
    return name


def _with_zone(spec: dict, zone: str) -> dict:
    if zone == 'UTC':
        return spec
    return {**spec, 'timezone': zone, 'label': f"{spec['label']} {zone}"}


def _zone_of(spec: dict) -> ZoneInfo:
    return ZoneInfo(spec.get('timezone', 'UTC'))


def _keeping_zone(sent: object, stored: dict) -> object:
    if not isinstance(sent, dict) or 'timezone' in sent or 'timezone' not in stored:
        return sent
    return {**sent, 'timezone': stored['timezone']}


def normalize_recurrence(raw: str | dict) -> dict:
    if isinstance(raw, str):
        raw = _recurrence_from_string(raw)
    require(isinstance(raw, dict), 'recurrence must be an object or recurrence string')
    kind = _recurrence_kind(raw)
    require(kind in ('interval', 'daily', 'cron'), 'recurrence.kind must be interval, daily, or cron')
    if kind == 'interval':
        return _normalize_interval(raw)
    if kind == 'daily':
        hhmm, _, _ = _parse_hhmm(raw.get('time') or raw.get('at'))
        return _with_zone({'kind': 'daily', 'time': hhmm, 'label': f'Daily at {hhmm}'}, _zone_name(raw))
    expr = _recurrence_text(raw.get('cron') or raw.get('expression'), 'cron')
    parse_cron(expr)
    return _with_zone({
        'kind': 'cron',
        'cron': expr,
        'expression': expr,
        'label': f'Cron ({expr})',
    }, _zone_name(raw))


def _next_daily_run(spec: dict, now_ts: float) -> float:
    _, hour, minute = _parse_hhmm(spec['time'])
    zone = _zone_of(spec)
    day = datetime.fromtimestamp(now_ts, tz=zone).date()
    while True:
        candidate = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone).timestamp()
        if candidate > now_ts:
            return candidate
        day += timedelta(days=1)


def _cron_day_matches(parsed: dict, dt: datetime) -> bool:
    cron_dow = (dt.weekday() + 1) % 7
    dom_match = dt.day in parsed['days']
    dow_match = cron_dow in parsed['weekdays']
    if parsed['dom_wild'] and parsed['dow_wild']:
        return True
    if parsed['dom_wild']:
        return dow_match
    if parsed['dow_wild']:
        return dom_match
    return dom_match or dow_match


def _advance_cron_candidate(parsed: dict, dt: datetime) -> datetime | None:
    if dt.month not in parsed['months']:
        if dt.month == DECEMBER:
            return dt.replace(year=dt.year + 1, month=1, day=1, hour=0, minute=0)
        return dt.replace(month=dt.month + 1, day=1, hour=0, minute=0)
    if not _cron_day_matches(parsed, dt):
        return (dt + timedelta(days=1)).replace(hour=0, minute=0)
    if dt.hour not in parsed['hours']:
        return (dt + timedelta(hours=1)).replace(minute=0)
    if dt.minute not in parsed['minutes']:
        return dt + timedelta(minutes=1)
    return None


def _next_cron_run(spec: dict, now_ts: float) -> float:
    parsed = parse_cron(spec['cron'])
    zone = _zone_of(spec)
    local = datetime.fromtimestamp(now_ts, tz=zone).replace(second=0, microsecond=0, tzinfo=None)
    dt = local + timedelta(minutes=1)
    max_year = dt.year + 5
    while dt.year <= max_year:
        advanced = _advance_cron_candidate(parsed, dt)
        if advanced is None:
            run_at = dt.replace(tzinfo=zone).timestamp()
            if run_at > now_ts:
                return run_at
            advanced = dt + timedelta(minutes=1)
        dt = advanced
    raise Problem(400, 'Cron expression does not match any date within the next 5 years')


def clock_seconds(value: object, field: str) -> float:
    valid = isinstance(value, (int, float)) and not isinstance(value, bool)
    require(valid and MIN_CLOCK_SECONDS <= value <= MAX_CLOCK_SECONDS,
            f'{field} must be a Unix timestamp in seconds')
    return float(value)


def compute_next_run(recurrence: str | dict, now: float | None = None) -> float:
    now_ts = time.time() if now is None else now
    spec = normalize_recurrence(recurrence)
    if spec['kind'] == 'interval':
        return now_ts + float(spec['seconds'])
    if spec['kind'] == 'daily':
        return _next_daily_run(spec, now_ts)
    return _next_cron_run(spec, now_ts)


class _ScheduleEvent(NamedTuple):
    project: str
    kind: str
    key: str
    validated: dict
    status: str
    next_run_at: float | None


class _ScheduleRun(NamedTuple):
    trigger: str
    scheduled_for: float | None
    next_run: float | None
    now: float


class _Spawn(NamedTuple):
    trigger_kind: str = 'scheduled'
    due_at: float | None = None
    idempotency_key: str | None = None


LEGACY_RECURRENCE_FIELDS = {
    'interval_hours': lambda value: {'kind': 'interval', 'hours': value},
    'interval_minutes': lambda value: {'kind': 'interval', 'minutes': value},
    'cron': lambda value: {'kind': 'cron', 'cron': value},
    'daily_time': lambda value: {'kind': 'daily', 'time': value},
}


def _legacy_recurrence(values: dict) -> dict | None:
    for key, build in LEGACY_RECURRENCE_FIELDS.items():
        if values.get(key) is not None:
            return build(values[key])
    return None


def _sent_recurrence(values: dict) -> object:
    raw = values.get('recurrence')
    if raw is None:
        return _legacy_recurrence(values)
    return _recurrence_from_string(raw) if isinstance(raw, str) else raw


class Schedules:
    def schedule(self, db: sqlite3.Connection, key: str, include_history: bool = False) -> dict:
        found = self.schedules_by_id(db, [str(key).strip().upper()])
        require(bool(found), f'Schedule not found: {key}', 404)
        item = found[0]
        if include_history:
            history_rows = db.execute(
                '''SELECT id, title, status, priority, created_at, updated_at, completed_at, source
                FROM tasks WHERE project_id=? AND json_valid(source) AND json_extract(source, '$.schedule_id')=?
                ORDER BY number DESC LIMIT 20''',
                (item['project_id'], item['id']),
            ).fetchall()
            history = []
            for hrow in history_rows:
                hitem = dict(hrow)
                src = json.loads(hitem.pop('source', '{}'))
                hitem['trigger'] = src.get('trigger', 'scheduled')
                hitem['scheduled_for'] = src.get('scheduled_for')
                history.append(hitem)
            item['history'] = history
        return item

    def schedules_by_id(self, db: sqlite3.Connection, ids: list[str]) -> list[dict]:
        rows = {r['id']: dict(r) for r in db.execute(
            'SELECT * FROM schedules WHERE id IN (SELECT value FROM json_each(?))', (json.dumps(ids),))}
        names = {r['id']: r['name'] for r in db.execute('SELECT id,name FROM projects')}
        last_ids = [row['last_task_id'] for row in rows.values() if row.get('last_task_id')]
        last_tasks = {r['id']: dict(r) for r in db.execute(
            'SELECT id, title, status, priority, updated_at, completed_at FROM tasks '
            'WHERE id IN (SELECT value FROM json_each(?))', (json.dumps(last_ids),))}
        items = [rows[key] for key in ids if key in rows]
        for item in items:
            item.pop('idempotency_key', None)
            item['labels'] = json.loads(item['labels'])
            item['recurrence'] = json.loads(item['recurrence'])
            item['recurrence_label'] = item['recurrence'].get('label', '')
            item['enabled'] = bool(item['enabled']) and item['status'] == 'enabled'
            item['status'] = 'enabled' if item['enabled'] else 'paused'
            item['project_name'] = names.get(item['project_id'], item['project_id'])
            item['last_task'] = last_tasks.get(item.get('last_task_id'))
        return items

    def every_schedule(self, db: sqlite3.Connection) -> list[dict]:
        return self.schedules_by_id(db, [r[0] for r in db.execute('SELECT id FROM schedules ORDER BY id')])

    def get_schedule(self, key: str) -> dict:
        with self.connect() as db:
            return self.schedule(db, key, include_history=True)

    def list_schedules(self, filters: dict | None = None) -> list[dict]:
        filters = filters or {}
        sql = 'SELECT id FROM schedules WHERE 1=1'
        args = []
        if filters.get('project_id'):
            sql += ' AND project_id=?'
            args.append(str(filters['project_id']).strip())
        if filters.get('status') and filters['status'] != 'all':
            status = str(filters['status']).strip().lower()
            require_choice(status, (*SCHEDULE_STATES, 'all'), 'schedule status')
            sql += ' AND status=?'
            args.append(status)
        if filters.get('enabled') is not None and filters.get('enabled') != '':
            raw_enabled = filters['enabled']
            if isinstance(raw_enabled, bool):
                enabled_val = 1 if raw_enabled else 0
            elif str(raw_enabled).strip().lower() in ('1', 'true', 'yes', 'enabled'):
                enabled_val = 1
            elif str(raw_enabled).strip().lower() in ('0', 'false', 'no', 'paused'):
                enabled_val = 0
            else:
                raise Problem(400, 'enabled filter must be boolean')
            sql += ' AND enabled=?'
            args.append(enabled_val)
        if filters.get('q'):
            sql += ' AND (title LIKE ? OR description LIKE ? OR id LIKE ?)'
            args.extend(['%' + str(filters['q']) + '%'] * 3)
        limit, offset = page_numbers(filters, 100, 500)
        with self.connect() as db:
            self.require_project(db, str(filters.get('project_id') or '').strip())
            rows = db.execute(
                sql
                + (
                    ' ORDER BY enabled DESC, next_run_at IS NULL, next_run_at ASC, created_at ASC, id ASC LIMIT ? '
                    'OFFSET ?'
                ),
                [*args, limit, offset],
            ).fetchall()
            return self.schedules_by_id(db, [r[0] for r in rows])

    def _resolve_schedule_status(self, data: dict, default_status: str = 'enabled') -> tuple[str, int]:
        has_status = 'status' in data and data['status'] is not None
        has_enabled = 'enabled' in data and data['enabled'] is not None
        if has_status and has_enabled:
            status = str(data['status']).strip().lower()
            require_choice(status, SCHEDULE_STATES, 'schedule status')
            require(isinstance(data['enabled'], bool), 'enabled must be a boolean')
            expected = 'enabled' if data['enabled'] else 'paused'
            require(status == expected, 'status and enabled must match')
            return status, (1 if data['enabled'] else 0)
        if has_enabled:
            require(isinstance(data['enabled'], bool), 'enabled must be a boolean')
            return ('enabled' if data['enabled'] else 'paused'), (1 if data['enabled'] else 0)
        if has_status:
            status = str(data['status']).strip().lower()
            require_choice(status, SCHEDULE_STATES, 'schedule status')
            return status, (1 if status == 'enabled' else 0)
        return default_status, (1 if default_status == 'enabled' else 0)

    def _validate_schedule_values(self, values: dict) -> dict:
        title = string(values, 'title', required=True, limit=300)
        description = string(values, 'description', default='', limit=50000)
        acceptance = string(values, 'acceptance', default='', limit=50000)
        priority = values.get('priority', 2)
        require(type(priority) is int and priority in SCHEDULE_PRIORITIES,
                'Schedule priority must be 1 (P1) or 2 (P2)')
        labels = values.get('labels', [])
        require(
            isinstance(labels, list)
            and len(labels) <= MAX_LABELS
            and all(isinstance(v, str) and 0 < len(v) <= MAX_LABEL_LENGTH for v in labels),
            'labels must be a list of up to 30 short strings',
        )
        work_type = values.get('work_type', 'planned')
        require_choice(work_type, WORK_TYPES, 'work_type')
        complexity = values.get('complexity')
        require(
            complexity is None
            or (type(complexity) is int and not isinstance(complexity, bool) and 1 <= complexity <= MAX_COMPLEXITY),
            'complexity must be an integer from 1 to 10 or null',
        )
        raw_recurrence = _sent_recurrence(values)
        require(raw_recurrence is not None, 'recurrence is required')
        recurrence = normalize_recurrence(raw_recurrence)
        return {
            'title': title,
            'description': description,
            'acceptance': acceptance,
            'priority': priority,
            'labels': labels,
            'work_type': work_type,
            'complexity': complexity,
            'recurrence': recurrence,
        }

    def create_schedule(self, data: dict, actor: str = 'human') -> dict:
        require(isinstance(data, dict), 'Schedule payload must be a JSON object')
        project = string(data, 'project_id', required=True)
        idem = string(data, 'idempotency_key', limit=200) or None
        now = time.time() if data.get('now') is None else clock_seconds(data['now'], 'now')

        with self.transaction() as db:
            if idem:
                old = db.execute('SELECT id, project_id FROM schedules WHERE idempotency_key=?', (idem,)).fetchone()
                if old:
                    require(
                        old['project_id'] == project,
                        'Schedule idempotency key already used in a different project',
                        409,
                    )
                    return self.schedule(db, old['id'])
            self.project(db, project)
            defaults = {
                'title': '',
                'description': '',
                'acceptance': '',
                'priority': 2,
                'labels': [],
                'work_type': 'planned',
                'complexity': None,
            }
            validated = self._validate_schedule_values({**defaults, **data})
            compute_next_run(validated['recurrence'], now)
            status, enabled_int = self._resolve_schedule_status(data, default_status='enabled')
            if 'next_run_at' in data and data['next_run_at'] is not None:
                next_run_at = clock_seconds(data['next_run_at'], 'next_run_at')
            else:
                next_run_at = compute_next_run(validated['recurrence'], now) if enabled_int else None

            number = db.execute(
                'SELECT coalesce(max(number),0)+1 FROM schedules WHERE project_id=?', (project,)
            ).fetchone()[0]
            key = f'{project.upper()}-S{number}'
            db.execute('''INSERT INTO schedules(
                id, project_id, number, title, description, acceptance, priority, labels,
                work_type, complexity, recurrence, status, enabled, next_run_at, last_run_at,
                last_task_id, version, created_by, created_at, updated_at, idempotency_key
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''', (
                key, project, number, validated['title'], validated['description'], validated['acceptance'],
                validated['priority'], json.dumps(validated['labels']), validated['work_type'],
                validated['complexity'], json.dumps(validated['recurrence']), status, enabled_int,
                next_run_at, None, None, 1, actor, now, now, idem
            ))
            self._schedule_event(
                db, _ScheduleEvent(project, 'schedule_created', key, validated, status, next_run_at), actor
            )
            return self.schedule(db, key)

    def update_schedule(self, key: str, data: dict, actor: str = 'human') -> dict:
        require(isinstance(data, dict), 'Schedule update payload must be a JSON object')
        with self.transaction() as db:
            return self._apply_schedule_update(db, key, data, actor)

    def _apply_schedule_update(self, db: sqlite3.Connection, key: str, data: dict, actor: str) -> dict:
        now = time.time() if data.get('now') is None else clock_seconds(data['now'], 'now')
        old = self.schedule(db, key)
        key = old['id']
        if 'version' in data and data['version'] is not None:
            require_current_version(data['version'], old['version'], 'schedule')
        require('project_id' not in data or data['project_id'] == old['project_id'],
                'Schedule project_id cannot be changed')

        merged = {**old, **data}
        if any(field in data for field in ('recurrence', *LEGACY_RECURRENCE_FIELDS)):
            merged['recurrence'] = _keeping_zone(_sent_recurrence(data), old['recurrence'])
        validated = self._validate_schedule_values(merged)
        self.require_held_labels_kept(old, validated['labels'], actor)
        compute_next_run(validated['recurrence'], now)
        status, enabled_int = self._resolve_schedule_status(data, default_status=old['status'])

        recurrence_changed = validated['recurrence'] != old['recurrence']
        re_enabled = enabled_int == 1 and not old['enabled']
        if 'next_run_at' in data:
            next_run_at = None if data['next_run_at'] is None else clock_seconds(data['next_run_at'], 'next_run_at')
        elif not enabled_int:
            next_run_at = old['next_run_at']
        elif recurrence_changed or re_enabled or old['next_run_at'] is None:
            next_run_at = compute_next_run(validated['recurrence'], now)
        else:
            next_run_at = old['next_run_at']

        db.execute('''UPDATE schedules SET
            title=?, description=?, acceptance=?, priority=?, labels=?, work_type=?,
            complexity=?, recurrence=?, status=?, enabled=?, next_run_at=?,
            version=version+1, updated_at=?
            WHERE id=?''', (
            validated['title'], validated['description'], validated['acceptance'],
            validated['priority'], json.dumps(validated['labels']), validated['work_type'],
            validated['complexity'], json.dumps(validated['recurrence']),
            status, enabled_int, next_run_at, now, key
        ))
        self._schedule_event(
            db, _ScheduleEvent(old['project_id'], 'schedule_updated', key, validated, status, next_run_at), actor
        )
        return self.schedule(db, key)

    def _schedule_event(self, db: sqlite3.Connection, change: _ScheduleEvent, actor: str) -> None:
        self.event(db, None, change.project, change.kind, actor, json.dumps({
            'schedule_id': change.key,
            'title': change.validated['title'],
            'priority': change.validated['priority'],
            'recurrence': change.validated['recurrence'],
            'status': change.status,
            'next_run_at': change.next_run_at,
        }))

    def _record_schedule_run(
        self, db: sqlite3.Connection, sched: dict, task: dict, run: _ScheduleRun, actor: str
    ) -> None:
        db.execute('''UPDATE schedules SET
            last_run_at=?, last_task_id=?, next_run_at=?, version=version+1, updated_at=?
            WHERE id=?''', (run.now, task['id'], run.next_run, run.now, sched['id']))
        self.event(db, task['id'], sched['project_id'], 'schedule_triggered', actor, json.dumps({
            'schedule_id': sched['id'],
            'task_id': task['id'],
            'trigger': run.trigger,
            'scheduled_for': run.scheduled_for,
            'next_run_at': run.next_run,
        }))
        write_heartbeat(db, {'name': SCHEDULE_PREFIX + sched['id'], 'next_due_at': run.next_run,
                             'detail': f"{run.trigger} run created {task['id']}"}, actor, run.now)

    def record_heartbeat(self, data: dict, actor: str, now: float | None = None) -> dict:
        now_ts = time.time() if now is None else float(now)
        beat = validate_heartbeat(data, now_ts)
        with self.transaction() as db:
            write_heartbeat(db, beat, actor, now_ts)
            return heartbeat_report(db, now_ts, 0.0)

    def heartbeats(self, grace: float, now: float | None = None) -> dict:
        with self.connect() as db:
            return heartbeat_report(db, time.time() if now is None else float(now), grace)

    def _spawn_scheduled_task(
        self, db: sqlite3.Connection, sched: dict, now: float, actor: str, spawn: _Spawn | None = None
    ) -> tuple[dict, bool]:
        trigger_kind, due_at, idempotency_key = spawn or _Spawn()
        project = sched['project_id']
        if idempotency_key:
            existing = db.execute('SELECT id FROM tasks WHERE idempotency_key=?', (idempotency_key,)).fetchone()
            if existing:
                return self.task(db, existing['id']), False

        number = db.execute('SELECT coalesce(max(number),0)+1 FROM tasks WHERE project_id=?', (project,)).fetchone()[0]
        task_id = f'{project.upper()}-{number}'
        source = {
            'schedule_id': sched['id'],
            'trigger': trigger_kind,
            'scheduled_for': due_at if due_at is not None else now,
        }
        db.execute('''INSERT INTO tasks(
            id, project_id, number, title, description, acceptance, status, priority,
            labels, result, created_by, created_at, updated_at, updated_by, idempotency_key,
            work_type, source, parent_id, milestone_id, complexity
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''', (
            task_id, project, number, sched['title'], sched['description'], sched['acceptance'],
            'ready', sched['priority'], json.dumps(sched['labels']), '',
            actor, now, now, actor, idempotency_key, sched['work_type'], json.dumps(source),
            None, None, sched['complexity']
        ))
        body_text = '\n'.join(part for part in (sched['description'], sched['acceptance']) if part and part.strip())
        index_search_item(db, 'tasks', task_id, project, task_id, '', '', actor, now, sched['title'], body_text)
        self.event(db, task_id, project, 'created', actor, json.dumps({
            'title': sched['title'],
            'description': sched['description'],
            'acceptance': sched['acceptance'],
            'status': 'ready',
            'priority': sched['priority'],
            'labels': sched['labels'],
            'result': '',
            'work_type': sched['work_type'],
            'complexity': sched['complexity'],
            'schedule_id': sched['id'],
            'depends_on': [],
            'blocker': None,
            'model_selection': None,
            'cancellation': None,
            'parent_id': None,
            'milestone_id': None,
        }))
        return self.task(db, task_id), True

    def tick_schedules(self, now: float | None = None, actor: str = 'scheduler') -> list[dict]:
        now_ts = time.time() if now is None else clock_seconds(now, 'now')
        spawned = []
        with self.transaction() as db:
            self._repair_out_of_range_runs(db, now_ts)
            due_rows = db.execute('''SELECT id FROM schedules
                WHERE status='enabled' AND enabled=1 AND next_run_at IS NOT NULL AND next_run_at<=?
                ORDER BY next_run_at ASC, id ASC''', (now_ts,)).fetchall()
            for row in due_rows:
                sched = self.schedule(db, row['id'])
                due_at = sched['next_run_at']
                try:
                    next_run = compute_next_run(sched['recurrence'], max(now_ts, due_at))
                except Problem as problem:
                    self._pause_broken_schedule(db, sched['id'], now_ts, problem)
                    continue
                if not project_is_active(db, sched['project_id']):
                    self._skip_held_run(db, sched, next_run, now_ts)
                    continue
                idem = f"schedule:{sched['id']}:{round(due_at * 1000)}"
                task, _ = self._spawn_scheduled_task(db, sched, now_ts, actor, _Spawn('scheduled', due_at, idem))
                self._record_schedule_run(db, sched, task, _ScheduleRun('scheduled', due_at, next_run, now_ts), actor)
                spawned.append(task)
        return spawned

    def _skip_held_run(self, db: sqlite3.Connection, sched: dict, next_run: float, now_ts: float) -> None:
        status = self.project(db, sched['project_id'])['status']
        detail = f"{SKIPPED_DETAIL}project {sched['project_id']} is {status}"
        LOG.info('Schedule %s: %s', sched['id'], detail)
        db.execute('UPDATE schedules SET next_run_at=?, updated_at=? WHERE id=?', (next_run, now_ts, sched['id']))
        write_heartbeat(db, {'name': SCHEDULE_PREFIX + sched['id'], 'next_due_at': next_run, 'detail': detail,
                             'skipped': True}, 'scheduler', now_ts)

    def _pause_broken_schedule(self, db: sqlite3.Connection, key: str, now_ts: float, problem: Problem) -> None:
        LOG.warning('Pausing schedule %s: its recurrence has no next run (%s)', key, problem)
        db.execute('''UPDATE schedules SET status='paused', enabled=0, next_run_at=NULL,
            version=version+1, updated_at=? WHERE id=?''', (now_ts, key))

    def _repair_out_of_range_runs(self, db: sqlite3.Connection, now_ts: float) -> None:
        bad_rows = db.execute('''SELECT id FROM schedules
            WHERE enabled=1 AND (next_run_at IS NULL OR next_run_at<0 OR next_run_at>?)''',
            (MAX_CLOCK_SECONDS,)).fetchall()
        for row in bad_rows:
            sched = self.schedule(db, row['id'])
            try:
                next_run = compute_next_run(sched['recurrence'], now_ts)
            except Problem as problem:
                self._pause_broken_schedule(db, sched['id'], now_ts, problem)
                continue
            db.execute('UPDATE schedules SET next_run_at=?, version=version+1, updated_at=? WHERE id=?',
                       (next_run, now_ts, sched['id']))

    def trigger_schedule(self, key: str, actor: str = 'human', now: float | None = None,
                         changes: dict | None = None) -> dict:
        now_ts = time.time() if now is None else clock_seconds(now, 'now')
        with self.transaction() as db:
            if changes:
                self._apply_schedule_update(db, key, {**changes, 'now': now_ts}, actor)
            sched = self.schedule(db, key)
            self.require_project_open(db, sched['project_id'])
            task, _ = self._spawn_scheduled_task(db, sched, now_ts, actor, _Spawn('manual', now_ts, None))
            next_run = sched['next_run_at']
            if sched['enabled'] and (next_run is None or next_run <= now_ts):
                next_run = compute_next_run(sched['recurrence'], now_ts)
            self._record_schedule_run(db, sched, task, _ScheduleRun('manual', now_ts, next_run, now_ts), actor)
            return {
                'schedule': self.schedule(db, sched['id']),
                'task': task,
            }
