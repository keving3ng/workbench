import sqlite3


def index_search_item(db: sqlite3.Connection, kind: str, entity_id: str, *fields: str | float | None) -> None:
    project_id, task_id, document_id, doc_kind, author, created_at, title, body = fields
    db.execute('DELETE FROM search_index WHERE kind=? AND entity_id=?', (kind, str(entity_id)))
    if title or body:
        db.execute(
            'INSERT INTO search_index(kind,entity_id,project_id,task_id,document_id,doc_kind,author,created_at,'
            'title,body) VALUES(?,?,?,?,?,?,?,?,?,?)',
            (
                kind,
                str(entity_id),
                project_id or '',
                task_id or '',
                document_id or '',
                doc_kind or '',
                author or '',
                float(created_at or 0.0),
                title or '',
                body or '',
            ),
        )

def rebuild_search_index(db: sqlite3.Connection) -> None:
    db.execute('DELETE FROM search_index')
    for row in db.execute(
        'SELECT id, project_id, title, description, acceptance, result, created_by, updated_at FROM tasks'
    ).fetchall():
        body = '\n'.join(
            part for part in (row['description'], row['acceptance'], row['result']) if part and part.strip()
        )
        index_search_item(
            db,
            'tasks',
            row['id'],
            row['project_id'],
            row['id'],
            '',
            '',
            row['created_by'],
            row['updated_at'],
            row['title'],
            body,
        )
    for row in db.execute(
        'SELECT id, project_id, task_id, kind, title, content, created_by, updated_at FROM documents'
    ).fetchall():
        index_search_item(
            db,
            'documents',
            row['id'],
            row['project_id'],
            row['task_id'] or '',
            row['id'],
            row['kind'],
            row['created_by'],
            row['updated_at'],
            row['title'],
            row['content'],
        )
    for row in db.execute(
        "SELECT e.id, e.project_id, e.task_id, e.actor, e.body, e.created_at, coalesce(t.title, e.task_id, '') AS "
        "task_title FROM events e LEFT JOIN tasks t ON t.id=e.task_id WHERE e.kind='comment'"
    ).fetchall():
        index_search_item(
            db,
            'comments',
            f"comment:{row['id']}",
            row['project_id'],
            row['task_id'] or '',
            '',
            '',
            row['actor'],
            row['created_at'],
            row['task_title'],
            row['body'],
        )
