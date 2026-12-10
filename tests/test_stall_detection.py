"""BENCH-79: a lease kept alive by heartbeats without progress is surfaced as no_progress."""
import tempfile
import time
import unittest
from pathlib import Path

from workbench.store import NO_PROGRESS_SECONDS, Problem, Store
from workbench.waiting import wait_for_work

LONG_AGO = time.time() - NO_PROGRESS_SECONDS - 600


class StallDetection(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'stall.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.ticket = self.store.create_task(
            {'project_id': 'app', 'title': 'Ship', 'status': 'ready', 'priority': 2}, 'human'
        )
        self.claim = self.store.claim({'lease_seconds': 7200}, 'worker', self.ticket['id'])

    def tearDown(self) -> None:
        self.directory.cleanup()

    def age_progress(self) -> None:
        with self.store.transaction() as db:
            db.execute('UPDATE events SET created_at=? WHERE task_id=?', (LONG_AGO, self.ticket['id']))

    def heartbeat(self) -> None:
        self.store.claim({'lease_seconds': 7200}, 'worker', self.ticket['id'], self.claim['claim_token'], 'heartbeat')

    def interrupted(self) -> dict:
        return {item['id']: item for item in self.store.interrupted_tasks({'project_id': 'app'})['items']}

    def test_heartbeats_without_progress_are_surfaced(self) -> None:
        self.age_progress()
        self.heartbeat()
        item = self.interrupted()[self.ticket['id']]
        self.assertEqual(item['interruption_reason'], 'no_progress')
        self.assertLess(item['last_progress_at'], time.time() - NO_PROGRESS_SECONDS)

    def test_checkpoint_counts_as_progress(self) -> None:
        self.age_progress()
        self.store.checkpoint(
            self.ticket['id'], {'step': 'tests pass', 'last_commit_sha': 'abc'}, 'worker', self.claim['claim_token']
        )
        self.assertNotIn(self.ticket['id'], self.interrupted())

    def test_no_progress_claim_is_not_claimable_or_waking(self) -> None:
        self.age_progress()
        self.heartbeat()
        with self.assertRaises(Problem):
            self.store.claim({'project_id': 'app'}, 'other')
        result = wait_for_work(
            self.store, {'project_id': 'app', 'timeout_s': '0'}, clock=lambda: 0.0, sleep=lambda s: None
        )
        self.assertFalse(result['found'])


if __name__ == '__main__':
    unittest.main()
