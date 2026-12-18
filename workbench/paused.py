"""BENCH-185: tickets in paused or archived projects leave the queues until the project resumes.

The manual queue (your_actions), the blocked and review lists and counts, the review queue and the ready queue skip
them by default, as they skip a blocked ticket that waits on a paused project's ticket (blocker resolution.task_id or
an unfinished dependency). Their status never changes: a direct id read, a project_id filter naming the project, or
include_paused=true still reaches them, and they come back on their own once the project is active again.

BENCH-186: pausing also parks the project's unclaimed ready and blocked tickets (needs_spec, label paused-project),
filing a ready or blocked ticket into a paused project parks it, and resuming returns parked tickets to ready.
"""

import json
import sqlite3
import time
from collections.abc import Callable

from workbench.statuses import NEEDS_SPEC

ACTIVE_PROJECTS = "(SELECT id FROM projects WHERE status='active')"
# Append to a WHERE clause on documents (or any table with project_id).
ACTIVE_PROJECT_SQL = ' AND project_id IN ' + ACTIVE_PROJECTS
# A boolean expression over the tasks table (unaliased): the ticket is not held by a paused project.
TASK_VISIBLE = (
    '(tasks.project_id IN ' + ACTIVE_PROJECTS
    + " AND NOT (tasks.status='blocked' AND EXISTS (SELECT 1 FROM tasks w WHERE "
    "w.id=json_extract(tasks.blocker,'$.resolution.task_id') AND w.project_id NOT IN " + ACTIVE_PROJECTS + '))'
    + ' AND NOT EXISTS (SELECT 1 FROM dependencies d JOIN tasks w ON w.id=d.depends_on WHERE d.task_id=tasks.id '
    "AND w.status NOT IN ('done','cancelled') AND w.project_id NOT IN " + ACTIVE_PROJECTS + '))'
)
TASK_VISIBLE_SQL = ' AND ' + TASK_VISIBLE
# Status counts: only the Blocked and Review tabs drop held tickets.
COUNT_VISIBLE_SQL = " AND (tasks.status NOT IN ('blocked','review') OR " + TASK_VISIBLE + ')'


def include_paused(filters: dict | None) -> bool:
    """True when the caller asked for paused-project tickets with include_paused=true."""
    value = (filters or {}).get('include_paused')
    return value is True or str(value).strip().lower() in ('1', 'true', 'yes')


def hides_paused(filters: dict | None) -> bool:
    """True when a queue read should leave out tickets held by paused or archived projects. Naming a project in
    project_id is an explicit choice to see it, so only the all-projects reads hide them."""
    return not ((filters or {}).get('project_id') or include_paused(filters))


def visible_task_sql(filters: dict | None) -> str:
    return TASK_VISIBLE_SQL if hides_paused(filters) else ''


def visible_document_sql(filters: dict | None) -> str:
    return ACTIVE_PROJECT_SQL if hides_paused(filters) else ''


# BENCH-186: open tickets of a paused or archived project are parked as needs_spec with this label, so they leave
# the ready, blocked and manual queues; resuming the project returns the labelled tickets to ready.
PAUSED_LABEL = 'paused-project'
PARKED_STATES = ('ready', 'blocked')


def project_is_active(db: sqlite3.Connection, project: str) -> bool:
    row = db.execute('SELECT status FROM projects WHERE id=?', (project,)).fetchone()
    return row is None or row[0] == 'active'


def park_new_task(db: sqlite3.Connection, project: str, values: dict) -> None:
    """A ticket filed as ready or blocked into a paused or archived project is parked on creation."""
    if values['status'] not in PARKED_STATES or project_is_active(db, project):
        return
    values['status'] = NEEDS_SPEC
    values['blocker'] = None
    values['labels'] = with_label(values['labels'])


def park_open_tasks(db: sqlite3.Connection, project: str, actor: str, record: Callable[..., int]) -> None:
    """Park the project's ready and blocked tickets. The cleared blocker stays in the audit event."""
    rows = db.execute(
        "SELECT id,status,labels,blocker FROM tasks WHERE project_id=? AND status IN ('ready','blocked')",
        (project,),
    ).fetchall()
    for row in rows:
        labels = with_label(json.loads(row['labels']))
        change = {'status': NEEDS_SPEC, 'labels': labels, 'blocker': None, 'previous_status': row['status'],
                  'previous_blocker': json.loads(row['blocker']) if row['blocker'] else None,
                  'reason': 'project paused'}
        write(db, row['id'], change, actor)
        record(db, row['id'], project, 'updated', actor, json.dumps(change))


def resume_parked_tasks(db: sqlite3.Connection, project: str, actor: str, record: Callable[..., int]) -> None:
    """Return the project's parked tickets to ready. Tickets from external sources keep waiting for triage."""
    rows = db.execute(
        'SELECT id,labels FROM tasks WHERE project_id=? AND status=? AND EXISTS (SELECT 1 FROM json_each(labels) '
        "WHERE value=?) AND coalesce(json_extract(source,'$.external'),0) NOT IN (1,'true')",
        (project, NEEDS_SPEC, PAUSED_LABEL),
    ).fetchall()
    for row in rows:
        labels = [label for label in json.loads(row['labels']) if label != PAUSED_LABEL]
        change = {'status': 'ready', 'labels': labels, 'blocker': None, 'previous_status': NEEDS_SPEC,
                  'reason': 'project resumed'}
        write(db, row['id'], change, actor)
        record(db, row['id'], project, 'updated', actor, json.dumps(change))


def with_label(labels: list) -> list:
    return labels if PAUSED_LABEL in labels else [*labels, PAUSED_LABEL]


def write(db: sqlite3.Connection, key: str, change: dict, actor: str) -> None:
    db.execute(
        'UPDATE tasks SET status=?,labels=?,blocker=NULL,version=version+1,updated_at=?,updated_by=? WHERE id=?',
        (change['status'], json.dumps(change['labels']), time.time(), actor, key),
    )
