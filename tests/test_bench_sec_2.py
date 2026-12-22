import tempfile
import unittest
from pathlib import Path

from workbench.store import Problem, Store

EXPIRED = 1.0
WAITING = {'check_after': 4102444800, 'reason': 'measuring', 'metric': 'count'}
BLOCKER = {'cause': 'user_input', 'reason': 'waiting', 'resolution': {'owner': 'user', 'action': 'answer'}}


class ExpiredClaimLeavesOnlyThroughRecovery(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = Store(Path(self.directory.name) / 'workbench.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        ticket = self.store.create_task({'project_id': 'app', 'title': 'Ship', 'status': 'ready'}, 'human')
        self.key = ticket['id']
        self.store.claim({}, 'agent-a', self.key)
        with self.store.transaction() as db:
            db.execute('UPDATE tasks SET claim_until=? WHERE id=?', (EXPIRED, self.key))

    def move(self, actor: str, change: dict) -> dict:
        version = self.store.detail(self.key)['version']
        return self.store.update_task(self.key, {'version': version, **change}, actor, '')

    def test_sec_2_other_agent_cannot_block_or_cancel_an_expired_claim(self) -> None:
        for change in (
            {'status': 'blocked', 'blocker': BLOCKER},
            {'status': 'cancelled'},
            {'status': 'needs_spec'},
            {'status': 'waiting_for_results', 'waiting': WAITING},
        ):
            with self.subTest(status=change['status']), self.assertRaises(Problem) as raised:
                self.move('agent-b', change)
            self.assertEqual(raised.exception.status, 409)
        self.assertEqual(self.store.detail(self.key)['claim_owner'], 'agent-a')

    def test_sec_2_requeue_of_an_expired_claim_stays_open(self) -> None:
        self.assertEqual(self.move('agent-b', {'status': 'ready'})['status'], 'ready')
