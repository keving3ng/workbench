import json
import sqlite3

from workbench.blockers import is_release_wait, stored_blocker
from workbench.prerequisites import OPEN_PREREQUISITE_SQL
from workbench.statuses import TERMINAL
from workbench.verified_done import human_hold_labels

BLOCKED_SQL = f"""SELECT t.*, EXISTS(SELECT 1 FROM dependencies d JOIN tasks dep ON dep.id=d.depends_on
    WHERE d.task_id=t.id AND {OPEN_PREREQUISITE_SQL}) AS prerequisite_open,
    (SELECT named.status FROM tasks named WHERE named.id=upper(trim(CASE WHEN json_valid(t.blocker)
        THEN json_extract(t.blocker,'$.resolution.task_id') END))) AS named_status
    FROM tasks t WHERE t.status='blocked'"""


def waits_only_for_release(row: dict) -> bool:
    named_open = row['named_status'] is not None and row['named_status'] not in TERMINAL
    if row.get('kevin_hold') or row['prerequisite_open'] or named_open:
        return False
    if human_hold_labels({'labels': json.loads(row['labels'])}):
        return False
    return is_release_wait(stored_blocker(row['blocker']))


def release_wait_ids(db: sqlite3.Connection, ids: list[str] | None = None) -> set[str]:
    if 'blocker' not in {column[1] for column in db.execute('PRAGMA table_info(tasks)')}:
        return set()
    if ids is None:
        rows = db.execute(BLOCKED_SQL).fetchall()
    else:
        rows = db.execute(BLOCKED_SQL + ' AND t.id IN (SELECT value FROM json_each(?))', (json.dumps(ids),)).fetchall()
    return {row['id'] for row in map(dict, rows) if waits_only_for_release(row)}
