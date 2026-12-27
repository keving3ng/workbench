import hashlib
import json
import sqlite3

from workbench.verified_done import guard_problems, label_keys

ASKED_TEXT = ('title', 'description', 'acceptance', 'work_type')
SPOKEN_KINDS = frozenset({
    'review_decided', 'review_withdrawn', 'document_reject', 'document_request_changes', 'auto_done',
})


def asked_fingerprint(asked: dict) -> str:
    bound = [*(asked[name] for name in ASKED_TEXT), sorted(asked['labels'])]
    return hashlib.sha256(json.dumps(bound).encode()).hexdigest()


def readable_asked(asked: object) -> bool:
    return (isinstance(asked, dict) and all(isinstance(asked.get(name), str) for name in ASKED_TEXT)
            and isinstance(asked.get('labels'), list) and all(isinstance(label, str) for label in asked['labels']))


def awaits_release(task: dict) -> bool:
    blocker = task['blocker'] or {}
    owner = (blocker.get('resolution') or {}).get('owner')
    return task['status'] == 'blocked' and blocker.get('cause') == 'dependency' and owner == 'agent'


def closed_before(event: sqlite3.Row) -> bool:
    if event['kind'] != 'updated':
        return False
    try:
        changes = json.loads(event['body'])
    except (ValueError, RecursionError):
        return True
    return not isinstance(changes, dict) or changes.get('status') in ('done', 'cancelled')


def kevin_spoke_or_was_asked(db: sqlite3.Connection, task_id: str) -> bool:
    record = db.execute(
        "SELECT 1 FROM boardroom_records WHERE (kind='ticket_decision' OR (kind='ask' AND status='live')) "
        "AND json_extract(body,'$.task_id')=?", (task_id,),
    ).fetchone()
    events = db.execute('SELECT kind, actor, body FROM events WHERE task_id=?', (task_id,)).fetchall()
    return record is not None or any(
        event['kind'] in SPOKEN_KINDS or closed_before(event)
        or (event['actor'] == 'human' and event['kind'] != 'created')
        for event in events
    )


def confirmed_close_allowed(db: sqlite3.Connection, task: dict, project_id: str, judged: str) -> bool:
    if task['project_id'] != project_id or not awaits_release(task) or task.get('dispatch_hold'):
        return False
    if judged != asked_fingerprint(task) or any('security' in key for key in label_keys(task['labels'])):
        return False
    unfinished = db.execute(
        'SELECT 1 FROM dependencies d JOIN tasks p ON p.id=d.depends_on '
        "WHERE d.task_id=? AND p.status!='done'", (task['id'],),
    ).fetchone()
    return unfinished is None and not guard_problems(db, task) and not kevin_spoke_or_was_asked(db, task['id'])
