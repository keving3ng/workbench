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

    def create(self, fields: dict) -> dict:
        return self.store.create_task({'project_id': 'app', **fields}, 'human', authenticated=True)

    def edit(self, task: dict, data: dict, actor: str, authenticated: bool) -> dict:
        change = {'version': task['version'], **data}
        return self.store.update_task(task['id'], change, actor, '', authenticated=authenticated)

    def marker(self, task: dict) -> tuple:
        detail = self.store.detail(task['id'])
        return (detail['text_edited_by'], detail['text_edited_by_authenticated'])

    def test_a_created_ticket_records_its_creator_as_the_text_author(self) -> None:
        self.assertEqual(self.marker(self.create({'title': 'Tidy copy'})), ('human', True))

    def test_a_text_change_records_the_latest_editor_and_whether_it_was_authenticated(self) -> None:
        task = self.create({'title': 'Tidy copy'})
        self.edit(task, {'title': 'Tidy the copy'}, 'someone-else', False)
        self.assertEqual(self.marker(task), ('someone-else', False))

    def test_a_change_that_leaves_the_text_alone_keeps_the_text_author(self) -> None:
        task = self.create({'title': 'Tidy copy'})
        self.edit(task, {'priority': 1}, 'someone-else', False)
        self.assertEqual(self.marker(task)[0], 'human')

    def test_a_later_edit_by_the_creator_cannot_launder_another_authors_text(self) -> None:
        task = self.create({'title': 'Tidy copy'})
        bumped = self.edit(task, {'description': 'Reworded by someone else'}, 'someone-else', False)
        self.edit(bumped, {'title': 'Tidy the copy'}, 'human', True)
        self.assertEqual(self.marker(task), ('human', False))

    def test_the_creators_own_authenticated_edits_keep_the_marker_trusted(self) -> None:
        task = self.create({'title': 'Tidy copy'})
        self.edit(task, {'title': 'Tidy the copy'}, 'human', True)
        self.assertEqual(self.marker(task), ('human', True))

    def test_a_label_change_by_someone_else_breaks_the_trust_chain(self) -> None:
        task = self.create({'title': 'Tidy copy', 'labels': ['needs-review']})
        self.edit(task, {'labels': []}, 'someone-else', False)
        self.assertEqual(self.marker(task), ('someone-else', False))

    def test_an_unauthenticated_edit_under_the_creators_name_is_not_trusted(self) -> None:
        task = self.create({'title': 'Tidy copy'})
        bumped = self.edit(task, {'description': 'Written without sign-in'}, 'human', False)
        self.edit(bumped, {'title': 'Tidy the copy'}, 'human', True)
        self.assertEqual(self.marker(task), ('human', False))

    def test_an_authenticated_edit_by_someone_else_is_not_trusted(self) -> None:
        task = self.create({'title': 'Tidy copy'})
        self.edit(task, {'title': 'Tidy the copy'}, 'bob', True)
        self.assertEqual(self.marker(task), ('bob', False))

    def test_a_compact_list_reports_the_flag_as_a_boolean(self) -> None:
        task = self.create({'title': 'Tidy copy'})
        self.edit(task, {'title': 'Tidy the copy'}, 'human', True)
        rows = self.store.listing_page({'compact': '1', 'project_id': 'app'})['items']
        flags = [row.get('text_edited_by_authenticated') for row in rows if row['id'] == task['id']]
        self.assertEqual(len(flags), 1)
        self.assertIs(flags[0], True)

    def test_the_server_pausing_a_project_keeps_the_marker(self) -> None:
        task = self.create({'title': 'Tidy copy'})
        self.store.save_project({'id': 'app', 'name': 'App', 'status': 'paused'}, 'human')
        self.assertEqual(self.store.detail(task['id'])['labels'], ['paused-project'])
        self.assertEqual(self.marker(task), ('human', True))

    def test_adding_the_paused_label_by_hand_clears_the_marker(self) -> None:
        task = self.create({'title': 'Tidy copy'})
        self.edit(task, {'labels': ['paused-project']}, 'someone-else', False)
        self.assertEqual(self.marker(task), ('someone-else', False))
