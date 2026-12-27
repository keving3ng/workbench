import re
import sqlite3

from workbench import ticket_format

DOCUMENT_ROWS = 10
STORED_LINKS = {
    'ticket links': (
        "SELECT t.id AS source, json_extract(j.value,'$.when') AS cited_for, t.updated_at AS at "
        "FROM tasks t, json_each(t.links) j WHERE t.links LIKE ? AND json_extract(j.value,'$.target')=?"
    ),
    'comment links': (
        "SELECT c.task_id AS source, json_extract(j.value,'$.when') AS cited_for, t.updated_at AS at "
        'FROM comment_details c, json_each(c.links) j JOIN tasks t ON t.id=c.task_id '
        "WHERE c.links LIKE ? AND json_extract(j.value,'$.target')=?"
    ),
}


def named_in_documents(db: sqlite3.Connection, target: str) -> list[sqlite3.Row]:
    whole_id = re.compile(rf'(?<![A-Za-z0-9-]){re.escape(target)}(?![A-Za-z0-9-])')
    rows = db.execute(
        'SELECT id AS source, content, updated_at AS at FROM documents WHERE instr(content,?)>0 '
        'AND id NOT IN (SELECT page_id FROM projects)', (target,))
    return [row for row in rows if whole_id.search(row['content'])]


def sources(db: sqlite3.Connection, target: str, skip: set[str]) -> list[tuple[str, str]]:
    found: dict[str, tuple[bool, float, str]] = {
        row['source']: (False, row['at'], '') for row in named_in_documents(db, target)}
    for statement in STORED_LINKS.values():
        for row in db.execute(statement, (f'%{target}%', target)):
            found[row['source']] = (True, row['at'], row['cited_for'] or found.get(row['source'], (0, 0, ''))[2])
    kept = [(key, value) for key, value in found.items() if key != target and key not in skip]
    return [(key, value[2]) for key, value in sorted(kept, key=lambda item: (item[1][0], item[1][1], item[0]))]


def backlink(db: sqlite3.Connection, source: tuple[str, str]) -> dict:
    key, cited_for = source
    row = ticket_format.resolved_link(db, {'target': key, 'when': cited_for})
    if 'when' in row:
        row['cited_for'] = row.pop('when')
    return row


def document_backlinks(db: sqlite3.Connection, document_id: str) -> dict:
    found = sources(db, document_id, set())
    if not found:
        return {}
    shown = {'linked_from': [backlink(db, source) for source in found[-DOCUMENT_ROWS:]]}
    if len(found) > DOCUMENT_ROWS:
        shown['linked_from_total'] = len(found)
    return shown
