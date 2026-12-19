import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from workbench.errors import Problem
from workbench.store import Store

DAY = 86400
WAIT = {'reason': 'Seven-day cache trial running', 'metric': 'cache hit rate on the dashboard',
        'closes_when': 'hit rate above 80%'}


class ResultsWaitBench198(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def ids(self, items: list[dict]) -> set[str]:
        return {item['id'] for item in items}

    def queues(self) -> dict[str, set[str]]:
        return {
            'blocked': self.ids(self.store.listing({'status': 'blocked'})),
            'ready': self.ids(self.store.ready_queue()['items']),
            'your_actions': self.ids(self.store.your_actions()['items']),
            'waiting': self.ids(self.store.listing({'status': 'waiting_for_results'})),
        }

    def agent_wait(self, days: float = 7) -> dict:
        task = self.store.create_task({'project_id': 'app', 'title': 'Cache trial'}, 'agent')
        claim = self.store.claim({}, 'worker', task['id'])
        return self.store.update_task(task['id'], {
            'version': claim['version'], 'status': 'waiting_for_results',
            'waiting': {**WAIT, 'check_after': time.time() + days * DAY}}, 'worker', claim['claim_token'])

    def human_wait(self) -> dict:
        task = self.store.create_task({'project_id': 'app', 'title': 'Battery soak', 'status': 'blocked', 'blocker': {
            'cause': 'verification', 'reason': 'Soak test', 'resolution': {'owner': 'user', 'action': 'Look later'}}},
            'agent')
        self.assertIn(task['id'], self.queues()['your_actions'])
        return self.store.update_task(task['id'], {
            'version': task['version'], 'status': 'waiting_for_results',
            'waiting': {**WAIT, 'check_after': time.time() + 3 * DAY}}, 'human', '')

    def test_bench_198_waiting_task_is_active_work_outside_the_blocked_ready_and_manual_queues(self) -> None:
        agent, human = self.agent_wait(), self.human_wait()
        self.assertEqual(agent['status'], 'waiting_for_results')
        self.assertEqual({k: agent['waiting'][k] for k in WAIT}, WAIT)
        self.assertEqual((agent['waiting']['owner'], agent['claim_owner']), ('worker', None))
        self.assertEqual((human['waiting']['owner'], human['blocker']), ('human', None))
        queues = self.queues()
        for name in ('blocked', 'ready', 'your_actions'):
            with self.subTest(queue=name):
                self.assertFalse(queues[name] & {agent['id'], human['id']})
        self.assertEqual(queues['waiting'], {agent['id'], human['id']})
        self.assertEqual(self.store.dashboard({})['wip']['counts']['waiting_for_results'], 2)
        edited = self.store.update_task(human['id'], {'version': human['version'], 'title': 'Battery soak v2'},
                                        'human', '')
        self.assertEqual(edited['waiting'], human['waiting'])
        plain = self.store.create_task({'project_id': 'app', 'title': 'Plain'}, 'agent')
        refused = {
            'no waiting': {'status': 'waiting_for_results'},
            'past check_after': {'status': 'waiting_for_results', 'waiting': {**WAIT, 'check_after': time.time() - 60}},
            'no metric': {'status': 'waiting_for_results', 'waiting': {'reason': 'x', 'check_after': time.time() + 60}},
            'waiting on another status': {'status': 'ready', 'waiting': {**WAIT, 'check_after': time.time() + 60}},
        }
        for name, change in refused.items():
            with self.subTest(refused=name), self.assertRaises(Problem) as caught:
                self.store.update_task(plain['id'], {'version': plain['version'], **change}, 'agent', '')
            self.assertEqual(caught.exception.status, 400)
        with self.assertRaises(Problem):
            self.store.create_task({'project_id': 'app', 'title': 'New', 'status': 'waiting_for_results',
                                    'waiting': {**WAIT, 'check_after': time.time() + 60}}, 'agent')

    def test_bench_198_at_check_after_a_wait_returns_to_its_owner_and_closes_with_a_result(self) -> None:
        agent, human = self.agent_wait(days=1), self.human_wait()
        self.assertEqual(self.store.return_due_results(time.time() + DAY / 2), [])
        swept = self.store.return_due_results(time.time() + 4 * DAY)
        self.assertEqual({(item['id'], item['to'], item['owner']) for item in swept},
                         {(agent['id'], 'ready', 'worker'), (human['id'], 'blocked', 'human')})
        queues = self.queues()
        self.assertIn(agent['id'], queues['ready'])
        self.assertIn(human['id'], queues['your_actions'])
        self.assertFalse(queues['waiting'])
        returned = self.store.detail(agent['id'])
        self.assertIn('results_due', [event['kind'] for event in returned['events']])
        self.assertEqual(returned['waiting']['metric'], WAIT['metric'])
        self.assertIn(WAIT['metric'], self.store.detail(human['id'])['blocker']['resolution']['action'])
        self.assertEqual(self.store.return_due_results(time.time() + 9 * DAY), [])
        claim = self.store.claim({}, 'worker', agent['id'])
        done = self.store.update_task(agent['id'], {'version': claim['version'], 'status': 'done',
                                                    'result': 'Hit rate 86%: keep the cache.'},
                                      'worker', claim['claim_token'])
        self.assertEqual((done['status'], done['waiting']), ('done', None))

    def test_bench_198_migration_adds_the_waiting_column(self) -> None:
        task = self.store.create_task({'project_id': 'app', 'title': 'Old'}, 'agent')
        with sqlite3.connect(self.store.path) as db:
            db.execute('ALTER TABLE tasks DROP COLUMN waiting')
        migrated = Store(self.store.path)
        self.assertIsNone(migrated.detail(task['id'])['waiting'])
        self.assertEqual(self.ids(migrated.listing({'status': 'ready'})), {task['id']})


if __name__ == '__main__':
    unittest.main()
