"""BENCH-117: list responses carry totals, and a long active list cannot hide in-progress work."""
import tempfile
import unittest
from pathlib import Path

from workbench.routes import RouteContext, list_tasks
from workbench.store import Store

ACTIVE_COUNT = 120
PAGE = 100


class TaskListTotals(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'list.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        for number in range(ACTIVE_COUNT):
            self.store.create_task(
                {'project_id': 'app', 'title': f'Ready {number}', 'status': 'ready', 'priority': 1}, 'human'
            )
        newest = self.store.create_task(
            {'project_id': 'app', 'title': 'Running', 'status': 'ready', 'priority': 1}, 'human'
        )
        claim = self.store.claim({}, 'agent', newest['id'])
        self.running = claim['id']

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_default_list_puts_in_progress_first_and_counts_are_exact(self) -> None:
        items = self.store.listing({'status': 'active'})
        self.assertEqual(len(items), PAGE)
        self.assertEqual(items[0]['id'], self.running)
        counts = self.store.status_counts({})
        self.assertEqual((counts['ready'], counts['in_progress']), (ACTIVE_COUNT, 1))

    def test_list_response_reports_total_and_next_offset(self) -> None:
        for offset, expected_next in ((0, PAGE), (PAGE, None)):
            with self.subTest(offset=offset):
                context = RouteContext(
                    store=self.store,
                    actor='agent',
                    query={'status': 'active', 'offset': str(offset)},
                    read_body=dict,
                    has_body=lambda: False,
                )
                body = list_tasks(context).data
                self.assertEqual(body['total'], ACTIVE_COUNT + 1)
                self.assertEqual(body['next_offset'], expected_next)


if __name__ == '__main__':
    unittest.main()
