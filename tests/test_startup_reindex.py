import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from workbench import search_index
from workbench.search_repair import repair_search_index_at_startup
from workbench.store import Store

STALE_ENTRIES = ("UPDATE search_index SET body='' WHERE kind='tasks' AND entity_id=?",
                 "UPDATE search_index SET body='' WHERE kind='documents' AND entity_id=?",
                 "DELETE FROM search_index WHERE kind='comments' AND entity_id=?")


def records(path: Path) -> list[str]:
    with closing(sqlite3.connect(path)) as db:
        return [line for line in db.iterdump() if 'search_index' not in line]


class StartupSearchRepair(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        original = Path(self.directory.name) / 'seed.db'
        store = Store(original)
        store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.task = store.create_task({'project_id': 'app', 'title': 'Ticket', 'result': 'zebratask'}, 'human')
        self.document = store.save_document(
            {'project_id': 'app', 'title': 'Runbook', 'content': 'zebradocument', 'kind': 'document'}, 'writer')
        comment = store.comment(self.task['id'], {'body': 'zebracomment'}, 'agent')
        entity_ids = (self.task['id'], self.document['id'], f"comment:{comment['id']}")
        with closing(sqlite3.connect(original)) as db, db:
            for statement, entity_id in zip(STALE_ENTRIES, entity_ids, strict=True):
                db.execute(statement, (entity_id,))
        self.copy = Path(self.directory.name) / 'copy.db'
        shutil.copy(original, self.copy)

    def tearDown(self) -> None:
        self.directory.cleanup()

    def found(self, store: Store, query: str) -> list[str]:
        return [item['id'] for item in store.search_content({'q': query})['items']]

    def make_task_entry_stale(self) -> None:
        with closing(sqlite3.connect(self.copy)) as db, db:
            db.execute(STALE_ENTRIES[0], (self.task['id'],))

    def test_opening_the_store_alone_does_not_repair_the_search_index(self) -> None:
        self.assertEqual(self.found(Store(self.copy), 'zebratask'), [])

    def test_startup_rebuilds_stale_search_entries_and_leaves_records_unchanged(self) -> None:
        store = Store(self.copy)
        before = records(self.copy)
        with self.assertLogs('workbench.search_repair', 'INFO') as logs:
            repair_search_index_at_startup(store)
        self.assertIn('3 stale search entries found, 3 rebuilt', '\n'.join(logs.output))
        self.assertEqual([line for line in records(self.copy) if 'one_off_migrations' not in line],
                         [line for line in before if 'one_off_migrations' not in line])
        self.assertEqual(self.found(store, 'zebratask'), [self.task['id']])
        self.assertEqual(self.found(store, 'zebradocument'), [self.document['id']])
        self.assertEqual(len(self.found(store, 'zebracomment')), 1)

    def test_bench_282_startup_rebuilds_damaged_postings_before_writing_its_marker(self) -> None:
        with closing(sqlite3.connect(self.copy)) as db, db:
            db.execute('UPDATE search_index_data SET block=randomblob(length(block)) WHERE id>10')
        repair_search_index_at_startup(Store(self.copy))
        store = Store(self.copy)
        self.assertEqual(self.found(store, 'zebratask'), [self.task['id']])
        self.assertEqual(self.found(store, 'zebradocument'), [self.document['id']])

    def test_bench_283_startup_rebuilds_a_row_with_a_non_numeric_created_at(self) -> None:
        repair_search_index_at_startup(Store(self.copy))
        with closing(sqlite3.connect(self.copy)) as db, db:
            db.execute('DELETE FROM one_off_migrations WHERE name LIKE ?', ('search-index-check-%',))
            db.execute("UPDATE search_index SET created_at='garbage' WHERE kind='documents'")
        repair_search_index_at_startup(Store(self.copy))
        self.assertEqual(self.found(Store(self.copy), 'zebradocument'), [self.document['id']])

    def test_failing_repair_or_marker_write_is_logged_and_startup_continues(self) -> None:
        cases = (
            ('rebuild_search_index', 'disk I/O error', 'OperationalError: disk I/O error', []),
            ('write_marker', 'database is locked',
             'marker write failed; startup continues: OperationalError: database is locked', [self.task['id']]),
        )
        for target, message, logged, found in cases:
            with self.subTest(target=target):
                store = Store(self.copy)
                with mock.patch(f'workbench.search_repair.{target}', side_effect=sqlite3.OperationalError(message)), \
                        self.assertLogs('workbench.search_repair', 'ERROR') as logs:
                    repair_search_index_at_startup(store)
                self.assertIn(logged, '\n'.join(logs.output))
                self.assertEqual(self.found(store, 'zebratask'), found)

    def test_bench_305_opening_a_legacy_index_rekeys_it_and_a_rewrite_does_not_scan_it(self) -> None:
        with closing(sqlite3.connect(self.copy)) as db, db:
            db.executemany("INSERT INTO events(task_id,project_id,kind,actor,body,created_at) "
                           "VALUES(?,'app','comment','agent','filler',1)", [(self.task['id'],)] * 500)
            db.execute("INSERT INTO search_index(kind,entity_id,body) SELECT 'comments','comment:'||id,body "
                       "FROM events WHERE body='filler'")
            db.execute('DROP TABLE IF EXISTS search_index_keys')
            db.execute('UPDATE search_index SET rowid=rowid+100000')
        store = Store(self.copy)
        self.assertEqual(self.found(store, 'zebratask'), [self.task['id']])
        comment = store.comment(self.task['id'], {'body': 'zebrafirst'}, 'agent')
        steps = []
        with closing(sqlite3.connect(self.copy)) as db, db:
            db.set_progress_handler(lambda: steps.append(1), 100)
            search_index.index_search_item(db, 'comments', f"comment:{comment['id']}", 'app', self.task['id'], '',
                                           '', 'agent', 1.0, 'Ticket', 'zebrasecond')
        self.assertLess(len(steps), 30)
        self.assertEqual(self.found(store, 'zebrafirst'), [])
        self.assertEqual(len(self.found(store, 'zebrasecond')), 1)

    def test_second_startup_with_the_marker_present_does_not_scan(self) -> None:
        store = Store(self.copy)
        repair_search_index_at_startup(store)
        self.make_task_entry_stale()
        with mock.patch('workbench.search_repair.stale_search_entries',
                        wraps=search_index.stale_search_entries) as scan:
            repair_search_index_at_startup(Store(self.copy))
        self.assertEqual(scan.call_count, 0)

    def test_stale_index_with_only_an_older_marker_is_repaired(self) -> None:
        store = Store(self.copy)
        with closing(sqlite3.connect(self.copy)) as db, db:
            db.execute("INSERT INTO one_off_migrations(name,ran_at,detail) VALUES('search-index-check-v0',0,'{}')")
        repair_search_index_at_startup(store)
        self.assertEqual(self.found(store, 'zebratask'), [self.task['id']])



if __name__ == '__main__':
    unittest.main()
