import json
import tempfile
import unittest
from pathlib import Path

from workbench.store import Problem, Store


class KevinHoldEnforcement(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def held(self, **data) -> dict:
        task = self.store.create_task({'project_id': 'app', 'title': 'Work', **data}, 'human')
        return self.store.place_kevin_hold({'task_id': task['id'], 'reason': 'Run stopped: no'}, 'bullpen')

    def update(self, task: dict, actor: str = 'worker', **data) -> dict:
        version = self.store.detail(task['id'])['version']
        return self.store.update_task(task['id'], {**data, 'version': version}, actor, '')

    def assert_held(self, task: dict) -> None:
        current = self.store.detail(task['id'])
        self.assertEqual((current['status'], bool(current['kevin_hold']), current['blocker']),
                         ('blocked', True, task['blocker']))

    def test_bench_309_no_agent_write_moves_or_rewrites_a_held_ticket(self) -> None:
        task = self.held()
        wait = {'cause': 'custom', 'reason': 'x', 'resolution': {'owner': 'agent', 'action': 'y'}}
        cancel = {'status': 'cancelled', 'cancellation': {'resolution': 'wont_do', 'reason': 'no'}}
        writes = {
            'ready': {'status': 'ready', 'blocker': None}, 'needs_spec': {'status': 'needs_spec'},
            'cancelled': cancel, 'done': {'status': 'done', 'result': 'did it'}, 'replaced blocker': {'blocker': wait},
            'cleared blocker': {'blocker': None},
        }
        for name, data in writes.items():
            with self.subTest(name), self.assertRaises(Problem) as refused:
                self.update(task, **data)
            self.assertIn(refused.exception.status, (400, 403, 409), name)
            self.assert_held(task)
        with self.assertRaises(Problem):
            self.store.claim({'reason': 'resume'}, 'worker', task['id'])
        forged = {**task['blocker'], 'kevin_hold': True}
        with self.assertRaises(Problem):
            self.update(task, blocker=forged)
        self.update(task, title='Renamed', kevin_hold=None)
        self.assert_held(task)

    def test_bench_309_a_lift_from_a_stale_read_is_refused_even_on_a_ticket_never_held(self) -> None:
        task = self.store.create_task({'project_id': 'app', 'title': 'Work'}, 'human')
        for stale in (self.held(), task):
            with self.subTest(stale['id']), self.assertRaises(Problem) as refused:
                self.store.lift_kevin_hold({'task_id': stale['id'], 'version': stale['version'] - 1}, 'bullpen')
            self.assertEqual(refused.exception.status, 409)

    def test_bench_309_sweeps_leave_a_held_ticket_alone(self) -> None:
        prerequisite = self.store.create_task({'project_id': 'app', 'title': 'First'}, 'human')
        task = self.held(depends_on=[prerequisite['id']])
        self.update(prerequisite, 'human', status='done', result='done')
        self.assert_held(task)
        self.store.save_project({'id': 'app', 'name': 'App', 'status': 'paused', 'status_reason': 'rest'}, 'human')
        self.assert_held(task)

    def test_bench_309_kevin_lifts_a_hold_by_moving_the_ticket(self) -> None:
        moved = self.held()
        self.update(moved, 'human', status='ready')
        done = self.held()
        self.store.complete_user_action(
            done['id'], {'version': done['version']}, 'human', human=True)
        for task in (moved, done):
            current = self.store.detail(task['id'])
            self.assertEqual((current['status'], current['kevin_hold']), ('ready', None))

    def test_bench_309_block_expiry_and_a_document_change_request_leave_a_hold_alone(self) -> None:
        task = self.held()
        wait = {'cause': 'custom', 'reason': 'x', 'check_after': 1, 'resolution': {'owner': 'agent', 'action': 'y'}}
        with self.store.transaction() as db:
            db.execute('UPDATE tasks SET blocker=? WHERE id=?', (json.dumps(wait), task['id']))
        self.assertEqual(self.store.expire_blocks(), [])
        with self.store.transaction() as db:
            self.store.move_task_with_document(db, self.store.task(db, task['id']), {}, 'request_changes', 'human')
        current = self.store.detail(task['id'])
        self.assertEqual((current['status'], bool(current['kevin_hold'])), ('blocked', True))
