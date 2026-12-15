"""BENCH-159: open, unclaimed tickets whose work looks finished.

Three rules, each with its evidence: the newest delivery receipt reports health `healthy`, a document
linked to the ticket is approved, or every subtask is finished with at least one done. The check only
reads; closing a ticket stays a human or agent decision.
"""
import json
import sqlite3

# Every open state except in_progress, which belongs to its agent. Review stays in: submitting a document
# moves its ticket to review, so an approved document usually sits on a review ticket.
CANDIDATE_STATES = ('needs_spec', 'ready', 'blocked', 'review')


def _candidates(db: sqlite3.Connection, project: str | None, now: float) -> dict:
    marks = ','.join('?' * len(CANDIDATE_STATES))
    rows = db.execute(
        f'SELECT id,project_id,title,status,priority,updated_at FROM tasks WHERE status IN ({marks}) '
        'AND (claim_until IS NULL OR claim_until<=?) AND (? IS NULL OR project_id=?) ORDER BY id',
        (*CANDIDATE_STATES, now, project, project),
    ).fetchall()
    return {row['id']: dict(row) for row in rows}


def _deliveries(db: sqlite3.Connection, wanted: str) -> dict:
    found = {}
    for row in db.execute(
        "SELECT id,task_id,body,created_at FROM events WHERE id IN (SELECT max(id) FROM events "
        "WHERE kind='task_delivered' AND task_id IN (SELECT value FROM json_each(?)) GROUP BY task_id)",
        (wanted,),
    ):
        receipt = json.loads(row['body'])
        if receipt.get('health_status') == 'healthy':
            found[row['task_id']] = {
                'rule': 'healthy_delivery', 'event_id': row['id'], 'recorded_at': row['created_at'],
                **{f: receipt.get(f) for f in ('commit_sha', 'branch', 'release_id', 'live_url')},
            }
    return found


def _documents(db: sqlite3.Connection, wanted: str) -> dict:
    found = {}
    for row in db.execute(
        "SELECT id,task_id,title,revision FROM documents WHERE status='approved' "
        'AND task_id IN (SELECT value FROM json_each(?)) ORDER BY task_id,id', (wanted,),
    ):
        found.setdefault(row['task_id'], {'rule': 'document_approved', 'document_id': row['id'],
                                          'title': row['title'], 'revision': row['revision']})
    return found


def _subtasks(db: sqlite3.Connection, wanted: str) -> dict:
    children: dict[str, list] = {}
    for row in db.execute(
        'SELECT id,parent_id,status FROM tasks WHERE parent_id IN (SELECT value FROM json_each(?)) ORDER BY number',
        (wanted,),
    ):
        children.setdefault(row['parent_id'], []).append(row)
    found = {}
    for parent, rows in children.items():
        states = [r['status'] for r in rows]
        if all(s in ('done', 'cancelled') for s in states) and 'done' in states:
            found[parent] = {'rule': 'subtasks_done', 'subtask_ids': [r['id'] for r in rows],
                             'done': states.count('done'), 'cancelled': states.count('cancelled')}
    return found


def find(db: sqlite3.Connection, project: str | None, now: float) -> list[dict]:
    """Each matching ticket once, with every rule it matched and that rule's evidence."""
    tasks = _candidates(db, project, now)
    wanted = json.dumps(sorted(tasks))
    matches = [_deliveries(db, wanted), _documents(db, wanted), _subtasks(db, wanted)]
    items = []
    for key, task in tasks.items():
        evidence = [found[key] for found in matches if key in found]
        if evidence:
            items.append({**task, 'rules': [e['rule'] for e in evidence], 'evidence': evidence})
    items.sort(key=lambda item: (item['priority'], item['updated_at'], item['id']))
    return items
