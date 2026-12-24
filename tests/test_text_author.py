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

    def test_a_later_edit_by_the_creator_cannot_launder_another_authors_text(self) -> None:
        task = self.store.create_task({'project_id': 'app', 'title': 'Tidy copy'}, 'human', authenticated=True)
        bumped = self.store.update_task(task['id'], {'version': task['version'], 'description': 'Reworded by someone else'}, 'someone-else', '', authenticated=False)
        self.store.update_task(task['id'], {'version': bumped['version'], 'title': 'Tidy the copy'}, 'human', '', authenticated=True)
        detail = self.store.detail(task['id'])
        self.assertEqual((detail['text_edited_by'], detail['text_edited_by_authenticated']), ('human', False))

    def test_the_creators_own_authenticated_edits_keep_the_marker_trusted(self) -> None:
        task = self.store.create_task({'project_id': 'app', 'title': 'Tidy copy'}, 'human', authenticated=True)
        self.store.update_task(task['id'], {'version': task['version'], 'title': 'Tidy the copy'}, 'human', '', authenticated=True)
        detail = self.store.detail(task['id'])
        self.assertEqual((detail['text_edited_by'], detail['text_edited_by_authenticated']), ('human', True))

    def test_a_label_change_by_someone_else_breaks_the_trust_chain(self) -> None:
        task = self.store.create_task({'project_id': 'app', 'title': 'Tidy copy', 'labels': ['needs-review']}, 'human', authenticated=True)
        self.store.update_task(task['id'], {'version': task['version'], 'labels': []}, 'someone-else', '', authenticated=False)
        detail = self.store.detail(task['id'])
        self.assertEqual((detail['text_edited_by'], detail['text_edited_by_authenticated']), ('someone-else', False))

    def test_an_unauthenticated_edit_under_the_creators_name_is_not_trusted(self) -> None:
        task = self.store.create_task({'project_id': 'app', 'title': 'Tidy copy'}, 'human', authenticated=True)
        bumped = self.store.update_task(task['id'], {'version': task['version'], 'description': 'Written without sign-in'}, 'human', '', authenticated=False)
        self.store.update_task(task['id'], {'version': bumped['version'], 'title': 'Tidy the copy'}, 'human', '', authenticated=True)
        detail = self.store.detail(task['id'])
        self.assertEqual((detail['text_edited_by'], detail['text_edited_by_authenticated']), ('human', False))
