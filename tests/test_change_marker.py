"""BENCH-106: one cheap marker tells the browser whether anything it could be showing has changed."""
import tempfile
import unittest
from pathlib import Path

from workbench.store import Store


class ChangeMarker(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'marker.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_marker_is_stable_until_something_changes_then_moves(self) -> None:
        first = self.store.change_marker()
        self.assertEqual(self.store.change_marker(), first)
        task = self.store.create_task({'project_id': 'app', 'title': 'Work', 'status': 'ready'}, 'human')
        created = self.store.change_marker()
        self.assertNotEqual(created, first)
        self.store.update_task(task['id'], {'version': task['version'], 'title': 'Work, renamed'}, 'human', '')
        self.assertNotEqual(self.store.change_marker(), created)

    def test_milestone_edits_without_an_event_still_move_the_marker(self) -> None:
        milestone = self.store.save_milestone({'project_id': 'app', 'title': 'Launch', 'outcome': 'Ship it'}, 'human')
        before = self.store.change_marker()
        self.store.save_milestone({'title': 'Launch v2', 'version': milestone['version']}, 'human', milestone['id'])
        self.assertNotEqual(self.store.change_marker(), before)


if __name__ == '__main__':
    unittest.main()
