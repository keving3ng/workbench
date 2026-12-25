import re
import sqlite3
import threading
import time
from pathlib import Path

from workbench.errors import Problem, require

SERVICE_PATTERN = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,63}')
EVENT_LIMIT = 200
DEFAULT_DAYS = 30
MAX_DAYS = 366
DAY_SECONDS = 86400.0
CLOCK_SKEW_SECONDS = 300.0
PROCESS_START = 'process start'
HOST_BOOT = 'host boot'
FIRST_HEALTH_CHECK = 'first health check 200'
PROC_STAT = Path('/proc/stat')


def ensure_restart_table(db: sqlite3.Connection) -> None:
    db.execute('''CREATE TABLE IF NOT EXISTS service_restarts (
        service TEXT NOT NULL, started_at REAL NOT NULL, start_event TEXT NOT NULL,
        ready_at REAL, end_event TEXT, recorded_by TEXT NOT NULL, PRIMARY KEY(service, started_at))''')


def _timestamp(value: object, name: str) -> float:
    require(isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0,
            f'{name} must be a Unix timestamp in seconds')
    require(value <= time.time() + CLOCK_SKEW_SECONDS, f'{name} is in the future; send seconds, not milliseconds')
    return float(value)


def _event(value: object, name: str) -> str:
    require(isinstance(value, str) and 0 < len(value.strip()) <= EVENT_LIMIT,
            f'{name} must name the event in 1 to {EVENT_LIMIT} characters')
    return value.strip()


def validate_restart(data: object) -> dict:
    require(isinstance(data, dict), 'Restart payload must be a JSON object')
    service = data.get('service')
    require(isinstance(service, str) and SERVICE_PATTERN.fullmatch(service) is not None,
            'service must be 1-64 letters, digits, ".", "_", ":" or "-"')
    restart = {
        'service': service,
        'started_at': _timestamp(data.get('started_at'), 'started_at'),
        'start_event': _event(data.get('start_event'), 'start_event'),
        'ready_at': None,
        'end_event': None,
    }
    if data.get('ready_at') is not None:
        restart['ready_at'] = _timestamp(data['ready_at'], 'ready_at')
        require(restart['ready_at'] >= restart['started_at'], 'ready_at must not be before started_at')
        restart['end_event'] = _event(data.get('end_event'), 'end_event')
    return restart


def restart_start(db: sqlite3.Connection, service: str, process_started_at: float, booted_at: float | None) -> dict:
    previous = db.execute('SELECT MAX(started_at) FROM service_restarts WHERE service=?', (service,)).fetchone()[0]
    after_reboot = booted_at is not None and previous is not None and previous < booted_at <= process_started_at
    if after_reboot:
        return {'service': service, 'started_at': booted_at, 'start_event': HOST_BOOT}
    return {'service': service, 'started_at': process_started_at, 'start_event': PROCESS_START}


def write_restart(db: sqlite3.Connection, restart: dict, actor: str) -> dict:
    db.execute('''INSERT INTO service_restarts(service, started_at, start_event, ready_at, end_event, recorded_by)
        VALUES(?,?,?,?,?,?) ON CONFLICT(service, started_at) DO UPDATE SET
        ready_at=COALESCE(service_restarts.ready_at, excluded.ready_at),
        end_event=COALESCE(service_restarts.end_event, excluded.end_event)''',
               (restart['service'], restart['started_at'], restart['start_event'], restart['ready_at'],
                restart['end_event'], actor))
    row = db.execute('SELECT * FROM service_restarts WHERE service=? AND started_at=?',
                     (restart['service'], restart['started_at'])).fetchone()
    return _item(row)


def days_of(query: dict) -> int:
    raw = query.get('days')
    if raw in (None, ''):
        return DEFAULT_DAYS
    try:
        days = int(raw)
    except (TypeError, ValueError) as error:
        raise Problem(400, 'days must be a whole number') from error
    require(0 < days <= MAX_DAYS, f'days must be between 1 and {MAX_DAYS}')
    return days


def _item(row: sqlite3.Row) -> dict:
    item = {key: row[key] for key in ('service', 'started_at', 'start_event', 'ready_at', 'end_event')}
    item['recovery_seconds'] = None if row['ready_at'] is None else round(row['ready_at'] - row['started_at'], 1)
    return item


def _mean(items: list) -> float | None:
    seconds = [item['recovery_seconds'] for item in items if item['recovery_seconds'] is not None]
    return round(sum(seconds) / len(seconds), 1) if seconds else None


def restart_report(db: sqlite3.Connection, now: float, days: int) -> dict:
    since = now - days * DAY_SECONDS
    items = [_item(row) for row in db.execute(
        'SELECT * FROM service_restarts WHERE started_at >= ? ORDER BY started_at DESC, service', (since,))]
    services = sorted({item['service'] for item in items})
    return {
        'days': days,
        'since': since,
        'mean_recovery_seconds': _mean(items),
        'recovered': sum(item['ready_at'] is not None for item in items),
        'not_recovered': sum(item['ready_at'] is None for item in items),
        'by_service': {
            name: {'mean_recovery_seconds': _mean([item for item in items if item['service'] == name]),
                   'restarts': sum(item['service'] == name for item in items)}
            for name in services
        },
        'restarts': items,
    }


def host_boot_time() -> float | None:
    try:
        lines = PROC_STAT.read_text().splitlines()
    except OSError:
        return None
    return next((float(line.split()[1]) for line in lines if line.startswith('btime ')), None)


class RestartWatch:
    service = 'workbench'

    def __init__(self, store: object, process_started_at: float, booted_at: float | None) -> None:
        self.store = store
        self.lock = threading.Lock()
        self.restart = store.begin_restart(self.service, process_started_at, booted_at)
        self.pending = True

    def healthy(self, now: float) -> None:
        with self.lock:
            if self.pending:
                self.store.record_restart({**self.restart, 'ready_at': now, 'end_event': FIRST_HEALTH_CHECK},
                                          self.service)
                self.pending = False
