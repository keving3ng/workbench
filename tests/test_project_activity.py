"""BENCH-113: a project's last_activity_at follows its work, not only its own settings."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from workbench.store import Store

LONG_AGO = 1_700_000_000.0


class ProjectActivity(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'activity.db'
        self.store = Store(self.path)
        self.store.save_project({'id': 'old', 'name': 'Old'}, 'human')
        self.store.save_project({'id': 'newer', 'name': 'Newer'}, 'human')
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE projects SET updated_at=?', (LONG_AGO,))
            db.execute('UPDATE events SET created_at=?', (LONG_AGO,))

    def tearDown(self) -> None:
        self.directory.cleanup()

    def activity(self) -> dict:
        return {project['id']: project['last_activity_at'] for project in self.store.projects()}

    def test_idle_project_activity_is_its_own_update_time(self) -> None:
        self.assertEqual(self.activity(), {'old': LONG_AGO, 'newer': LONG_AGO})
        self.assertEqual(self.store.project_context('old', ['project'])['project']['last_activity_at'], LONG_AGO)

    def test_a_ticket_comment_moves_last_activity_to_now_and_the_project_to_the_top(self) -> None:
        task = self.store.create_task({'project_id': 'old', 'title': 'Work', 'status': 'ready'}, 'human')
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE tasks SET updated_at=?', (LONG_AGO,))
            db.execute('UPDATE events SET created_at=?', (LONG_AGO,))
        self.assertEqual(self.activity()['old'], LONG_AGO)
        self.store.comment(task['id'], {'body': 'progress'}, 'agent')
        activity = self.activity()
        self.assertGreater(activity['old'], LONG_AGO + 1000)
        self.assertEqual(activity['newer'], LONG_AGO)
        self.assertEqual(self.store.projects()[0]['updated_at'], LONG_AGO, 'updated_at keeps meaning the settings time')

    def test_document_edits_count_as_activity(self) -> None:
        document = self.store.save_document({'project_id': 'newer', 'title': 'Note', 'content': 'text'}, 'agent')
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE events SET created_at=?', (LONG_AGO,))
            db.execute('UPDATE documents SET updated_at=? WHERE id=?', (LONG_AGO + 5, document['id']))
        self.assertEqual(self.activity()['newer'], LONG_AGO + 5)


if __name__ == '__main__':
    unittest.main()
