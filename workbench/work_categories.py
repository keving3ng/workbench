import sqlite3

from workbench.errors import require
from workbench.verified_done import label_keys

CATEGORIES = ('product', 'factory', 'evaluation', 'emergency')
FALLBACK_CATEGORY = 'product'
CATEGORY_TABLES = ('tasks', 'milestones', 'projects')
CATEGORY_HELP = 'work_category must be product, factory, evaluation, emergency or null'


def ensure_category_columns(db: sqlite3.Connection) -> None:
    for table in CATEGORY_TABLES:
        if 'work_category' not in {r[1] for r in db.execute(f'PRAGMA table_info({table})')}:
            db.execute(f'ALTER TABLE {table} ADD COLUMN work_category TEXT')


def category_input(value: object) -> str | None:
    require(value is None or value in CATEGORIES, CATEGORY_HELP)
    return value


def stored_category(db: sqlite3.Connection, table: str, key: str | None) -> str | None:
    if not key:
        return None
    row = db.execute(f'SELECT work_category FROM {table} WHERE id=?', (key,)).fetchone()
    return row[0] if row else None


def resolve(db: sqlite3.Connection, task: dict) -> dict:
    milestone = task.get('effective_milestone_id')
    candidates = (
        ('ticket', task['id'], task.get('work_category')),
        ('milestone', milestone, stored_category(db, 'milestones', milestone)),
        ('project', task['project_id'], stored_category(db, 'projects', task['project_id'])),
    )
    chosen = next((c for c in candidates if c[2]), ('fallback', None, FALLBACK_CATEGORY))
    source, source_id, category = chosen
    issues = []
    if source == 'fallback':
        issues.append({
            'code': 'category_missing',
            'message': f"{task['id']}, its milestone and project {task['project_id']} set no work category; "
            f'using {FALLBACK_CATEGORY} until one is set',
        })
    hinted = sorted(label_keys(task.get('labels') or []) & set(CATEGORIES) - {category})
    if hinted and source != 'ticket':
        issues.append({
            'code': 'category_ambiguous',
            'message': f"labels name {', '.join(hinted)} but the {source} gives {category}; set work_category on "
            'the ticket to say which is meant',
            'labels': hinted,
        })
    return {'category': category, 'source': source, 'source_id': source_id, 'issues': issues}


def snapshot(resolved: dict) -> dict:
    return {k: resolved[k] for k in ('category', 'source', 'source_id')}


Target = tuple[str, str]


def save_default(db: sqlite3.Connection, target: Target, old: dict | None, values: dict, human: bool) -> str | None:
    table, key = target
    category = category_input(values.get('work_category'))
    require(
        human or category == (old or {}).get('work_category'),
        f'Only Kevin sets or changes the work category of a {table[:-1]}; ask on a ticket',
        403,
    )
    db.execute(f'UPDATE {table} SET work_category=? WHERE id=?', (category, key))
    return category
