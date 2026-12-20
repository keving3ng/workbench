import sqlite3

from workbench.errors import Problem

HOLD_CODE = 'initiative_hold'
HELD_STATUS = 'planned'
EXPEDITED_PRIORITY = 0
HELD_MILESTONES = f"SELECT id FROM milestones WHERE dispatch_hold=1 AND status='{HELD_STATUS}'"
HELD_TASKS = (
    'WITH RECURSIVE scope(id,milestone_id) AS ('
    'SELECT id,milestone_id FROM tasks WHERE parent_id IS NULL UNION ALL '
    'SELECT c.id,coalesce(c.milestone_id,s.milestone_id) FROM tasks c JOIN scope s ON c.parent_id=s.id) '
    f'SELECT id FROM scope WHERE milestone_id IN ({HELD_MILESTONES})'
)
DISPATCHABLE_SQL = f' AND (t.priority<={EXPEDITED_PRIORITY} OR t.id NOT IN ({HELD_TASKS}))'


def has_holds(db: sqlite3.Connection) -> bool:
    return 'dispatch_hold' in {r[1] for r in db.execute('PRAGMA table_info(milestones)')}


def ensure_hold_column(db: sqlite3.Connection) -> None:
    if not has_holds(db):
        db.execute('ALTER TABLE milestones ADD COLUMN dispatch_hold INTEGER NOT NULL DEFAULT 0')


def dispatchable_sql(db: sqlite3.Connection) -> str:
    return DISPATCHABLE_SQL if has_holds(db) else ''


def is_holding(milestone: dict) -> bool:
    return bool(milestone.get('dispatch_hold')) and milestone['status'] == HELD_STATUS


def hold_for(db: sqlite3.Connection, task: dict) -> dict | None:
    initiative = task.get('effective_milestone_id')
    if not initiative or task['priority'] <= EXPEDITED_PRIORITY or not has_holds(db):
        return None
    row = db.execute('SELECT id,title,status,dispatch_hold FROM milestones WHERE id=?', (initiative,)).fetchone()
    if row is None or not is_holding(dict(row)):
        return None
    inherited = '' if task.get('milestone_id') == initiative else ' (inherited from a parent ticket)'
    return {
        'code': HOLD_CODE,
        'initiative_id': initiative,
        'initiative_title': row['title'],
        'inherited': bool(inherited),
        'reason': f'{initiative} is on a dispatch hold while it is planned{inherited}',
        'remedy': f'Kevin moves {initiative} to active or clears its dispatch hold; P0 work is exempt',
    }


def refuse_held(db: sqlite3.Connection, task: dict) -> None:
    hold = hold_for(db, task)
    if hold:
        raise Problem(
            409,
            f"Task {task['id']} cannot start: {hold['reason']}. {hold['remedy']}.",
            HOLD_CODE,
            {'task_status': task['status'], **hold},
        )


def lifts_hold(old: dict | None, values: dict) -> bool:
    return bool(old) and is_holding(old) and not is_holding(values)
