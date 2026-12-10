"""BENCH-91: needs_spec replaces backlog, and new tasks default to ready."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from workbench import mcp
from workbench.store import Problem, Store


class StatusTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = Store(Path(self.directory.name) / 'workbench.db')
        self.store.save_project({'id': 'app', 'name': 'App', 'locations': {}}, 'human')

    def create(self, **values) -> dict:
        return self.store.create_task({'project_id': 'app', 'title': 'Task', **values}, 'human')

    def batch(self, *tasks) -> list[dict]:
        result = self.store.batch_create_tasks({'project_id': 'app', 'tasks': list(tasks)}, 'human')
        return [self.store.detail(task['id']) for task in result['items']]

    def test_new_tasks_default_to_ready(self) -> None:
        self.assertEqual(self.create()['status'], 'ready')
        self.assertEqual(self.batch({'title': 'One'})[0]['status'], 'ready')

    def test_external_text_defaults_to_needs_spec_but_explicit_status_wins(self) -> None:
        external = {'external': True}
        self.assertEqual(self.create(source=external)['status'], 'needs_spec')
        self.assertEqual(self.batch({'title': 'One', 'source': external})[0]['status'], 'needs_spec')
        self.assertEqual(self.create(source=external, status='ready')['status'], 'ready')

    def test_backlog_input_alias(self) -> None:
        created = self.create(status='backlog')
        self.assertEqual(created['status'], 'needs_spec')
        self.assertEqual(self.batch({'title': 'One', 'status': 'backlog'})[0]['status'], 'needs_spec')
        ready = self.create()
        updated = self.store.update_task(ready['id'], {'version': ready['version'], 'status': 'backlog'}, 'human', '')
        self.assertEqual(updated['status'], 'needs_spec')
        by_old_name = [task['id'] for task in self.store.listing({'status': 'backlog'})]
        self.assertEqual(by_old_name, [task['id'] for task in self.store.listing({'status': 'needs_spec'})])
        self.assertEqual(len(by_old_name), 3)

    def test_claimed_task_moved_with_old_name_releases_the_claim(self) -> None:
        task = self.create()
        claim = self.store.claim({}, 'worker', task['id'])
        moved = self.store.update_task(
            task['id'], {'version': claim['version'], 'status': 'backlog'}, 'worker', claim['claim_token']
        )
        self.assertEqual((moved['status'], moved['claim_active']), ('needs_spec', False))

    def test_needs_spec_is_never_handed_out(self) -> None:
        task = self.create(status='needs_spec', priority=0)
        self.assertEqual(self.store.ready_queue({})['items'], [])
        with self.assertRaises(Problem):
            self.store.claim({'project_id': 'app'}, 'worker')
        with self.assertRaises(Problem):
            self.store.claim({}, 'worker', task['id'])
        ready = self.create(priority=3)
        self.assertEqual([item['id'] for item in self.store.ready_queue({})['items']], [ready['id']])
        self.assertEqual(self.store.next_task({'project_id': 'app'}, 'worker')['next_task']['id'], ready['id'])
        self.assertEqual(self.store.detail(task['id'])['status'], 'needs_spec')

    def test_backlog_rows_migrate_once_and_again_after_a_rollback(self) -> None:
        task, untouched = self.create(status='needs_spec'), self.create()
        for expected_migrations in (1, 2):
            with sqlite3.connect(self.store.path) as db:
                db.execute("UPDATE tasks SET status='backlog' WHERE id=?", (task['id'],))
            Store(self.store.path)
            migrated = Store(self.store.path).detail(task['id'])
            events = [event for event in migrated['events'] if event['kind'] == 'status_migrated']
            self.assertEqual(migrated['status'], 'needs_spec')
            self.assertEqual(migrated['version'], task['version'] + expected_migrations)
            self.assertEqual(migrated['updated_at'], task['updated_at'])
            self.assertEqual(len(events), expected_migrations)
            self.assertEqual(json.loads(events[0]['body']), {'previous_status': 'backlog', 'status': 'needs_spec'})
        self.assertEqual(self.store.detail(untouched['id'])['version'], untouched['version'])

    def test_mcp_advertises_the_new_rule(self) -> None:
        create = next(tool for tool in mcp.TOOLS if tool['name'] == 'create_task')
        self.assertIn('New tickets start in ready', create['description'])
        statuses = create['inputSchema']['properties']['status']['enum']
        self.assertIn('needs_spec', statuses)
        self.assertNotIn('backlog', statuses)


if __name__ == '__main__':
    unittest.main()
