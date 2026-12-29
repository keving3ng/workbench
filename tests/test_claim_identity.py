import http.client
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

from workbench import mcp
from workbench.claim_cache import ClaimCache, cache_path_for
from workbench.claim_keeper import ClaimKeeper, Held
from workbench.store import Problem, Store

EXPIRED = 1.0


class ClaimIdentityBench72(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = Store(Path(self.directory.name) / 'workbench.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.ticket = self.store.create_task({'project_id': 'app', 'title': 'Ship', 'status': 'ready'}, 'human')

    def claim(self, agent: str = 'agent-a') -> dict:
        return self.store.claim({}, agent, self.ticket['id'])

    def expire_lease(self) -> None:
        with self.store.transaction() as db:
            db.execute('UPDATE tasks SET claim_until=? WHERE id=?', (EXPIRED, self.ticket['id']))

    def code_of(self, operation: Callable[[], object]) -> str | None:
        with self.assertRaises(Problem) as raised:
            operation()
        self.assertEqual(raised.exception.status, 409)
        return raised.exception.code

    def event_kinds(self) -> list[str]:
        return [event['kind'] for event in self.store.detail(self.ticket['id'])['events']]

    def test_owner_mismatch_code_names_owner(self) -> None:
        claimed = self.claim()
        with self.assertRaises(Problem) as raised:
            self.store.claim({}, 'agent-b', self.ticket['id'], claimed['claim_token'], 'heartbeat')
        self.assertEqual(raised.exception.code, 'owner_mismatch')
        self.assertEqual(raised.exception.details['claim_owner'], 'agent-a')
        self.assertIn('agent-a', raised.exception.message)

    def test_token_mismatch_code(self) -> None:
        self.claim()
        code = self.code_of(lambda: self.store.claim({}, 'agent-a', self.ticket['id'], 'wrong-token', 'heartbeat'))
        self.assertEqual(code, 'token_mismatch')

    def test_bench_294_lost_token_on_active_claim_points_to_the_lease_end(self) -> None:
        self.claim()
        with self.assertRaises(Problem) as mismatch:
            self.store.claim({}, 'agent-a', self.ticket['id'], 'lost-token', 'heartbeat')
        with self.assertRaises(Problem) as again:
            self.claim('agent-a')
        self.assertEqual((again.exception.status, again.exception.code), (409, 'claim_active'))
        self.assertEqual(again.exception.details['claim_until'], mismatch.exception.details['claim_until'])
        self.assertEqual(again.exception.details['next_action'], mismatch.exception.details['next_action'])
        self.expire_lease()
        resumed = self.claim('agent-a')
        self.store.claim({}, 'agent-a', self.ticket['id'], resumed['claim_token'], 'heartbeat')

    def test_bench_294_claim_calls_on_own_done_task_say_the_claim_ended(self) -> None:
        claimed = self.claim()
        current = self.store.detail(self.ticket['id'])
        self.store.update_task(
            self.ticket['id'], {'status': 'done', 'result': 'ok', 'version': current['version']}, 'agent-a',
            claimed['claim_token'], )
        for action in ('heartbeat', 'release'):
            with self.subTest(action=action), self.assertRaises(Problem) as raised:
                self.store.claim({}, 'agent-a', self.ticket['id'], claimed['claim_token'], action)
            self.assertEqual(raised.exception.code, 'not_claimed')
            self.assertEqual(raised.exception.details['task_status'], 'done')

    def test_not_claimed_code(self) -> None:
        code = self.code_of(lambda: self.store.claim({}, 'agent-a', self.ticket['id'], 'any', 'heartbeat'))
        self.assertEqual(code, 'not_claimed')

    def test_lease_expired_code_for_update(self) -> None:
        claimed = self.claim()
        self.expire_lease()
        current = self.store.detail(self.ticket['id'])
        code = self.code_of(lambda: self.store.guard_claim(
                self.store.connect(), self.ticket['id'], 'agent-a', claimed['claim_token'], True
            )
        )
        self.assertEqual(code, 'lease_expired')
        self.assertEqual(current['status'], 'in_progress')

    def test_heartbeat_resumes_own_expired_lease(self) -> None:
        claimed = self.claim()
        self.expire_lease()
        renewed = self.store.claim({}, 'agent-a', self.ticket['id'], claimed['claim_token'], 'heartbeat')
        self.assertEqual(renewed['claim_token'], claimed['claim_token'])
        self.assertGreater(renewed['claim_until'], time.time())
        self.assertIn('claim_resumed', self.event_kinds())

    def test_same_agent_reclaims_expired_task_without_reason(self) -> None:
        self.claim()
        self.expire_lease()
        resumed = self.claim('agent-a')
        self.assertEqual(resumed['claim_owner'], 'agent-a')
        self.assertIn('claim_resumed', self.event_kinds())
        self.assertNotIn('claim_recovered', self.event_kinds())

    def test_other_agent_still_needs_reason_to_recover(self) -> None:
        self.claim()
        self.expire_lease()
        with self.assertRaises(Problem) as raised:
            self.claim('agent-b')
        self.assertEqual(raised.exception.status, 400)
        recovered = self.store.claim({'reason': 'worker died'}, 'agent-b', self.ticket['id'])
        self.assertEqual(recovered['claim_owner'], 'agent-b')
        self.assertIn('claim_recovered', self.event_kinds())

    def test_transfer_moves_claim_and_reissues_token(self) -> None:
        claimed = self.claim('coordinator')
        moved = self.store.claim(
            {'to_owner': 'worker-1'}, 'coordinator', self.ticket['id'], claimed['claim_token'], 'transfer'
        )
        self.assertEqual(moved['claim_owner'], 'worker-1')
        self.assertNotEqual(moved['claim_token'], claimed['claim_token'])
        self.assertEqual(self.code_of(
                lambda: self.store.claim({}, 'coordinator', self.ticket['id'], claimed['claim_token'], 'heartbeat')
            ), 'owner_mismatch', )
        self.store.claim({}, 'worker-1', self.ticket['id'], moved['claim_token'], 'heartbeat')
        self.assertIn('claim_transferred', self.event_kinds())

    def test_transfer_to_human_is_refused(self) -> None:
        claimed = self.claim()
        with self.assertRaises(Problem) as raised:
            self.store.claim({'to_owner': 'Human'}, 'agent-a', self.ticket['id'], claimed['claim_token'], 'transfer')
        self.assertEqual(raised.exception.status, 400)


class AdapterTokenCacheBench72(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.cache_file = Path(self.directory.name) / 'claims' / 'agent.json'
        self.calls = []
        self.original_request = mcp.request
        self.original_cache = mcp.CLAIM_CACHE
        mcp.CLAIM_CACHE = ClaimCache(self.cache_file)
        mcp.request = self.fake_request

    def tearDown(self) -> None:
        mcp.request = self.original_request
        mcp.CLAIM_CACHE = self.original_cache
        self.directory.cleanup()

    def fake_request(self, method: str, path: str, data: dict | None = None, claim_token: str | None = None) -> dict:
        self.calls.append((method, path, claim_token))
        if path.endswith('/claim'):
            return {'id': 'APP-1', 'status': 'in_progress', 'claim_token': 'secret-1'}
        if path.endswith('/transfer'):
            return {'id': 'APP-1', 'status': 'in_progress', 'claim_token': 'secret-2'}
        return {'id': 'APP-1', 'status': 'in_progress'}

    def test_claim_token_is_cached_and_injected(self) -> None:
        mcp.call('claim', {'id': 'APP-1'})
        mcp.call('heartbeat', {'id': 'app-1'})
        self.assertEqual(self.calls[-1][2], 'secret-1')
        self.assertEqual(self.cache_file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(self.cache_file.read_text()), {'APP-1': 'secret-1'})
        mcp.call('heartbeat', {'id': 'APP-1', 'claim_token': 'explicit'})
        self.assertEqual(self.calls[-1][2], 'explicit')

    def test_bench_399_held_claims_are_renewed_until_idle_or_released_and_hoarding_is_refused(self) -> None:
        clock = [0.0]
        keeper = ClaimKeeper(self.fake_request, lambda: clock[0])
        with mock.patch.object(mcp, 'CLAIM_KEEPER', keeper):
            mcp.call('claim', {'id': 'APP-1', 'lease_seconds': 7200})
            keeper.renew_due()
            self.assertEqual(self.calls[-1], ('POST', '/api/tasks/APP-1/heartbeat', 'secret-1'))
            for end in (lambda: clock.__setitem__(0, 5 * 3600), lambda: mcp.call('release', {'id': 'APP-1'})):
                mcp.call('claim', {'id': 'APP-1'})
                end()
                sent = len(self.calls)
                keeper.renew_due()
                self.assertEqual(len(self.calls), sent, keeper.held)
            keeper.held = {f'APP-{number}': Held('t', 60, clock[0]) for number in range(2, 6)}
            keeper.request = mock.Mock(side_effect=http.client.IncompleteRead(b''))
            keeper.renew_due()
            with self.assertRaisesRegex(RuntimeError, 'nothing recorded'):
                mcp.call('claim', {'id': 'APP-9'})

    def test_cache_survives_adapter_restart(self) -> None:
        mcp.call('claim', {'id': 'APP-1'})
        mcp.CLAIM_CACHE = ClaimCache(self.cache_file)
        mcp.call('update_task', {'id': 'APP-1', 'version': 2, 'title': 'x'})
        self.assertEqual(self.calls[-1][2], 'secret-1')

    def test_bench_139_release_and_transfer_forget_token(self) -> None:
        mcp.call('claim', {'id': 'APP-1'})
        with mock.patch.dict(os.environ, {'HOME': self.directory.name}):
            os.environ.pop('WORKBENCH_CLAIM_CACHE', None)
            mcp.call('transfer_claim', {'id': 'APP-1', 'to_owner': 'worker-1'})
            self.assertEqual(ClaimCache(cache_path_for('worker-1')).get('APP-1'), 'secret-2')
        self.assertIsNone(mcp.CLAIM_CACHE.get('APP-1'))

    def test_leaving_in_progress_forgets_token(self) -> None:
        mcp.call('claim', {'id': 'APP-1'})
        mcp.request = lambda *args, **kwargs: {'id': 'APP-1', 'status': 'review'}
        mcp.call('update_task', {'id': 'APP-1', 'version': 2, 'status': 'review'})
        self.assertIsNone(mcp.CLAIM_CACHE.get('APP-1'))

    def test_stale_cached_token_is_dropped_and_call_retried(self) -> None:
        mcp.CLAIM_CACHE.remember('APP-1', 'lapsed')
        refusal = RuntimeError('HTTP 409: {"error": "this task is not claimed", "code": "not_claimed"}')
        mcp.request = mock.Mock(side_effect=[refusal, {'id': 'APP-1', 'status': 'done'}])
        result = mcp.call('update_task', {'id': 'APP-1', 'version': 4, 'status': 'done'})
        self.assertEqual(result['status'], 'done')
        self.assertEqual([sent.args[3:] for sent in mcp.request.call_args_list], [('lapsed',), (None,)])
        self.assertIsNone(mcp.CLAIM_CACHE.get('APP-1'))

    def test_explicit_stale_token_and_other_conflicts_are_not_retried(self) -> None:
        mcp.CLAIM_CACHE.remember('APP-1', 'live')
        for code, explicit in (('not_claimed', {'claim_token': 'mine'}), ('lease_expired', {})):
            refusal = RuntimeError(f'HTTP 409: {{"error": "x", "code": "{code}"}}')
            mcp.request = mock.Mock(side_effect=refusal)
            with self.subTest(code=code), self.assertRaises(RuntimeError):
                mcp.call('update_task', {'id': 'APP-1', 'version': 4, **explicit})
            self.assertEqual((mcp.request.call_count, mcp.CLAIM_CACHE.get('APP-1')), (1, 'live'))

    def test_default_identity_is_stable_across_processes(self) -> None:
        self.assertNotIn(str(__import__('os').getpid()), mcp.default_agent_name())


if __name__ == '__main__':
    unittest.main()


class HttpConflictBodyBench72(unittest.TestCase):
    def test_409_body_carries_code_and_owner(self) -> None:
        import test_http
        harness = test_http.HTTP('setUp')
        harness.setUp()
        try:
            harness.call('POST', '/api/projects', {'id': 'app', 'name': 'App'})
            _, _, task = harness.call('POST', '/api/tasks', {'project_id': 'app', 'title': 'x', 'status': 'ready'})
            harness.call('POST', '/api/tasks/' + task['id'] + '/claim', {})
            status, _, body = harness.call('POST', '/api/tasks/' + task['id'] + '/heartbeat', {}, auth=False,
                extra={'X-Agent': 'agent-two', 'X-Claim-Token': 'nope'}, )
            self.assertEqual(status, 409)
            self.assertEqual(body['code'], 'owner_mismatch')
            self.assertEqual(body['claim_owner'], 'agent-one')
        finally:
            harness.tearDown()


WB = Path(__file__).resolve().parents[1] / 'scripts' / 'wb.py'


class WbClaimCacheBench139(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.home = self.directory.name
        store = Store(Path(self.home) / 'workbench.db')
        store.save_project({'id': 'app', 'name': 'App'}, 'human')
        store.create_task({'project_id': 'app', 'title': 'Ship', 'status': 'ready'}, 'human')

    def wb(self, agent: str, *args: str) -> tuple[dict, str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith('WORKBENCH_')}
        env.update(HOME=self.home, WORKBENCH_AGENT=agent, WORKBENCH_DB=str(Path(self.home) / 'workbench.db'))
        done = subprocess.run([sys.executable, str(WB), *args], env=env, capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout), done.stdout

    def cached(self, agent: str) -> dict:
        with mock.patch.dict(os.environ, {'HOME': self.home}):
            os.environ.pop('WORKBENCH_CLAIM_CACHE', None)
            return ClaimCache(cache_path_for(agent)).tokens

    def test_claim_heartbeat_release_without_environment_token(self) -> None:
        _, printed = self.wb('agent-a', 'POST', '/api/tasks/APP-1/claim', '{}')
        token = self.cached('agent-a')['APP-1']
        self.assertNotIn(token, printed)
        heartbeat, printed = self.wb('agent-a', 'POST', '/api/tasks/APP-1/heartbeat', '{}')
        self.assertEqual(heartbeat['claim_owner'], 'agent-a')
        self.assertNotIn(token, printed)
        released, _ = self.wb('agent-a', 'POST', '/api/tasks/APP-1/release', '{"reason":"handing off"}')
        self.assertEqual(released['status'], 'ready')
        self.assertEqual(self.cached('agent-a'), {})

    def test_parent_takes_back_and_finishes_a_lane_claim(self) -> None:
        self.wb('claude-mac-sweep', 'POST', '/api/tasks/APP-1/claim', '{}')
        moved, _ = self.wb(
            'claude-mac', '--as', 'claude-mac-sweep', 'POST', '/api/tasks/APP-1/transfer', '{"to_owner":"claude-mac"}'
        )
        self.assertEqual((moved['claim_owner'], self.cached('claude-mac-sweep')), ('claude-mac', {}))
        update = json.dumps({'version': moved['version'], 'status': 'done', 'result': 'Shipped with evidence'})
        finished, _ = self.wb('claude-mac', 'PATCH', '/api/tasks/APP-1', update)
        self.assertEqual(finished['status'], 'done')
        self.assertEqual(self.cached('claude-mac'), {})
