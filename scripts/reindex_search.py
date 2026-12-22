#!/usr/bin/env python3
import argparse
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workbench.search_index import rebuild_search_index
from workbench.store import DATABASE_SCHEMA_VERSION

TASK_ENTRIES = (
    "SELECT t.id, t.description, t.acceptance, t.result, s.body FROM tasks t "
    "LEFT JOIN search_index s ON s.kind='tasks' AND s.entity_id=t.id ORDER BY t.id"
)


def expected_task_body(row: sqlite3.Row) -> str:
    parts = (row['description'], row['acceptance'], row['result'])
    return '\n'.join(part for part in parts if part and part.strip())


def stale_task_ids(db: sqlite3.Connection) -> list[str]:
    return [row['id'] for row in db.execute(TASK_ENTRIES) if row['body'] != expected_task_body(row)]


def open_database(path: Path, read_only: bool) -> sqlite3.Connection:
    mode = 'ro' if read_only else 'rw'
    db = sqlite3.connect(f'{path.resolve().as_uri()}?mode={mode}', uri=True, timeout=15, isolation_level=None)
    db.row_factory = sqlite3.Row
    return db


def parse_arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description='Rebuild the Workbench search index from existing tasks, documents and comments.'
    )
    parser.add_argument('database', help='path to workbench.db')
    parser.add_argument('--check', action='store_true', help='only list stale task entries; write nothing')
    return parser.parse_args(argv)


def schema_problem(db: sqlite3.Connection, path: Path) -> str:
    version = db.execute('PRAGMA user_version').fetchone()[0]
    if version == DATABASE_SCHEMA_VERSION:
        return ''
    return (f'{path} is at schema version {version}, not {DATABASE_SCHEMA_VERSION}; '
            'start Workbench on it once to migrate, then rerun')


def report_stale(db: sqlite3.Connection) -> int:
    stale = stale_task_ids(db)
    print(f'{len(stale)} stale task search entries: {", ".join(stale) or "none"}')
    return 0


def rebuild(db: sqlite3.Connection) -> int:
    db.execute('BEGIN IMMEDIATE')
    stale = stale_task_ids(db)
    rebuild_search_index(db)
    remaining = stale_task_ids(db)
    db.execute('COMMIT')
    print(f'Rebuilt the search index; {len(stale)} stale task entries fixed, {len(remaining)} still stale')
    return 1 if remaining else 0


def main(argv: list[str] | None = None) -> int:
    arguments = parse_arguments(argv)
    path = Path(arguments.database).expanduser()
    if not path.is_file():
        print(f'{path} is not a database file', file=sys.stderr)
        return 1
    with closing(open_database(path, arguments.check)) as db:
        problem = schema_problem(db, path)
        if problem:
            print(problem, file=sys.stderr)
            return 1
        return report_stale(db) if arguments.check else rebuild(db)


if __name__ == '__main__':
    sys.exit(main())
