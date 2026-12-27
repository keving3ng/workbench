import tempfile
import unittest
from pathlib import Path

from workbench.store import Store


class LatestTextAuthor(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(Path(directory.name) / 'db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')

    def create(self, fields: dict) -> dict:
        return self.store.create_task({'project_id': 'app', **fields}, 'human', authenticated=True)

    def edit(self, task: dict, data: dict, actor: str, authenticated: bool) -> dict:
        change = {'version': task['version'], **data}
        return self.store.update_task(task['id'], change, actor, '', authenticated=authenticated)

    def marker(self, task: dict) -> tuple:
        detail = self.store.detail(task['id'])
        return (detail['text_edited_by'], detail['text_edited_by_authenticated'])

    def test_creator_edits_and_non_text_changes_keep_the_marker(self) -> None:
        task = self.create({'title': 'Tidy copy'})
        task = self.edit(task, {'title': 'Tidy the copy'}, 'human', True)
        self.edit(task, {'priority': 1}, 'someone-else', False)
        self.assertEqual(self.marker(task), ('human', True))
        row = self.store.listing_page({'compact': '1', 'project_id': 'app'})['items'][0]
        self.assertIs(row['text_edited_by_authenticated'], True)
        self.store.save_project({'id': 'app', 'name': 'App', 'status': 'paused'}, 'human')
        self.assertEqual(self.marker(task), ('human', True))

    def test_a_text_or_label_change_by_another_actor_is_not_trusted_or_laundered(self) -> None:
        for change, authenticated in (
            ({'title': 'Tidy the copy'}, False), ({'title': 'Tidy the copy'}, True),
            ({'labels': []}, False), ({'labels': ['paused-project']}, False),
        ):
            task = self.create({'title': 'Tidy copy', 'labels': ['needs-review']})
            bumped = self.edit(task, change, 'someone-else', authenticated)
            self.assertEqual(self.marker(task), ('someone-else', False), f'{change} {authenticated}')
            self.edit(bumped, {'description': 'Reworded'}, 'human', True)
            self.assertEqual(self.marker(task), ('human', False))

    def forget_authors(self, *statements: tuple) -> None:
        with self.store.transaction() as db:
            db.execute('UPDATE tasks SET text_edited_by=NULL,text_edited_by_authenticated=NULL')
            for statement in statements:
                db.execute(*statement)
        self.store = Store(self.store.path)

    def test_the_one_time_backfill_fills_only_text_its_history_proves_untouched(self) -> None:
        unknown = (None, None)
        added = "INSERT INTO events(task_id,kind,actor,body,created_at) SELECT ?,'updated','x','nonsense',0"
        cases = (
            ({}, '', ('human', True)), ({'priority': 1}, '', ('human', True)), ({}, added, unknown),
            ({'title': 'Other'}, '', unknown), ({'labels': []}, '', unknown),
            ({}, "DELETE FROM events WHERE task_id=? AND kind='created'", unknown),
            ({}, "UPDATE tasks SET description='unlogged' WHERE id=?", unknown),
            ({}, "UPDATE tasks SET text_edited_by='kept' WHERE id=?", ('kept', None)),
        )
        tasks = [self.create({'title': ' Tidy copy ', 'labels': ['ui']}) for _ in cases]
        for task, (edit, _, _) in zip(tasks, cases, strict=True):
            self.edit(task, edit, 'someone-else', False)
        damaged = [(damage, [task['id']]) for task, (_, damage, _) in zip(tasks, cases, strict=True) if damage]
        self.forget_authors(*damaged, ("DELETE FROM one_off_migrations WHERE name='text-author-backfill'",))
        for task, case in zip(tasks, cases, strict=True):
            self.assertEqual(self.marker(task), case[2], case[:2])
        late = self.create({'title': 'Tidy copy'})
        self.forget_authors()
        self.assertEqual(self.marker(late), unknown)
