"""BENCH-185: tickets in paused or archived projects leave the queues until the project resumes.

The manual queue (your_actions), the blocked and review lists, the review queue and the ready queue skip them by
default. Their status never changes: a direct id read, a project_id filter naming the project, or include_paused=true
still reaches them, and they come back on their own once the project is active again.
"""

# Append to a WHERE clause on tasks or documents (both carry project_id).
ACTIVE_PROJECT_SQL = " AND project_id IN (SELECT id FROM projects WHERE status='active')"


def include_paused(filters: dict | None) -> bool:
    """True when the caller asked for paused-project tickets with include_paused=true."""
    value = (filters or {}).get('include_paused')
    return value is True or str(value).strip().lower() in ('1', 'true', 'yes')


def hides_paused(filters: dict | None) -> bool:
    """True when a queue read should leave out tickets of paused or archived projects. Naming the project in
    project_id is an explicit choice to see it, so only the all-projects reads hide them."""
    return not ((filters or {}).get('project_id') or include_paused(filters))


def active_project_sql(filters: dict | None) -> str:
    return ACTIVE_PROJECT_SQL if hides_paused(filters) else ''
