import json
import re
import sqlite3
from dataclasses import dataclass, field

from workbench.errors import require
from workbench.heartbeats import ensure_heartbeat_table, write_heartbeat

OUTCOMES = ('executable', 'refused', 'unsupported')
VERDICT_STATE = {'executable': 'executable', 'stale': 'stale_evidence', 'omitted': 'omitted',
                 'unsupported': 'unsupported', 'refused': 'blocked'}
COUNT_ORDER = ('executable', 'stale', 'omitted', 'unsupported', 'refused')
REASON_CODES = ('permission', 'infrastructure', 'scope', 'dependency', 'held', 'missing_project', 'unsupported',
                'other')
INVALIDATION_CAUSES = ('permission', 'infrastructure', 'scope', 'dependency')
DEFAULT_OWNER = {'permission': 'kevin', 'infrastructure': 'keg', 'scope': 'agent', 'dependency': 'agent',
                 'held': 'kevin', 'missing_project': 'kevin', 'unsupported': 'kevin', 'other': 'kevin'}
RUNNER_PATTERN = re.compile(r'[a-z0-9][a-z0-9-]{0,39}')
OWNER_PATTERN = re.compile(r'[a-z0-9][a-z0-9_-]{0,39}')
TASK_PATTERN = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,79}')
SENSITIVE = re.compile(
    r'(token|secret|passw(or)?d|api[_-]?key|authori[sz]ation|bearer|private[_ -]?key|credential|cookie)\s*[:=]'
    r'|://[^/\s:@]+:[^/\s@]+@|-----BEGIN|[A-Za-z0-9+/_=-]{32,}|(^|\s)(/|~/)\S*\.(env|pem|key|json|ya?ml|toml)\b',
    re.IGNORECASE,
)
HIDDEN_MESSAGE = 'Details hidden because they looked like configuration'
RUNNER_PREFIX = 'preflight:'
ALL_SCOPE = 'all'
PROJECT_SCOPE = 'project:'
TASK_SCOPE = 'task:'
MAX_RESULTS = 500
MAX_REASONS = 5
MAX_MESSAGE = 200
DEFAULT_TTL_SECONDS = 6 * 3600.0
MAX_TTL_SECONDS = 7 * 86400.0
DEFAULT_NEXT_CHECK_SECONDS = 3600.0
OFFLINE_GRACE_SECONDS = 300.0
MAX_ITEMS = 20
NEVER_CHECKED = {'status': 'never', 'last_check_at': None, 'next_check_due': None}


def ensure_preflight_table(db: sqlite3.Connection) -> None:
    db.execute('''CREATE TABLE IF NOT EXISTS preflight_results (
        task_id TEXT PRIMARY KEY,
        task_version INTEGER NOT NULL,
        outcome TEXT NOT NULL,
        reasons TEXT NOT NULL DEFAULT '[]',
        dependencies TEXT NOT NULL DEFAULT '',
        runner TEXT NOT NULL,
        checked_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        invalidated_at REAL,
        invalidated_cause TEXT,
        recorded_by TEXT NOT NULL,
        updated_at REAL NOT NULL)''')
    db.execute('''CREATE TABLE IF NOT EXISTS preflight_invalidations (
        scope TEXT PRIMARY KEY,
        cause TEXT NOT NULL,
        invalidated_at REAL NOT NULL)''')


def ensure_runner_tables(db: sqlite3.Connection) -> None:
    ensure_heartbeat_table(db)
    ensure_preflight_table(db)


def safe_text(value: object, name: str) -> str:
    if value is None:
        return ''
    require(isinstance(value, str), f'{name} must be a string')
    text = ' '.join(value.split())[:MAX_MESSAGE]
    return HIDDEN_MESSAGE if SENSITIVE.search(text) else text


def clean_reason(raw: object) -> dict:
    require(isinstance(raw, dict), 'Each reason must be an object with a code')
    code = raw.get('code')
    require(code in REASON_CODES, f"reason code must be one of: {', '.join(REASON_CODES)}")
    owner = raw.get('owner') or DEFAULT_OWNER[code]
    require(isinstance(owner, str) and OWNER_PATTERN.fullmatch(owner) is not None,
            'reason owner must be a short lowercase name')
    return {'code': code, 'owner': owner, 'message': safe_text(raw.get('message'), 'reason message')}


def clean_result(raw: object) -> dict:
    require(isinstance(raw, dict), 'Each result must be an object')
    task_id = raw.get('task_id')
    require(isinstance(task_id, str) and TASK_PATTERN.fullmatch(task_id) is not None, 'task_id must be a ticket id')
    version = raw.get('task_version')
    require(isinstance(version, int) and not isinstance(version, bool) and version > 0,
            'task_version must be the ticket version that was checked')
    outcome = raw.get('outcome')
    require(outcome in OUTCOMES, f"outcome must be one of: {', '.join(OUTCOMES)}")
    reasons = raw.get('reasons') or []
    require(isinstance(reasons, list) and len(reasons) <= MAX_REASONS,
            f'reasons must be a list of at most {MAX_REASONS}')
    cleaned = [clean_reason(reason) for reason in reasons]
    require(outcome != 'refused' or cleaned, 'A refused result needs at least one reason')
    return {'task_id': task_id.upper(), 'task_version': version, 'outcome': outcome, 'reasons': cleaned}


def positive_number(value: object, name: str) -> float:
    require(isinstance(value, int | float) and not isinstance(value, bool) and value > 0, f'{name} must be positive')
    return float(value)


@dataclass
class Batch:
    runner: str
    checked_at: float
    expires_at: float
    next_check_at: float
    results: list[dict] = field(default_factory=list)


def validate_batch(data: object, now: float) -> Batch:
    require(isinstance(data, dict), 'Preflight payload must be a JSON object')
    runner = data.get('runner', 'bullpen')
    require(isinstance(runner, str) and RUNNER_PATTERN.fullmatch(runner) is not None,
            'runner must be a short lowercase name')
    checked_at = positive_number(data.get('checked_at', now), 'checked_at')
    require(checked_at <= now + OFFLINE_GRACE_SECONDS, 'checked_at cannot be in the future')
    checked_at = min(checked_at, now)
    ttl = positive_number(data.get('ttl_seconds', DEFAULT_TTL_SECONDS), 'ttl_seconds')
    require(ttl <= MAX_TTL_SECONDS, 'ttl_seconds must be at most 604800')
    every = positive_number(data.get('next_check_seconds', DEFAULT_NEXT_CHECK_SECONDS), 'next_check_seconds')
    require(every <= MAX_TTL_SECONDS, 'next_check_seconds must be at most 604800')
    results = data.get('results', [])
    require(isinstance(results, list) and len(results) <= MAX_RESULTS,
            f'results must be a list of at most {MAX_RESULTS}')
    return Batch(runner, checked_at, checked_at + ttl, now + every, [clean_result(r) for r in results])


def dependency_key(db: sqlite3.Connection, task_id: str) -> str:
    return ','.join(sorted(r[0] for r in db.execute('SELECT depends_on FROM dependencies WHERE task_id=?', (task_id,))))


def later_invalidation(db: sqlite3.Connection, task_id: str, project_id: str, checked_at: float) -> tuple:
    row = db.execute('''SELECT invalidated_at, cause FROM preflight_invalidations
        WHERE scope IN (?,?,?) AND invalidated_at>=? ORDER BY invalidated_at DESC LIMIT 1''',
                     (ALL_SCOPE, PROJECT_SCOPE + project_id, TASK_SCOPE + task_id, checked_at)).fetchone()
    return (None, None) if row is None else tuple(row)


def record(db: sqlite3.Connection, batch: Batch, actor: str, now: float) -> dict:
    items = []
    for result in batch.results:
        task = db.execute('SELECT version,project_id FROM tasks WHERE id=?', (result['task_id'],)).fetchone()
        if task is None:
            items.append({'task_id': result['task_id'], 'recorded': False, 'reason': 'unknown_ticket'})
            continue
        stored = db.execute('SELECT checked_at FROM preflight_results WHERE task_id=?', (result['task_id'],)).fetchone()
        if stored is not None and stored['checked_at'] > batch.checked_at:
            items.append({'task_id': result['task_id'], 'recorded': False, 'reason': 'newer_result_stored'})
            continue
        invalidated_at, cause = later_invalidation(db, result['task_id'], task['project_id'], batch.checked_at)
        db.execute('''INSERT OR REPLACE INTO preflight_results(task_id, task_version, outcome, reasons, dependencies,
            runner, checked_at, expires_at, invalidated_at, invalidated_cause, recorded_by, updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',
                   (result['task_id'], result['task_version'], result['outcome'],
                    json.dumps(result['reasons'], sort_keys=True), dependency_key(db, result['task_id']),
                    batch.runner, batch.checked_at, batch.expires_at, invalidated_at, cause, actor, now))
        items.append({'task_id': result['task_id'], 'recorded': True,
                      'current': cause is None and result['task_version'] == task['version']})
    write_heartbeat(db, {'name': RUNNER_PREFIX + batch.runner, 'next_due_at': batch.next_check_at,
                         'detail': f'{sum(i["recorded"] for i in items)} preflight results'}, actor, now)
    return {'runner': batch.runner, 'checked_at': batch.checked_at, 'results': items}


def invalidate(db: sqlite3.Connection, data: object, now: float) -> dict:
    require(isinstance(data, dict), 'Invalidation payload must be a JSON object')
    cause = data.get('cause')
    require(cause in INVALIDATION_CAUSES, f"cause must be one of: {', '.join(INVALIDATION_CAUSES)}")
    project, tasks, everything = data.get('project_id'), data.get('task_ids'), data.get('all') is True
    require(sum((project is not None, tasks is not None, everything)) == 1,
            'Send exactly one of project_id, task_ids or all: true')
    sql = 'UPDATE preflight_results SET invalidated_at=?, invalidated_cause=?, updated_at=? WHERE checked_at<=?'
    args: list = [now, cause, now, now]
    scopes = [ALL_SCOPE]
    if project is not None:
        require(isinstance(project, str) and project.strip(), 'project_id must be a project id')
        sql += ' AND task_id IN (SELECT id FROM tasks WHERE project_id=?)'
        args.append(project)
        scopes = [PROJECT_SCOPE + r[0] for r in db.execute('SELECT id FROM projects WHERE id=?', (project,))]
    elif tasks is not None:
        require(isinstance(tasks, list) and 0 < len(tasks) <= MAX_RESULTS and all(isinstance(t, str) for t in tasks),
                'task_ids must be a list of ticket ids')
        marks, ids = ','.join('?' * len(tasks)), [t.upper() for t in tasks]
        sql += f' AND task_id IN ({marks})'
        args.extend(ids)
        scopes = [TASK_SCOPE + r[0] for r in db.execute(f'SELECT id FROM tasks WHERE id IN ({marks})', ids)]
    db.executemany('INSERT OR REPLACE INTO preflight_invalidations(scope, cause, invalidated_at) VALUES(?,?,?)',
                   [(scope, cause, now) for scope in scopes])
    return {'cause': cause, 'invalidated': db.execute(sql, args).rowcount}


def table_exists(db: sqlite3.Connection, name: str) -> bool:
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def runner_state(db: sqlite3.Connection, now: float) -> dict:
    beat = db.execute('SELECT beat_at,next_due_at FROM heartbeats WHERE name LIKE ? ORDER BY beat_at DESC LIMIT 1',
                      (RUNNER_PREFIX + '%',)).fetchone() if table_exists(db, 'heartbeats') else None
    if beat is None:
        return dict(NEVER_CHECKED)
    late = beat['next_due_at'] is not None and now > beat['next_due_at'] + OFFLINE_GRACE_SECONDS
    return {'status': 'offline' if late else 'online', 'last_check_at': beat['beat_at'],
            'next_check_due': beat['next_due_at']}


@dataclass
class Evidence:
    rows: dict[str, dict] = field(default_factory=dict)
    versions: dict[str, int] = field(default_factory=dict)
    runner: dict = field(default_factory=lambda: dict(NEVER_CHECKED))


def load_evidence(db: sqlite3.Connection, now: float) -> Evidence:
    evidence = Evidence()
    if not table_exists(db, 'preflight_results'):
        return evidence
    evidence.rows = {r['task_id']: dict(r) for r in db.execute('SELECT * FROM preflight_results')}
    if evidence.rows:
        marks = ','.join('?' * len(evidence.rows))
        found = db.execute(f'SELECT id,version FROM tasks WHERE id IN ({marks})', list(evidence.rows))
        evidence.versions = dict(found)
    evidence.runner = runner_state(db, now)
    return evidence


def clock_marker(db: sqlite3.Connection, now: float) -> str:
    if not table_exists(db, 'preflight_results'):
        return ''
    expired = db.execute('SELECT count(*) FROM preflight_results WHERE expires_at<=?', (now,)).fetchone()[0]
    return f"{expired}-{runner_state(db, now)['status']}"


def stale_cause(row: dict, version: int | None, depends: set[str], now: float) -> str | None:
    if row['invalidated_cause']:
        return row['invalidated_cause']
    if version != row['task_version']:
        return 'scope'
    if ','.join(sorted(depends)) != row['dependencies']:
        return 'dependency'
    return 'expired' if row['expires_at'] <= now else None


def verdict(evidence: Evidence, task_id: str, depends: set[str], now: float) -> dict:
    row = evidence.rows.get(task_id)
    if row is None:
        cause = 'runner_offline' if evidence.runner['status'] == 'offline' else 'not_checked'
        return {'verdict': 'omitted', 'cause': cause, 'owner': 'bullpen', 'reasons': [], 'checked_at': None}
    reasons = json.loads(row['reasons'])
    found = {'reasons': reasons, 'checked_at': row['checked_at'], 'task_version': row['task_version']}
    cause = stale_cause(row, evidence.versions.get(task_id), depends, now)
    if cause:
        return {**found, 'verdict': 'stale', 'cause': cause, 'owner': 'bullpen'}
    owner = reasons[0]['owner'] if reasons else 'kevin' if row['outcome'] == 'unsupported' else 'bullpen'
    return {**found, 'verdict': row['outcome'], 'cause': reasons[0]['code'] if reasons else None, 'owner': owner}


def report(evidence: Evidence, checks: dict[str, dict], titles: dict[str, str]) -> dict:
    counts = dict.fromkeys(COUNT_ORDER, 0)
    for check in checks.values():
        counts[check['verdict']] += 1
    items = [{'id': key, 'title': titles[key], **check} for key, check in sorted(checks.items())
             if check['verdict'] != 'executable']
    return {
        'runner': evidence.runner,
        'counts': counts,
        'last_check_at': max((c['checked_at'] for c in checks.values() if c['checked_at']), default=None),
        'items': items[:MAX_ITEMS],
        'more_items': max(0, len(items) - MAX_ITEMS),
    }
