import sqlite3

from workbench.errors import require

REFERENCE_TABLES = {'task_id': 'tasks', 'parent_id': 'tasks', 'milestone_id': 'milestones'}


def require_known_reference(db: sqlite3.Connection, filters: dict, field: str) -> None:
    value = filters.get(field)
    if not value:
        return
    row = db.execute(f'SELECT 1 FROM {REFERENCE_TABLES[field]} WHERE id=?', (str(value).upper(),)).fetchone()
    require(row is not None, f"Unknown {field} filter '{value}'; no {REFERENCE_TABLES[field][:-1]} has that ID")
