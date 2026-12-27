import json
import logging
import sqlite3
import time

LOG = logging.getLogger(__name__)
BACKFILL_MARKER = 'text-author-backfill'
TEXT_AUTHOR_FIELDS = ('title', 'description', 'acceptance', 'context', 'links', 'labels')


def event_object(body: str) -> dict | None:
    try:
        parsed = json.loads(body)
    except (TypeError, ValueError, RecursionError):
        return None
    return parsed if isinstance(parsed, dict) else None


def matches_creation(task: sqlite3.Row, created: dict) -> bool:
    title = created.get('title')
    if not isinstance(title, str) or title.strip() != task['title']:
        return False
    return (
        created.get('description') == task['description']
        and created.get('acceptance') == task['acceptance']
        and created.get('labels') == json.loads(task['labels'])
        and created.get('context', '') == task['context']
        and created.get('links', []) == json.loads(task['links'])
    )


def text_untouched(db: sqlite3.Connection, task: sqlite3.Row) -> bool:
    events = db.execute(
        "SELECT kind,body FROM events WHERE task_id=? AND kind IN ('created','updated')", (task['id'],)
    ).fetchall()
    created = [event_object(event['body']) for event in events if event['kind'] == 'created']
    if len(created) != 1 or created[0] is None or not matches_creation(task, created[0]):
        return False
    changes = [event_object(event['body']) for event in events if event['kind'] == 'updated']
    return all(change is not None and not set(change) & set(TEXT_AUTHOR_FIELDS) for change in changes)


def backfill_text_authors(db: sqlite3.Connection) -> None:
    if db.execute('SELECT 1 FROM one_off_migrations WHERE name=?', (BACKFILL_MARKER,)).fetchone():
        return
    rows = db.execute(
        'SELECT id,title,description,acceptance,context,links,labels FROM tasks '
        'WHERE text_edited_by IS NULL AND text_edited_by_authenticated IS NULL'
    ).fetchall()
    proven = [row['id'] for row in rows if text_untouched(db, row)]
    db.executemany(
        'UPDATE tasks SET text_edited_by=created_by,text_edited_by_authenticated=created_by_authenticated '
        'WHERE id=?',
        [(key,) for key in proven],
    )
    detail = {'filled': len(proven), 'left_unknown': len(rows) - len(proven)}
    db.execute(
        'INSERT INTO one_off_migrations(name,ran_at,detail) VALUES(?,?,?)',
        (BACKFILL_MARKER, time.time(), json.dumps(detail)),
    )
    LOG.info('Text author backfill: %s', detail)
