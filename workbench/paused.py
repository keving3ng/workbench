import json
import sqlite3
import time
from typing import Protocol

from workbench.boardroom import not_open_question_sql
from workbench.filters import is_truthy
from workbench.review_reasons import USER_OWNERS
from workbench.statuses import NEEDS_SPEC, StatusChange

ACTIVE_PROJECTS = "(SELECT id FROM projects WHERE status='active')"
ACTIVE_PROJECT_SQL = ' AND project_id IN ' + ACTIVE_PROJECTS
TASK_VISIBLE = (
    '(tasks.project_id IN ' + ACTIVE_PROJECTS
    + " AND NOT (tasks.status='blocked' AND EXISTS (SELECT 1 FROM tasks w WHERE "
    "w.id=json_extract(tasks.blocker,'$.resolution.task_id') AND w.project_id NOT IN " + ACTIVE_PROJECTS + '))'
    + ' AND NOT EXISTS (SELECT 1 FROM dependencies d JOIN tasks w ON w.id=d.depends_on WHERE d.task_id=tasks.id '
    "AND w.status NOT IN ('done','cancelled') AND w.project_id NOT IN " + ACTIVE_PROJECTS + '))'
)
TASK_VISIBLE_SQL = ' AND ' + TASK_VISIBLE
COUNT_VISIBLE_SQL = " AND (tasks.status NOT IN ('blocked','review') OR " + TASK_VISIBLE + ')'


def include_paused(filters: dict | None) -> bool:
    return is_truthy((filters or {}).get('include_paused'))


def hides_paused(filters: dict | None) -> bool:
    return not ((filters or {}).get('project_id') or include_paused(filters))


def visible_task_sql(filters: dict | None) -> str:
    return TASK_VISIBLE_SQL if hides_paused(filters) else ''


def visible_document_sql(filters: dict | None) -> str:
    return ACTIVE_PROJECT_SQL if hides_paused(filters) else ''


PAUSED_LABEL = 'paused-project'
PARKED_STATES = ('ready', 'blocked')
PARK_REASON = 'project paused'


def project_is_active(db: sqlite3.Connection, project: str) -> bool:
    row = db.execute('SELECT status FROM projects WHERE id=?', (project,)).fetchone()
    return row is None or row[0] == 'active'


def waits_for_kevin(status: str, blocker: dict | None) -> bool:
    return status == 'blocked' and bool(blocker) and blocker['resolution']['owner'] in USER_OWNERS


class TaskWriter(Protocol):
    def event(self, db: sqlite3.Connection, task: str, project: str, kind: str, *details: str) -> int: ...

    def change_status(self, db: sqlite3.Connection, key: str, change: StatusChange) -> None: ...

    def settle_restored_wait(self, db: sqlite3.Connection, key: str, parked_at: float, actor: str) -> None: ...


def park_open_tasks(db: sqlite3.Connection, project: str, actor: str, tasks: TaskWriter) -> None:
    rows = db.execute(
        "SELECT t.id FROM tasks t WHERE t.project_id=? AND t.status IN ('ready','blocked')"
        f" AND t.kevin_hold IS NULL AND {not_open_question_sql('t.id')}",
        (project,),
    ).fetchall()
    for row in rows:
        park_task(db, row['id'], actor, tasks)


def park_filed_task(db: sqlite3.Connection, key: str, actor: str, tasks: TaskWriter) -> None:
    row = db.execute('SELECT project_id,status FROM tasks WHERE id=?', (key,)).fetchone()
    if row['status'] in PARKED_STATES and not project_is_active(db, row['project_id']):
        park_task(db, key, actor, tasks)


def park_task(db: sqlite3.Connection, key: str, actor: str, tasks: TaskWriter) -> None:
    row = db.execute('SELECT project_id,status,labels,blocker FROM tasks WHERE id=?', (key,)).fetchone()
    blocker = json.loads(row['blocker']) if row['blocker'] else None
    if waits_for_kevin(row['status'], blocker):
        return
    change = {'status': NEEDS_SPEC, 'labels': with_label(json.loads(row['labels'])), 'blocker': None,
              'previous_status': row['status'], 'previous_blocker': blocker, 'reason': PARK_REASON}
    write(db, key, change, actor, tasks)
    tasks.event(db, key, row['project_id'], 'updated', actor, json.dumps(change))


def resume_parked_tasks(db: sqlite3.Connection, project: str, actor: str, tasks: TaskWriter) -> None:
    rows = db.execute(
        'SELECT id,labels FROM tasks WHERE project_id=? AND status=? AND EXISTS (SELECT 1 FROM json_each(labels) '
        "WHERE value=?) AND coalesce(json_extract(source,'$.external'),0) NOT IN (1,'true')",
        (project, NEEDS_SPEC, PAUSED_LABEL),
    ).fetchall()
    restored = []
    for row in rows:
        labels = [label for label in json.loads(row['labels']) if label != PAUSED_LABEL]
        status, blocker, parked_at = state_when_parked(db, row['id'])
        change = {'status': status, 'labels': labels, 'blocker': blocker, 'previous_status': NEEDS_SPEC,
                  'reason': 'project resumed'}
        write(db, row['id'], change, actor, tasks)
        tasks.event(db, row['id'], project, 'updated', actor, json.dumps(change))
        if status == 'blocked':
            restored.append((row['id'], parked_at))
    for key, parked_at in restored:
        tasks.settle_restored_wait(db, key, parked_at, actor)


def state_when_parked(db: sqlite3.Connection, key: str) -> tuple[str, dict | None, float]:
    row = db.execute(
        "SELECT body,created_at FROM events WHERE task_id=? AND kind IN ('created','updated','release') "
        "AND json_valid(body) AND json_type(body,'$.status')='text' "
        "AND (json_extract(body,'$.status')!=? OR json_extract(body,'$.reason')=?) ORDER BY id DESC LIMIT 1",
        (key, NEEDS_SPEC, PARK_REASON),
    ).fetchone()
    body = json.loads(row['body']) if row else {}
    if body.get('reason') != PARK_REASON or body.get('previous_status') != 'blocked':
        return 'ready', None, 0
    return 'blocked', body['previous_blocker'], row['created_at']


def with_label(labels: list) -> list:
    return labels if PAUSED_LABEL in labels else [*labels, PAUSED_LABEL]


def write(db: sqlite3.Connection, key: str, change: dict, actor: str, tasks: TaskWriter) -> None:
    blocker = json.dumps(change['blocker']) if change['blocker'] else None
    columns = {'labels': json.dumps(change['labels']), 'blocker': blocker}
    tasks.change_status(db, key, StatusChange(change['status'], actor, time.time(), columns))
