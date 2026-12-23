import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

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

    def test_startup_rebuilds_stale_search_entries_and_leaves_records_unchanged(self) -> None:
        before = records(self.copy)
        with self.assertLogs('workbench.store', 'INFO') as logs:
            store = Store(self.copy)
        self.assertIn('3 stale search entries found, 3 rebuilt', '\n'.join(logs.output))
        self.assertEqual(records(self.copy), before)
        self.assertEqual(self.found(store, 'zebratask'), [self.task['id']])
        self.assertEqual(self.found(store, 'zebradocument'), [self.document['id']])
        self.assertEqual(len(self.found(store, 'zebracomment')), 1)

    def test_failing_search_repair_is_logged_and_startup_continues(self) -> None:
        failure = sqlite3.OperationalError('disk I/O error')
        with mock.patch('workbench.store.rebuild_search_index', side_effect=failure), \
                self.assertLogs('workbench.store', 'ERROR') as logs:
            store = Store(self.copy)
        self.assertIn('OperationalError: disk I/O error', '\n'.join(logs.output))
        self.assertEqual(self.found(store, 'zebratask'), [])


if __name__ == '__main__':
    unittest.main()
