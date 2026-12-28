import json
import sqlite3
import time

from workbench.errors import Problem, require

ACTIVE_LIMIT = 2
LIMIT_CODE = 'initiative_limit'
MAJOR_CATEGORY = 'factory'
ACTIVE = 'active'
PAUSED = 'planned'
ACTIVE_MAJOR_SQL = f"SELECT id,title FROM milestones WHERE major_initiative=1 AND status='{ACTIVE}' ORDER BY id"
TRIGGER_GUARD = (
    f"WHEN NEW.major_initiative=1 AND NEW.status='{ACTIVE}' AND "
    f"(SELECT count(*) FROM milestones WHERE major_initiative=1 AND status='{ACTIVE}')>{ACTIVE_LIMIT} "
    f"BEGIN SELECT RAISE(ABORT,'{LIMIT_CODE}'); END"
)
MIGRATION = 'BENCH-235-major-initiatives'
DECISION_DOCUMENTS = ('DOC-C512F0F6DDB7', 'DOC-97E90CDF5245')
DECISION_ACTIONS = ('approve', 'reject', 'request_changes', 'answer')
WIRED_ACTIVE = ('I-M2', 'I-M3')
WIRED_HELD = ('I-M1', 'I-M4')
DEFERRED_PRIORITIES = {'JEM-7': 1, 'JEM-11': 2, 'BULLPEN-271': 2}


def ensure_slot_schema(db: sqlite3.Connection) -> None:
    if 'major_initiative' not in {r[1] for r in db.execute('PRAGMA table_info(milestones)')}:
        db.execute('ALTER TABLE milestones ADD COLUMN major_initiative INTEGER NOT NULL DEFAULT 0')
    db.execute(f'CREATE TRIGGER IF NOT EXISTS major_initiative_limit_insert AFTER INSERT ON milestones {TRIGGER_GUARD}')
    db.execute(
        'CREATE TRIGGER IF NOT EXISTS major_initiative_limit_update AFTER UPDATE OF status,major_initiative '
        f'ON milestones {TRIGGER_GUARD}'
    )
    db.execute(
        'CREATE TABLE IF NOT EXISTS initiative_deferrals (task_id TEXT PRIMARY KEY, milestone_id TEXT NOT NULL, '
        'prior_priority INTEGER NOT NULL, deferred_priority INTEGER NOT NULL, deferred_at REAL NOT NULL, '
        'recorded_by TEXT NOT NULL, settled_at REAL, outcome TEXT)'
    )


def takes_slot(values: dict) -> bool:
    return bool(values.get('major_initiative')) and values.get('status') == ACTIVE


def active_majors(db: sqlite3.Connection, excluding: str | None = None) -> list[dict]:
    return [dict(r) for r in db.execute(ACTIVE_MAJOR_SQL) if r['id'] != excluding]


def slot_report(db: sqlite3.Connection) -> dict:
    active = [r['id'] for r in active_majors(db)]
    return {'limit': ACTIVE_LIMIT, 'active': active, 'free': ACTIVE_LIMIT - len(active)}


def check_designation(old: dict | None, values: dict, human: bool) -> None:
    require(type(values['major_initiative']) is bool, 'major_initiative must be true or false')
    was = bool((old or {}).get('major_initiative'))
    require(
        human or values['major_initiative'] == was,
        'Only Kevin designates or clears a major factory initiative; ask on a ticket',
        403,
    )
    require(
        not values['major_initiative'] or values.get('work_category') == MAJOR_CATEGORY,
        'A major factory initiative is sustained, coordinated multi-ticket factory work: set work_category '
        'to factory. Product milestones and small independent fixes stay ordinary milestones and take no slot',
    )
    require(
        human or not takes_slot(values) or takes_slot(old or {}),
        'Only Kevin activates a major factory initiative; ask on a ticket',
        403,
    )


def pause(db: sqlite3.Connection, key: str, swap: tuple[str, str], now: float) -> dict:
    incoming, actor = swap
    row = db.execute('SELECT * FROM milestones WHERE id=?', (key,)).fetchone()
    require(row is not None, f'swap_with names {key}, which is not a milestone', 404)
    require(key != incoming, 'swap_with must name a different initiative')
    require(
        takes_slot(dict(row)),
        f'swap_with must name an active major factory initiative; {key} is not one',
        409,
    )
    db.execute(
        f"UPDATE milestones SET status='{PAUSED}',dispatch_hold=1,version=version+1,updated_at=? WHERE id=?",
        (now, key),
    )
    return {'milestone_id': key, 'project_id': row['project_id'], 'by': actor, 'paused_for': incoming}


def claim_slot(db: sqlite3.Connection, key: str, swap_with: object, actor: str) -> dict | None:
    require(swap_with is None or isinstance(swap_with, str), 'swap_with must be a milestone ID or null')
    swapped = pause(db, swap_with.strip().upper(), (key, actor), time.time()) if swap_with else None
    others = active_majors(db, key)
    if len(others) >= ACTIVE_LIMIT:
        names = ' and '.join(r['id'] for r in others)
        raise Problem(
            409,
            f'{key} cannot become an active major factory initiative: {names} already hold all {ACTIVE_LIMIT} '
            f'slots. Pause one first (status planned with dispatch_hold true) or resend with swap_with naming '
            'the initiative to pause in the same change.',
            LIMIT_CODE,
            {'milestone_id': key, 'limit': ACTIVE_LIMIT, 'active': others,
             'remedy': 'send swap_with with one of the active IDs, or pause one first'},
        )
    return swapped


def priority_changed_since(db: sqlite3.Connection, task_id: str, since: float) -> bool:
    for row in db.execute(
        "SELECT body FROM events WHERE task_id=? AND kind='updated' AND created_at>?", (task_id, since)
    ):
        try:
            if 'priority' in json.loads(row['body']):
                return True
        except (ValueError, TypeError):
            continue
    return False


def effective_milestone(db: sqlite3.Connection, task_id: str) -> sqlite3.Row | None:
    return db.execute(
        'WITH RECURSIVE lineage(id,parent_id,milestone_id,depth) AS (SELECT id,parent_id,milestone_id,0 FROM tasks '
        'WHERE id=? UNION ALL SELECT t.id,t.parent_id,t.milestone_id,l.depth+1 FROM tasks t JOIN lineage l '
        'ON t.id=l.parent_id) SELECT m.id,m.major_initiative FROM lineage l JOIN milestones m ON m.id=l.milestone_id '
        'ORDER BY l.depth LIMIT 1',
        (task_id,),
    ).fetchone()


def still_under(db: sqlite3.Connection, task_id: str, key: str) -> bool:
    found = effective_milestone(db, task_id)
    return found is not None and found['id'] == key


def restore_deferrals(db: sqlite3.Connection, key: str, now: float) -> dict:
    outcome = {'restored': [], 'kept': []}
    for row in db.execute(
        'SELECT d.*,t.priority,t.project_id FROM initiative_deferrals d JOIN tasks t ON t.id=d.task_id '
        'WHERE d.milestone_id=? AND d.settled_at IS NULL ORDER BY d.task_id',
        (key,),
    ).fetchall():
        unchanged = (
            row['priority'] == row['deferred_priority']
            and still_under(db, row['task_id'], key)
            and not priority_changed_since(db, row['task_id'], row['deferred_at'])
        )
        entry = {'task_id': row['task_id'], 'project_id': row['project_id'], 'priority': row['priority']}
        if unchanged:
            db.execute(
                'UPDATE tasks SET priority=?,version=version+1,updated_at=? WHERE id=?',
                (row['prior_priority'], now, row['task_id']),
            )
            entry['priority'] = row['prior_priority']
            entry['from'] = row['deferred_priority']
        outcome['restored' if unchanged else 'kept'].append(entry)
        db.execute(
            'UPDATE initiative_deferrals SET settled_at=?,outcome=? WHERE task_id=?',
            (now, 'restored' if unchanged else 'kept_changed', row['task_id']),
        )
    return outcome


def decision_cutoff(db: sqlite3.Connection) -> float | None:
    marks = ','.join('?' * len(DECISION_ACTIONS))
    docs = ','.join('?' * len(DECISION_DOCUMENTS))
    reviewed = db.execute(
        f'SELECT max(created_at) FROM document_reviews WHERE document_id IN ({docs}) AND action IN ({marks})',
        (*DECISION_DOCUMENTS, *DECISION_ACTIONS),
    ).fetchone()[0]
    if reviewed is not None:
        return reviewed
    return db.execute(
        'SELECT max(r.created_at) FROM documents d JOIN document_revisions r ON r.document_id=d.id AND '
        f"r.revision=d.revision WHERE d.id IN ({docs}) AND d.kind='decision' AND d.status='published'",
        DECISION_DOCUMENTS,
    ).fetchone()[0]


def decided_later(db: sqlite3.Connection, key: str, cutoff: float) -> bool:
    return any(
        json.loads(r['body']).get('milestone_id') == key
        for r in db.execute(
            "SELECT body FROM events WHERE kind IN ('milestone_created','milestone_updated') AND created_at>? "
            'AND body LIKE ?',
            (cutoff, f'%{key}%'),
        )
    )


def wire_milestone(db: sqlite3.Connection, key: str, cutoff: float) -> tuple[str, dict | None]:
    row = db.execute('SELECT * FROM milestones WHERE id=?', (key,)).fetchone()
    reasons = (
        (row is None, 'missing'),
        (row is not None and row['project_id'] is not None, 'not_workspace'),
        (row is not None and row['status'] in ('done', 'cancelled'), 'closed'),
        (row is not None and row['work_category'] not in (None, MAJOR_CATEGORY), 'other_category'),
        (row is not None and decided_later(db, key, cutoff), 'newer_decision'),
    )
    skipped = next((reason for hit, reason in reasons if hit), None)
    if skipped:
        return skipped, None
    want_active = key in WIRED_ACTIVE
    if want_active and len(active_majors(db, key)) >= ACTIVE_LIMIT:
        return 'no_slot', None
    status, hold = (ACTIVE, 0) if want_active else (PAUSED, 1)
    db.execute(
        "UPDATE milestones SET major_initiative=1,work_category=?,status=?,dispatch_hold=?,"
        'version=version+1,updated_at=? WHERE id=?',
        (MAJOR_CATEGORY, status, hold, time.time(), key),
    )
    return 'wired', {'milestone_id': key, 'title': row['title'], 'status': status, 'dispatch_hold': bool(hold),
                     'major_initiative': True, 'work_category': MAJOR_CATEGORY, 'via': MIGRATION}


def record_deferral(db: sqlite3.Connection, task_id: str, prior: int, cutoff: float) -> tuple[str, dict | None]:
    row = db.execute('SELECT id,project_id,priority,status FROM tasks WHERE id=?', (task_id,)).fetchone()
    held = effective_milestone(db, task_id)
    reasons = (
        (row is None, 'missing'),
        (row is not None and row['priority'] <= prior, 'not_deferred'),
        (row is not None and priority_changed_since(db, task_id, cutoff), 'newer_decision'),
        (held is None or not held['major_initiative'], 'no_major_initiative'),
    )
    skipped = next((reason for hit, reason in reasons if hit), None)
    if skipped:
        return skipped, None
    closed = row['status'] in ('done', 'cancelled')
    now = time.time()
    db.execute(
        'INSERT OR IGNORE INTO initiative_deferrals(task_id,milestone_id,prior_priority,deferred_priority,'
        'deferred_at,recorded_by,settled_at,outcome) VALUES(?,?,?,?,?,?,?,?)',
        (task_id, held['id'], prior, row['priority'], now, MIGRATION,
         now if closed else None, 'closed' if closed else None),
    )
    return 'recorded_closed' if closed else 'recorded', {
        'task_id': task_id, 'project_id': row['project_id'], 'milestone_id': held['id'],
        'prior_priority': prior, 'deferred_priority': row['priority'], 'closed': closed,
    }


def wire_decisions(db: sqlite3.Connection) -> tuple[dict, list[tuple[str, dict]]]:
    cutoff = decision_cutoff(db)
    if cutoff is None:
        return {'skipped': 'decision_documents_not_found'}, []
    detail: dict = {'cutoff': cutoff, 'milestones': {}, 'deferrals': {}}
    events = []
    for key in (*WIRED_HELD, *WIRED_ACTIVE):
        outcome, body = wire_milestone(db, key, cutoff)
        detail['milestones'][key] = outcome
        if body:
            events.append(('milestone_updated', body))
    for task_id, prior in DEFERRED_PRIORITIES.items():
        outcome, body = record_deferral(db, task_id, prior, cutoff)
        detail['deferrals'][task_id] = outcome
        if body:
            events.append(('initiative_deferral_recorded', body))
    return detail, events
