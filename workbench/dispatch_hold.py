import sqlite3

from workbench.errors import Problem

HOLD_CODE = 'initiative_hold'
HELD_STATUS = 'planned'
EXPEDITED_PRIORITY = 0
HELD_MILESTONES = f"SELECT id FROM milestones WHERE dispatch_hold=1 AND status='{HELD_STATUS}'"
HELD_TITLES = f"SELECT id,title FROM milestones WHERE dispatch_hold=1 AND status='{HELD_STATUS}'"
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


def holds_for(db: sqlite3.Connection, tasks: list[dict]) -> list[dict | None]:
    exposed = any(t.get('effective_milestone_id') and t['priority'] > EXPEDITED_PRIORITY for t in tasks)
    titles = {r[0]: r[1] for r in db.execute(HELD_TITLES)} if exposed and has_holds(db) else {}
    return [describe_hold(task, titles) for task in tasks]


def describe_hold(task: dict, held_titles: dict[str, str]) -> dict | None:
    initiative = task.get('effective_milestone_id')
    if initiative not in held_titles or task['priority'] <= EXPEDITED_PRIORITY:
        return None
    inherited = '' if task.get('milestone_id') == initiative else ' (inherited from a parent ticket)'
    return {
        'code': HOLD_CODE,
        'initiative_id': initiative,
        'initiative_title': held_titles[initiative],
        'inherited': bool(inherited),
        'reason': f'{initiative} is on a dispatch hold while it is planned{inherited}',
        'remedy': f'Kevin moves {initiative} to active or clears its dispatch hold; P0 work is exempt',
    }


def refuse_held(db: sqlite3.Connection, task: dict) -> None:
    hold = holds_for(db, [task])[0]
    if hold:
        raise Problem(
            409,
            f"Task {task['id']} cannot start: {hold['reason']}. {hold['remedy']}.",
            HOLD_CODE,
            {'task_status': task['status'], **hold},
        )


def lifts_hold(old: dict | None, values: dict) -> bool:
    return bool(old) and is_holding(old) and not is_holding(values)
