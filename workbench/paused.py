"""BENCH-185: tickets in paused or archived projects leave the queues until the project resumes.

The manual queue (your_actions), the blocked and review lists and counts, the review queue and the ready queue skip
them by default, as they skip a blocked ticket that waits on a paused project's ticket (blocker resolution.task_id or
an unfinished dependency). Their status never changes: a direct id read, a project_id filter naming the project, or
include_paused=true still reaches them, and they come back on their own once the project is active again.
"""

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
