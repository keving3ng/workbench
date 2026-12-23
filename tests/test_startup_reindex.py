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

    def test_failing_search_repair_is_logged_and_startup_continues(self) -> None:
        failure = sqlite3.OperationalError('disk I/O error')
        store = Store(self.copy)
        with mock.patch('workbench.search_repair.rebuild_search_index', side_effect=failure), \
                self.assertLogs('workbench.search_repair', 'ERROR') as logs:
            repair_search_index_at_startup(store)
        self.assertIn('OperationalError: disk I/O error', '\n'.join(logs.output))
        self.assertEqual(self.found(store, 'zebratask'), [])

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

    def test_failing_marker_write_is_logged_and_the_repair_stands(self) -> None:
        store = Store(self.copy)
        failure = sqlite3.OperationalError('database is locked')
        with mock.patch('workbench.search_repair.write_marker', side_effect=failure), \
                self.assertLogs('workbench.search_repair', 'ERROR') as logs:
            repair_search_index_at_startup(store)
        self.assertIn('marker write failed; startup continues: OperationalError: database is locked',
                      '\n'.join(logs.output))
        self.assertEqual(self.found(store, 'zebratask'), [self.task['id']])


if __name__ == '__main__':
    unittest.main()
