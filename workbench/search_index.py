import sqlite3
from collections.abc import Iterator

SEARCH_INDEX_VERSION = 2

SearchEntry = tuple[str, str, str, str, str, str, str, float, str, str]
SearchKey = tuple[str, str]

TASK_ROWS = 'SELECT id, project_id, title, description, acceptance, result, created_by, updated_at FROM tasks'
DOCUMENT_ROWS = 'SELECT id, project_id, task_id, kind, title, content, created_by, updated_at FROM documents'
COMMENT_ROWS = (
    "SELECT e.id, e.project_id, e.task_id, e.actor, e.body, e.created_at, coalesce(t.title, e.task_id, '') AS "
    "task_title FROM events e LEFT JOIN tasks t ON t.id=e.task_id WHERE e.kind='comment'"
)
INDEXED_ROWS = (
    'SELECT kind, entity_id, project_id, task_id, document_id, doc_kind, author, created_at, title, body '
    "FROM search_index WHERE typeof(created_at) IN ('integer','real')"
)
UNDATED_KEYS = "SELECT kind, entity_id FROM search_index WHERE typeof(created_at) NOT IN ('integer','real')"


def search_entry(kind: str, entity_id: str, *fields: str | float | None) -> SearchEntry:
    project_id, task_id, document_id, doc_kind, author, created_at, title, body = fields
    return (
        kind,
        str(entity_id),
        str(project_id or ''),
        str(task_id or ''),
        str(document_id or ''),
        str(doc_kind or ''),
        str(author or ''),
        float(created_at or 0.0),
        str(title or ''),
        str(body or ''),
    )


def has_text(entry: SearchEntry) -> bool:
    title, body = entry[-2:]
    return bool(title or body)


def ensure_search_keys(db: sqlite3.Connection) -> bool:
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='search_index_keys'").fetchone()
    db.execute('''CREATE TABLE IF NOT EXISTS search_index_keys (
        id INTEGER PRIMARY KEY, kind TEXT NOT NULL, entity_id TEXT NOT NULL, UNIQUE(kind, entity_id))''')
    return exists is None


def search_rowid(db: sqlite3.Connection, key: SearchKey) -> int:
    db.execute('INSERT OR IGNORE INTO search_index_keys(kind,entity_id) VALUES(?,?)', key)
    return db.execute('SELECT id FROM search_index_keys WHERE kind=? AND entity_id=?', key).fetchone()[0]


def insert_search_entry(db: sqlite3.Connection, entry: SearchEntry) -> None:
    db.execute(
        'INSERT INTO search_index(rowid,kind,entity_id,project_id,task_id,document_id,doc_kind,author,created_at,'
        'title,body) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
        (search_rowid(db, (entry[0], entry[1])), *entry),
    )


def index_search_item(db: sqlite3.Connection, kind: str, entity_id: str, *fields: str | float | None) -> None:
    db.execute(
        'DELETE FROM search_index WHERE rowid=(SELECT id FROM search_index_keys WHERE kind=? AND entity_id=?)',
        (kind, str(entity_id)),
    )
    entry = search_entry(kind, entity_id, *fields)
    if has_text(entry):
        insert_search_entry(db, entry)


def retitle_task_comments(db: sqlite3.Connection, task_id: str) -> None:
    db.execute(
        "UPDATE search_index SET title=(SELECT title FROM tasks WHERE id=?) WHERE kind='comments' AND task_id=?",
        (task_id, task_id),
    )


def task_body(row: sqlite3.Row) -> str:
    parts = (row['description'], row['acceptance'], row['result'])
    return '\n'.join(part for part in parts if part and part.strip())


def task_entries(db: sqlite3.Connection) -> Iterator[SearchEntry]:
    for row in db.execute(TASK_ROWS).fetchall():
        yield search_entry('tasks', row['id'], row['project_id'], row['id'], '', '', row['created_by'],
                           row['updated_at'], row['title'], task_body(row))


def document_entries(db: sqlite3.Connection) -> Iterator[SearchEntry]:
    for row in db.execute(DOCUMENT_ROWS).fetchall():
        yield search_entry('documents', row['id'], row['project_id'], row['task_id'], row['id'], row['kind'],
                           row['created_by'], row['updated_at'], row['title'], row['content'])


def comment_entries(db: sqlite3.Connection) -> Iterator[SearchEntry]:
    for row in db.execute(COMMENT_ROWS).fetchall():
        yield search_entry('comments', f"comment:{row['id']}", row['project_id'], row['task_id'], '', '',
                           row['actor'], row['created_at'], row['task_title'], row['body'])


def expected_search_entries(db: sqlite3.Connection) -> list[SearchEntry]:
    entries = [*task_entries(db), *document_entries(db), *comment_entries(db)]
    return [entry for entry in entries if has_text(entry)]


def indexed_search_entries(db: sqlite3.Connection) -> list[SearchEntry]:
    return [search_entry(*tuple(row)) for row in db.execute(INDEXED_ROWS).fetchall()]


def searchable_fields(entry: SearchEntry) -> tuple[str, ...]:
    kind, entity_id, project_id, task_id, document_id, doc_kind, author, _created_at, title, body = entry
    return (kind, entity_id, project_id, task_id, document_id, doc_kind, author, title, body)


def entries_by_key(entries: list[SearchEntry]) -> dict[SearchKey, list[tuple[str, ...]]]:
    grouped: dict[SearchKey, list[tuple[str, ...]]] = {}
    for entry in entries:
        grouped.setdefault((entry[0], entry[1]), []).append(searchable_fields(entry))
    return grouped


def stale_search_entries(db: sqlite3.Connection) -> list[SearchKey]:
    expected = entries_by_key(expected_search_entries(db))
    indexed = entries_by_key(indexed_search_entries(db))
    undated = {tuple(row) for row in db.execute(UNDATED_KEYS).fetchall()}
    keys = expected.keys() | indexed.keys() | undated
    return sorted(key for key in keys if key in undated or expected.get(key) != indexed.get(key))


def postings_damaged(db: sqlite3.Connection) -> bool:
    try:
        db.execute("INSERT INTO search_index(search_index) VALUES('integrity-check')")
    except sqlite3.OperationalError:
        raise
    except sqlite3.DatabaseError:
        return True
    return False


def rebuild_postings(db: sqlite3.Connection) -> None:
    db.execute("INSERT INTO search_index(search_index) VALUES('rebuild')")


def rebuild_search_index(db: sqlite3.Connection) -> None:
    ensure_search_keys(db)
    db.execute('DELETE FROM search_index')
    db.execute('DELETE FROM search_index_keys')
    for entry in expected_search_entries(db):
        insert_search_entry(db, entry)
