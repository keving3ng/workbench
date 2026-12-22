import sys
import time
from pathlib import Path

from workbench.digest import digest_title, render_digest
from workbench.store import Store

DIGEST_ACTOR = 'digest'
DIGEST_ROW_LIMIT = 500
USAGE_EXIT = 2
MIN_ARGUMENTS = 2


def existing_digest(store: Store, project_id: str) -> dict | None:
    rows = store.list_documents({'project_id': project_id, 'kind': 'memory', 'limit': DIGEST_ROW_LIMIT})
    matches = [row for row in rows if row['title'] == digest_title(project_id)]
    return matches[0] if matches else None


def update_digest(store: Store, project_id: str, now: float) -> dict:
    rows = store.list_documents({'project_id': project_id, 'limit': DIGEST_ROW_LIMIT})
    data = {
        'project_id': project_id,
        'title': digest_title(project_id),
        'kind': 'memory',
        'content': render_digest(project_id, rows, now),
    }
    current = existing_digest(store, project_id)
    if current is None:
        return store.save_document(data, DIGEST_ACTOR)
    if store.document_detail(current['id'])['content'] == data['content']:
        return current
    return store.save_document({**data, 'version': current['version']}, DIGEST_ACTOR, current['id'])


def main(argv: list[str]) -> int:
    if len(argv) < MIN_ARGUMENTS:
        print('usage: update_digest.py DB_PATH PROJECT_ID [PROJECT_ID ...]')
        return USAGE_EXIT
    store = Store(Path(argv[0]))
    for project_id in argv[1:]:
        doc = update_digest(store, project_id, time.time())
        print(f"{project_id}: {doc['id']} revision {doc['revision']}")
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
