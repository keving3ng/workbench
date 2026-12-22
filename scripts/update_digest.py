import sys
import time
from pathlib import Path

from workbench.digest import update_digest
from workbench.store import Store

USAGE_EXIT = 2
MIN_ARGUMENTS = 2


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
