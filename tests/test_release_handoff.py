"""BENCH-78: release can park work as blocked; coordinators annotate claimed tickets without tokens."""
import tempfile
import unittest
from pathlib import Path

from workbench.store import Problem, Store

BLOCKER = {
    'cause': 'user_input',
    'reason': 'Needs Kevin to pick a design',
    'resolution': {'owner': 'user', 'action': 'Choose option A or B'},
}


class ReleaseHandoff(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'handoff.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.ticket = self.store.create_task({'project_id': 'app', 'title': 'Ship', 'status': 'ready'}, 'human')
        self.claim = self.store.claim({}, 'worker', self.ticket['id'])

    def tearDown(self) -> None:
        self.directory.cleanup()

    def release(self, **data) -> dict:
        return self.store.claim(data, 'worker', self.ticket['id'], self.claim['claim_token'], 'release')

    def test_default_release_returns_to_ready(self) -> None:
        self.assertEqual(self.release()['status'], 'ready')

    def test_release_to_blocked_keeps_it_out_of_the_queue(self) -> None:
        released = self.release(to_status='blocked', blocker=BLOCKER)
        self.assertEqual(released['status'], 'blocked')
        self.assertEqual(released['blocker']['cause'], 'user_input')
        self.assertIsNone(released['claim_owner'])
        with self.assertRaises(Problem):
            self.store.claim({'project_id': 'app'}, 'other')

    def test_release_to_blocked_requires_blocker(self) -> None:
        with self.assertRaises(Problem) as raised:
            self.release(to_status='blocked')
        self.assertIn('blocker', raised.exception.message)

    def test_invalid_to_status_lists_choices(self) -> None:
        with self.assertRaises(Problem) as raised:
            self.release(to_status='review')
        self.assertIn('ready, blocked', raised.exception.message)

    def test_coordinator_can_comment_on_claimed_ticket(self) -> None:
        event = self.store.comment(self.ticket['id'], {'body': 'Dispatch note from coordinator'}, 'coordinator')
        self.assertEqual(event['actor'], 'coordinator')

    def test_expired_claim_can_be_requeued_without_token(self) -> None:
        with self.store.transaction() as db:
            db.execute('UPDATE tasks SET claim_until=1 WHERE id=?', (self.ticket['id'],))
        current = self.store.detail(self.ticket['id'])
        requeued = self.store.update_task(
            self.ticket['id'], {'version': current['version'], 'status': 'ready'}, 'coordinator', ''
        )
        self.assertEqual(requeued['status'], 'ready')


if __name__ == '__main__':
    unittest.main()
