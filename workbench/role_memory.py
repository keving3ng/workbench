"""BENCH-178: each Boardroom role has a profile document and a memory document, both Workbench documents.

The role's document ids live in their own table, so a lookup never depends on a document title. Titles with the
role prefixes are reserved: the generic document path refuses them, so only this module writes these documents.
The profile is written when the role is created. The memory is written only by the role itself.
"""

import sqlite3

from workbench.errors import require

ROLE_PROJECT = 'bench'
PROFILE_KIND = 'document'
MEMORY_KIND = 'memory'
PROFILE_PREFIX = 'Role profile: '
MEMORY_PREFIX = 'Role memory: '
RESERVED_PREFIXES = (PROFILE_PREFIX, MEMORY_PREFIX)


def ensure_role_table(db: sqlite3.Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS role_documents (
            role TEXT PRIMARY KEY,
            profile_id TEXT NOT NULL,
            memory_id TEXT NOT NULL
        )
    ''')


def is_reserved_title(title: object) -> bool:
    if not isinstance(title, str):
        return False
    folded = title.strip().casefold()
    return any(folded.startswith(prefix.casefold()) for prefix in RESERVED_PREFIXES)


def role_ids(db: sqlite3.Connection, role: str) -> dict | None:
    row = db.execute('SELECT profile_id, memory_id FROM role_documents WHERE role=?', (role,)).fetchone()
    return dict(row) if row else None


def ensure_role_documents(store: object, role: str, actor: str) -> dict:
    """Create the profile and memory documents for a role once. Returns their ids."""
    require(role.strip() != '', 'A role needs a name')
    with store.connect() as db:
        existing = role_ids(db, role)
    if existing:
        return _ids_view(existing)
    profile = store.save_document(_document(PROFILE_PREFIX, role, PROFILE_KIND, 'Profile'), actor, reserved_ok=True)
    memory = store.save_document(_document(MEMORY_PREFIX, role, MEMORY_KIND, 'Memory'), actor, reserved_ok=True)
    with store.transaction() as db:
        db.execute(
            'INSERT OR IGNORE INTO role_documents(role, profile_id, memory_id) VALUES (?,?,?)',
            (role, profile['id'], memory['id']),
        )
        return _ids_view(role_ids(db, role))


def write_role_memory(store: object, role: str, content: str, actor: str) -> dict:
    """Replace a role's memory. Only the role itself may write it."""
    require(actor == role, 'Only the role can write its own memory', 403)
    with store.connect() as db:
        ids = role_ids(db, role)
        require(ids is not None, 'Ensure the role documents before writing its memory', 409)
        current = store.document(db, ids['memory_id'])
    data = {
        'project_id': ROLE_PROJECT,
        'title': current['title'],
        'kind': MEMORY_KIND,
        'content': content,
        'version': current['version'],
    }
    return store.save_document(data, actor, key=ids['memory_id'], reserved_ok=True)


def _ids_view(ids: dict) -> dict:
    return {'profile': ids['profile_id'], 'memory': ids['memory_id']}


def _document(prefix: str, role: str, kind: str, label: str) -> dict:
    return {
        'project_id': ROLE_PROJECT,
        'title': f'{prefix}{role}',
        'kind': kind,
        'content': f'{label} for the {role} role.\n',
    }
