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


def stored_categories(db: sqlite3.Connection, table: str) -> dict[str, str]:
    return {r[0]: r[1] for r in db.execute(f'SELECT id,work_category FROM {table} WHERE work_category IS NOT NULL')}


def resolve_all(db: sqlite3.Connection, tasks: list[dict]) -> list[dict]:
    milestones, projects = stored_categories(db, 'milestones'), stored_categories(db, 'projects')
    return [resolve(task, milestones, projects) for task in tasks]


def resolve(task: dict, milestones: dict[str, str], projects: dict[str, str]) -> dict:
    milestone = task.get('effective_milestone_id')
    candidates = (
        ('ticket', task['id'], task.get('work_category')),
        ('milestone', milestone, milestones.get(milestone)),
        ('project', task['project_id'], projects.get(task['project_id'])),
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
