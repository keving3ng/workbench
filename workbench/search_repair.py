import json
import logging
import time
from contextlib import closing

from workbench.search_index import (
    SEARCH_INDEX_VERSION,
    postings_damaged,
    rebuild_postings,
    rebuild_search_index,
    stale_search_entries,
)
from workbench.store import Store

LOG = logging.getLogger('workbench.search_repair')
MARKER = f'search-index-check-v{SEARCH_INDEX_VERSION}'


def has_marker(store: Store) -> bool:
    with closing(store.connect()) as db:
        return db.execute('SELECT 1 FROM one_off_migrations WHERE name=?', (MARKER,)).fetchone() is not None


def rebuild_if_stale(store: Store) -> int:
    with store.transaction() as db:
        if postings_damaged(db):
            LOG.warning('Search index check: damaged postings found, rebuilding them')
            rebuild_postings(db)
        stale = stale_search_entries(db)
        if stale:
            rebuild_search_index(db)
        return len(stale)


def write_marker(store: Store, stale: int) -> None:
    with store.transaction() as db:
        db.execute(
            'INSERT OR REPLACE INTO one_off_migrations(name,ran_at,detail) VALUES(?,?,?)',
            (MARKER, time.time(), json.dumps({'stale': stale})),
        )


def check_search_index(store: Store) -> int | None:
    try:
        if has_marker(store):
            LOG.info('Search index check skipped: marker %s is present', MARKER)
            return None
        return rebuild_if_stale(store)
    except Exception as error:
        LOG.error(
            'Search index check failed; startup continues: %s: %s', type(error).__name__, error, exc_info=True
        )
        return None


def record_check(store: Store, stale: int) -> None:
    try:
        write_marker(store, stale)
    except Exception as error:
        LOG.error(
            'Search index marker write failed; startup continues: %s: %s', type(error).__name__, error, exc_info=True
        )


def repair_search_index_at_startup(store: Store) -> None:
    if store.frozen():
        return
    stale = check_search_index(store)
    if stale is None:
        return
    LOG.info('Search index check: %d stale search entries found, %d rebuilt', stale, stale)
    record_check(store, stale)
