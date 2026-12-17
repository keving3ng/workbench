"""Boardroom records: typed, append-only company records (decisions, initiatives, asks) in Workbench's database."""
import json
import secrets
import sqlite3
import time

from workbench.errors import Problem, require

BOARDROOM_KINDS = ('decision', 'initiative', 'key_result', 'change', 'budget', 'role', 'ask')
RECORD_STATUSES = ('live', 'superseded')


def ensure_boardroom_table(db: sqlite3.Connection) -> None:
    """Additive and idempotent: safe to run on every start."""
    db.execute('''CREATE TABLE IF NOT EXISTS boardroom_records (
        id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        subject_key TEXT,
        status TEXT NOT NULL DEFAULT 'live',
        superseded_by TEXT REFERENCES boardroom_records(id),
        body TEXT NOT NULL,
        created_by TEXT NOT NULL,
        created_at REAL NOT NULL)''')
    db.execute('''CREATE UNIQUE INDEX IF NOT EXISTS boardroom_one_live_decision
        ON boardroom_records(subject_key)
        WHERE kind = 'decision' AND status = 'live' AND subject_key IS NOT NULL''')


def validate_record(kind: str, subject_key: str | None, body: dict) -> None:
    require(kind in BOARDROOM_KINDS, f'kind must be one of {", ".join(BOARDROOM_KINDS)}')
    require(subject_key is None or (isinstance(subject_key, str) and subject_key.strip() != ''),
            'subject_key must be a non-empty string or null')
    require(isinstance(body, dict), 'body must be an object')


def live_decision_for(db: sqlite3.Connection, subject_key: str) -> str | None:
    row = db.execute(
        "SELECT id FROM boardroom_records WHERE kind = 'decision' AND status = 'live' AND subject_key = ?",
        (subject_key,),
    ).fetchone()
    return row['id'] if row else None


def retire_superseded(db: sqlite3.Connection, old_id: str) -> None:
    """Mark the replaced record as no longer live, before the insert, so the live-decision index allows the new row."""
    updated = db.execute(
        "UPDATE boardroom_records SET status = 'superseded' WHERE id = ? AND status = 'live'",
        (old_id,),
    ).rowcount
    require(updated == 1, f'Record {old_id} is not live and cannot be superseded', 409)


def link_superseded(db: sqlite3.Connection, old_id: str, new_id: str) -> None:
    """Point the replaced record at its replacement. Runs after the insert so the foreign key resolves."""
    db.execute('UPDATE boardroom_records SET superseded_by = ? WHERE id = ?', (new_id, old_id))


def check_decision_slot(db: sqlite3.Connection, kind: str, subject_key: str | None, supersedes: str | None) -> None:
    """A second live Decision on the same subject_key is refused unless it supersedes the first."""
    if kind != 'decision' or subject_key is None:
        return
    live_id = live_decision_for(db, subject_key)
    if live_id is None or live_id == supersedes:
        return
    raise Problem(
        409,
        f'A live decision already exists for subject_key "{subject_key}" ({live_id}). '
        'Supersede it explicitly to replace it.',
        'decision_subject_taken',
    )


def insert_record(db: sqlite3.Connection, kind: str, subject_key: str | None, body: dict, actor: str) -> str:
    """Insert a live record. Callers check the decision slot and handle supersession around this call."""
    record_id = f'BR-{secrets.token_hex(4).upper()}'
    db.execute(
        'INSERT INTO boardroom_records(id,kind,subject_key,status,superseded_by,body,created_by,created_at) '
        'VALUES(?,?,?,?,?,?,?,?)',
        (record_id, kind, subject_key, 'live', None, json.dumps(body, sort_keys=True), actor, time.time()),
    )
    return record_id


def search_records(
        db: sqlite3.Connection, kind: str | None, subject_key: str | None, include_superseded: bool,
) -> list[dict]:
    clauses: list[str] = []
    params: list[str] = []
    if kind is not None:
        clauses.append('kind = ?')
        params.append(kind)
    if subject_key is not None:
        clauses.append('subject_key = ?')
        params.append(subject_key)
    if not include_superseded:
        clauses.append("status = 'live'")
    where = f'WHERE {" AND ".join(clauses)}' if clauses else ''
    rows = db.execute(
        f'SELECT id,kind,subject_key,status,superseded_by,body,created_by,created_at '
        f'FROM boardroom_records {where} ORDER BY created_at, id',
        params,
    ).fetchall()
    return [record_view(row) for row in rows]


def record_view(row: sqlite3.Row) -> dict:
    return {
        'id': row['id'],
        'kind': row['kind'],
        'subject_key': row['subject_key'],
        'status': row['status'],
        'superseded_by': row['superseded_by'],
        'body': json.loads(row['body']),
        'created_by': row['created_by'],
        'created_at': row['created_at'],
    }
