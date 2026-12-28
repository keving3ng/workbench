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


def project_is_active(db: sqlite3.Connection, project: str) -> bool:
    row = db.execute('SELECT status FROM projects WHERE id=?', (project,)).fetchone()
    return row is None or row[0] == 'active'


def waits_for_kevin(status: str, blocker: dict | None) -> bool:
    return status == 'blocked' and bool(blocker) and blocker['resolution']['owner'] in USER_OWNERS


def park_new_task(db: sqlite3.Connection, project: str, values: dict) -> None:
    if values['status'] not in PARKED_STATES or project_is_active(db, project):
        return
    if waits_for_kevin(values['status'], values['blocker']):
        return
    values['status'] = NEEDS_SPEC
    values['blocker'] = None
    values['labels'] = with_label(values['labels'])


class TaskWriter(Protocol):
    def event(self, db: sqlite3.Connection, task: str, project: str, kind: str, *details: str) -> int: ...

    def change_status(self, db: sqlite3.Connection, key: str, change: StatusChange) -> None: ...


def park_open_tasks(db: sqlite3.Connection, project: str, actor: str, tasks: TaskWriter) -> None:
    rows = db.execute(
        "SELECT t.id,t.status,t.labels,t.blocker FROM tasks t WHERE t.project_id=? AND t.status IN ('ready','blocked')"
        f" AND t.kevin_hold IS NULL AND {not_open_question_sql('t.id')}",
        (project,),
    ).fetchall()
    for row in rows:
        blocker = json.loads(row['blocker']) if row['blocker'] else None
        if waits_for_kevin(row['status'], blocker):
            continue
        labels = with_label(json.loads(row['labels']))
        change = {'status': NEEDS_SPEC, 'labels': labels, 'blocker': None, 'previous_status': row['status'],
                  'previous_blocker': blocker,
                  'reason': 'project paused'}
        write(db, row['id'], change, actor, tasks)
        tasks.event(db, row['id'], project, 'updated', actor, json.dumps(change))


def resume_parked_tasks(db: sqlite3.Connection, project: str, actor: str, tasks: TaskWriter) -> None:
    rows = db.execute(
        'SELECT id,labels FROM tasks WHERE project_id=? AND status=? AND EXISTS (SELECT 1 FROM json_each(labels) '
        "WHERE value=?) AND coalesce(json_extract(source,'$.external'),0) NOT IN (1,'true')",
        (project, NEEDS_SPEC, PAUSED_LABEL),
    ).fetchall()
    for row in rows:
        labels = [label for label in json.loads(row['labels']) if label != PAUSED_LABEL]
        change = {'status': 'ready', 'labels': labels, 'blocker': None, 'previous_status': NEEDS_SPEC,
                  'reason': 'project resumed'}
        write(db, row['id'], change, actor, tasks)
        tasks.event(db, row['id'], project, 'updated', actor, json.dumps(change))


def with_label(labels: list) -> list:
    return labels if PAUSED_LABEL in labels else [*labels, PAUSED_LABEL]


def write(db: sqlite3.Connection, key: str, change: dict, actor: str, tasks: TaskWriter) -> None:
    columns = {'labels': json.dumps(change['labels'])}
    tasks.change_status(db, key, StatusChange(change['status'], actor, time.time(), columns))
