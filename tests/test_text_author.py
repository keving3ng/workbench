import tempfile
import unittest
from pathlib import Path

from workbench.store import Store


class LatestTextAuthor(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_a_created_ticket_records_its_creator_as_the_text_author(self) -> None:
        task = self.store.create_task({'project_id': 'app', 'title': 'Tidy copy'}, 'human', authenticated=True)
        detail = self.store.detail(task['id'])
        self.assertEqual((detail['text_edited_by'], detail['text_edited_by_authenticated']), ('human', True))

    def test_a_text_change_records_the_latest_editor_and_whether_it_was_authenticated(self) -> None:
        task = self.store.create_task({'project_id': 'app', 'title': 'Tidy copy'}, 'human', authenticated=True)
        self.store.update_task(task['id'], {'version': task['version'], 'title': 'Tidy the copy'}, 'someone-else', '', authenticated=False)
        detail = self.store.detail(task['id'])
        self.assertEqual((detail['text_edited_by'], detail['text_edited_by_authenticated']), ('someone-else', False))

    def test_a_change_that_leaves_the_text_alone_keeps_the_text_author(self) -> None:
        task = self.store.create_task({'project_id': 'app', 'title': 'Tidy copy'}, 'human', authenticated=True)
        self.store.update_task(task['id'], {'version': task['version'], 'priority': 1}, 'someone-else', '', authenticated=False)
        detail = self.store.detail(task['id'])
        self.assertEqual(detail['text_edited_by'], 'human')
