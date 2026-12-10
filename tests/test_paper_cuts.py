"""BENCH-120: backend paper cuts from the 2026-12-10 audit."""
import tempfile
import threading
import unittest
from pathlib import Path

from workbench import mcp
from workbench.claim_cache import ClaimCache
from workbench.store import Problem, Store

SCHEDULE = {'project_id': 'app', 'title': 'Nightly', 'recurrence': {'kind': 'interval', 'minutes': 30}}


class PaperCuts(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.store = Store(self.root / 'cuts.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_claim_cache_writers_keep_each_others_tokens(self) -> None:
        """BENCH-120: two adapters sharing an agent name must not erase each other's tokens."""
        path = self.root / 'claims' / 'agent.json'
        first, second = ClaimCache(path), ClaimCache(path)
        first.remember('APP-1', 'token-one')
        second.remember('APP-2', 'token-two')
        reread = ClaimCache(path)
        self.assertEqual(reread.get('APP-1'), 'token-one')
        self.assertEqual(reread.get('APP-2'), 'token-two')
        second.forget('APP-2')
        self.assertEqual(ClaimCache(path).get('APP-1'), 'token-one')

    def test_claim_cache_concurrent_remember_loses_nothing(self) -> None:
        path = self.root / 'claims' / 'busy.json'
        caches = [ClaimCache(path) for _ in range(4)]
        threads = [
            threading.Thread(target=lambda c=c, n=n: [c.remember(f'APP-{n}-{i}', 't') for i in range(10)])
            for n, c in enumerate(caches)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(ClaimCache(path).tokens), 40)

    def test_trigger_with_changes_is_atomic(self) -> None:
        """BENCH-120: update_schedule trigger=true must not patch without triggering, or the reverse."""
        schedule = self.store.create_schedule(SCHEDULE, 'human')
        with self.assertRaises(Problem):
            self.store.trigger_schedule(schedule['id'], 'human', changes={'priority': 99})
        self.assertEqual(self.store.get_schedule(schedule['id'])['version'], schedule['version'])
        self.assertIsNone(self.store.get_schedule(schedule['id'])['last_task_id'])
        result = self.store.trigger_schedule(schedule['id'], 'human', changes={'title': 'Renamed'})
        self.assertEqual(result['schedule']['title'], 'Renamed')
        self.assertEqual(result['task']['title'], 'Renamed')

    def test_mcp_trigger_sends_one_request(self) -> None:
        calls = []
        original = mcp.request
        mcp.request = lambda method, path, data=None, token=None: calls.append((method, path, data)) or {}
        try:
            mcp.call('update_schedule', {'id': 'sched-1', 'title': 'Renamed', 'trigger': True})
        finally:
            mcp.request = original
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], 'POST')
        self.assertEqual(calls[0][2], {'title': 'Renamed'})

    def test_heartbeat_leaves_task_version_alone(self) -> None:
        """BENCH-120: a heartbeat renews the lease; it must not 409 a concurrent human edit."""
        ticket = self.store.create_task({'project_id': 'app', 'title': 'Work', 'status': 'ready'}, 'human')
        claim = self.store.claim({}, 'agent', ticket['id'])
        renewed = self.store.claim({}, 'agent', ticket['id'], claim['claim_token'], 'heartbeat')
        self.assertEqual(renewed['version'], claim['version'])
        self.assertGreaterEqual(renewed['claim_until'], claim['claim_until'])
        self.assertEqual(self.store.detail(ticket['id'])['version'], claim['version'])

    def test_done_tasks_without_completion_time_are_annotated_once(self) -> None:
        """BENCH-120: legacy done tasks with a null completed_at get one explanatory event, not a guessed date."""
        ticket = self.store.create_task({'project_id': 'app', 'title': 'Legacy', 'status': 'ready'}, 'human')
        with self.store.transaction() as db:
            db.execute("UPDATE tasks SET status='done',completed_at=NULL WHERE id=?", (ticket['id'],))
        for _ in range(2):
            detail = Store(self.root / 'cuts.db').detail(ticket['id'])
        kinds = [event['kind'] for event in detail['events']]
        self.assertEqual(kinds.count('completed_at_unknown'), 1)
        self.assertIsNone(detail['completed_at'])


if __name__ == '__main__':
    unittest.main()
