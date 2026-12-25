import tempfile
import unittest
from pathlib import Path

from workbench.store import Store


class ChangeMarkerBench106(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'marker.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_marker_is_stable_until_a_write_with_or_without_an_event_moves_it(self) -> None:
        task = self.store.create_task({'project_id': 'app', 'title': 'Work', 'status': 'ready'}, 'human')
        plan = self.store.save_milestone({'project_id': 'app', 'title': 'Launch', 'outcome': 'Ship it'}, 'human')
        writes = {
            'create': lambda: self.store.create_task({'project_id': 'app', 'title': 'New'}, 'human'),
            'rename': lambda: self.store.update_task(task['id'], {'version': 1, 'title': 'Renamed'}, 'human', ''),
            'milestone': lambda: self.store.save_milestone({'title': 'v2', 'version': 1}, 'human', plan['id']),
        }
        for name, write in writes.items():
            with self.subTest(write=name):
                before = self.store.change_marker()
                self.assertEqual(self.store.change_marker(), before)
                write()
                self.assertNotEqual(self.store.change_marker(), before)
