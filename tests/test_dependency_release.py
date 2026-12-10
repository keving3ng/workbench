"""BENCH-118: finished or cancelled dependencies release dependants; blocked needs a blocker."""
import tempfile
import unittest
from pathlib import Path

from workbench.store import Problem, Store


def blocker(cause: str, task_id: str = '') -> dict:
    return {
        'cause': cause,
        'reason': 'Waiting',
        'resolution': {
            'owner': 'dependency_owner' if cause == 'dependency' else 'user',
            'action': 'Wait',
            'task_id': task_id,
        },
    }


class DependencyRelease(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'deps.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.first = self.make('First')
        self.second = self.make('Second')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def make(self, title: str, **extra) -> dict:
        return self.store.create_task({'project_id': 'app', 'title': title, 'status': 'ready', **extra}, 'human')

    def waiting(self, cause: str, depends_on: list[str]) -> dict:
        return self.make('Waiting', status='blocked', blocker=blocker(cause), depends_on=depends_on)

    def finish(self, task: dict, status: str = 'done') -> dict:
        current = self.store.detail(task['id'])
        return self.store.update_task(
            task['id'],
            {
                'version': current['version'],
                'status': status,
                'result': 'Finished with evidence',
                'retroactive_reason': 'test',
            },
            'human',
            '',
        )

    def test_last_dependency_done_moves_dependency_blocked_task_to_ready(self) -> None:
        waiting = self.waiting('dependency', [self.first['id'], self.second['id']])
        self.finish(self.first)
        self.assertEqual(self.store.detail(waiting['id'])['status'], 'blocked')
        self.finish(self.second)
        released = self.store.detail(waiting['id'])
        self.assertEqual((released['status'], released['blocker']), ('ready', None))
        trigger = [e for e in released['events'] if e['kind'] == 'dependencies_released'][-1]
        self.assertIn(self.second['id'], trigger['body'])

    def test_user_input_block_stays_blocked_but_is_flagged(self) -> None:
        waiting = self.waiting('user_input', [self.first['id']])
        self.assertFalse(self.store.detail(waiting['id'])['dependencies_resolved'])
        self.finish(self.first)
        after = self.store.detail(waiting['id'])
        self.assertEqual(after['status'], 'blocked')
        self.assertTrue(after['dependencies_resolved'])
        self.assertEqual([t['id'] for t in self.store.ready_queue({})['dependencies_resolved']], [waiting['id']])

    def test_cancelled_dependency_counts_as_satisfied(self) -> None:
        dependant = self.make('Dependant', depends_on=[self.first['id']])
        self.assertEqual(self.store.detail(dependant['id'])['blocked_by'], [self.first['id']])
        cancelled = self.finish(self.first, 'cancelled')
        self.assertEqual(self.store.detail(dependant['id'])['blocked_by'], [])
        self.assertIn(dependant['id'], [t['id'] for t in self.store.ready_queue({})['items']])
        self.assertIn('warnings', cancelled)

    def test_blocked_without_blocker_is_refused(self) -> None:
        with self.assertRaises(Problem) as raised:
            self.make('Stuck', status='blocked')
        self.assertIn('blocker', raised.exception.message)
        with self.assertRaises(Problem):
            self.store.update_task(
                self.first['id'], {'version': self.first['version'], 'status': 'blocked'}, 'human', ''
            )


if __name__ == '__main__':
    unittest.main()
