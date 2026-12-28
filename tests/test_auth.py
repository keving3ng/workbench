import contextlib
import http.server
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

import test_http

from workbench import client, mcp
from workbench.auth import (
    LOGIN_GATE,
    AuthSettings,
    AuthStore,
    hash_password,
    settings_from_environment,
    with_default_grant,
)
from workbench.server import ScheduleTicker
from workbench.store import Store

DECIDE = {'review_reason': 'decision', 'reason': 'Merge it?'}

BROWSER = test_http.BROWSER
PASSWORD = 'correct horse battery staple'
TEST_ITERATIONS = 1000


class RequestCoverageBench212(unittest.TestCase):
    tearDown = test_http.HTTP.tearDown
    call = test_http.HTTP.call
    setUp = test_http.HTTP.setUp

    def test_bench_212_coverage_counts_every_api_request_and_reads_take_no_write_lock(self) -> None:
        token = AuthStore(self.server.store).mint_token({'agent': 'codex', 'label': 'test'}, 'test')
        bearer = {'Authorization': 'Bearer ' + token['token']}
        for path, *rest in (('/app.js', False), ('/api/projects',), ('/api/projects', False, bearer)):
            self.call('GET', path, None, *rest)
        self.call('POST', '/api/projects', {'id': 'tst', 'name': 'Test'}, auth=False, extra=bearer)
        other = AuthStore(Store(self.server.store.path))
        self.assertEqual(other.auth_coverage_daily(), [])
        ScheduleTicker(self.server.store).tick()
        self.assertEqual([(r['authenticated'], r['unauthenticated']) for r in other.auth_coverage_daily()], [(2, 1)])
        status, _, rows = self.call('GET', '/api/okr/auth-coverage', auth=False, extra=bearer)
        day = time.strftime('%Y-%m-%d', time.gmtime())
        self.assertEqual(rows, [{'day': day, 'authenticated': 3, 'unauthenticated': 1, 'coverage_pct': 75.0}], status)


class CredentialsBench85(unittest.TestCase):
    tearDown = test_http.HTTP.tearDown
    call = test_http.HTTP.call

    def setUp(self) -> None:
        test_http.HTTP.setUp(self)
        LOGIN_GATE.failure_delay = 0
        LOGIN_GATE.failures.clear()
        LOGIN_GATE.overflow.clear()
        LOGIN_GATE.known_failures.clear()
        self.use_mode('off')
        status, _, _ = self.call('POST', '/api/projects', {'id': 'tst', 'name': 'Test'})
        self.assertEqual(status, 201)

    def use_mode(self, mode: str, login: bool = True) -> None:
        password_hash = hash_password(PASSWORD, iterations=TEST_ITERATIONS) if login else ''
        self.server.auth_settings = AuthSettings(mode=mode, password_hash=password_hash)

    def mint(self, agent: str, scope: str = 'exact') -> dict:
        return AuthStore(self.server.store).mint_token({'agent': agent, 'scope': scope, 'label': 'test'}, 'test')

    def bearer(self, token: str, agent: str | None = None) -> dict:
        headers = {'Authorization': 'Bearer ' + token['token']}
        if agent is not None:
            headers['X-Agent'] = agent
        return headers

    def create(self, headers: dict, auth: bool = False, title: str = 't') -> tuple:
        return self.call('POST', '/api/tasks', {'project_id': 'tst', 'title': title}, auth=auth, extra=headers)

    def login(self) -> dict:
        status, head, body = self.call('POST', '/api/auth/login', {'password': PASSWORD}, auth=False)
        self.assertEqual(status, 200, body)
        cookie = next(
            line.split(':', 1)[1].strip() for line in head.split('\r\n') if line.lower().startswith('set-cookie:'))
        self.assertIn('HttpOnly', cookie)
        self.assertIn('SameSite=Strict', cookie)
        return {'Cookie': cookie.split(';', 1)[0]}

    def test_bench_96_other_origin_browser_writes_and_upgrades_are_refused(self) -> None:
        agent = {'X-Agent': 'claude-mac'}
        writes = [('/api/auth/login', {'password': PASSWORD}, {}), ('/api/auth/logout', None, {}),
                  ('/api/tasks', {'project_id': 'tst', 'title': 't'}, agent)]
        for origin in ('https://x.protos.example.test', 'https://example.test', 'http://localhost:9000', 'null'):
            for path, body, extra in writes:
                with self.subTest(origin=origin, path=path):
                    status, head, error = self.call('POST', path, body, auth=False, extra={**extra, 'Origin': origin})
                    self.assertEqual((status, error['code']), (403, 'cross_origin'))
                    self.assertNotIn('Set-Cookie', head)
            with self.subTest(origin=origin, path='upgrade'):
                self.assertEqual(
                    self.call('GET', '/api/tasks', extra={'Upgrade': 'websocket', 'Origin': origin})[0], 403)
        for method in ('GET', 'OPTIONS'):
            head = self.call(method, '/api/projects', extra={'Origin': 'https://x.protos.example.test'})[1]
            self.assertNotIn('access-control-', head.lower())

    def test_own_origin_and_originless_writes_are_allowed(self) -> None:
        cases = [('localhost', None), ('localhost', 'http://localhost'),
                 ('workbench.example.test', 'https://workbench.example.test'),
                 ('workbench.example.test:443', 'https://Workbench.example.test'),
                 ('127.0.0.1:8402', 'http://127.0.0.1:8402'), ('[::1]:8402', 'http://[::1]:8402')]
        for host, origin in cases:
            with self.subTest(host=host, origin=origin):
                headers = {'X-Agent': 'claude-mac', 'Host': host, **({'Origin': origin} if origin else {})}
                self.assertEqual(self.create(headers)[0], 201)

    def test_bench_96_secure_login_cookie_is_host_only_and_prefixed(self) -> None:
        self.server.auth_settings = AuthSettings(
            mode='enforce', password_hash=self.server.auth_settings.password_hash, cookie_secure=True)
        cookie = self.login()['Cookie']
        head = self.call('POST', '/api/auth/login', {'password': PASSWORD}, auth=False)[1]
        header = next(line for line in head.split('\r\n') if line.startswith('Set-Cookie:'))
        self.assertTrue(header.startswith('Set-Cookie: __Host-wb_session='), header)
        self.assertIn('; Path=/;', header)
        self.assertIn('; Secure', header)
        self.assertNotIn('Domain', header)
        self.assertEqual(self.create({**BROWSER, 'Cookie': cookie})[0], 201)
        self.assertEqual(self.create({**BROWSER, 'Cookie': cookie.removeprefix('__Host-')})[0], 401)

    def test_spoofed_trusted_agent_is_never_authenticated(self) -> None:
        for mode in ('off', 'warn'):
            self.use_mode(mode)
            for name in ('claude-mac', 'agent-a-audit', 'agent-b'):
                status, _, task = self.create({'X-Agent': name})
                self.assertEqual((status, task['created_by']), (201, name))
                self.assertFalse(task['created_by_authenticated'])
                detail = self.call('GET', '/api/tasks/' + task['id'])[2]
                self.assertIs(detail['created_by_authenticated'], False)

    def test_bench_277_browser_headers_alone_never_act_as_kevin_in_any_mode(self) -> None:
        status, _, task = self.create(BROWSER)
        self.assertEqual((status, task['created_by']), (201, 'signed-out'))
        self.assertFalse(task['created_by_authenticated'])
        self.use_mode('enforce')
        status, _, body = self.create(BROWSER)
        self.assertEqual((status, body['code']), (401, 'login_required'))
        store = self.server.store
        ticket = {'project_id': 'tst', 'title': 't'}
        steps = {'cause': 'user_input', 'reason': 'DNS',
                 'resolution': {'owner': 'user', 'action': 'Do', 'user_action': '1. Go'}}
        blocked = store.create_task({**ticket, 'status': 'blocked', 'blocker': steps}, 'a')['id']
        held, reviewed, shipped = (store.create_task({**ticket, 'status': 'ready', 'labels': labels}, 'a')['id']
                                   for labels in (['security'], [], []))
        store.update_task(reviewed, {'version': 1, 'status': 'review', **DECIDE, 'result': 'Evidence'}, 'a', '')
        doc = store.save_document({'project_id': 'tst', 'kind': 'proposal', 'title': 'd', 'content': 'c'}, 'a')
        store.review_document(doc['id'], {'version': 1, 'revision': 1, 'action': 'submit'}, 'a')
        milestone = store.save_milestone({'project_id': 'tst', 'title': 'm', 'dispatch_hold': True}, 'a')['id']
        major = {'project_id': 'tst', 'title': 'big', 'work_category': 'factory', 'major_initiative': True}
        receipt = {'commit_sha': 'abc1234', 'branch': 'main', 'health_status': 'healthy'}
        requests = [('POST', f'/api/tasks/{blocked}/user-action-done', {'version': 1}, 403),
            ('POST', f'/api/tasks/{reviewed}/review', {'version': 2, 'action': 'approve'}, 403),
            ('POST', f'/api/tasks/{shipped}/delivery', receipt, 409),
            ('POST', f"/api/documents/{doc['id']}/reviews", {'version': 2, 'revision': 1, 'action': 'approve'}, 403),
            ('POST', '/api/milestones', major, 403),
            ('PATCH', f'/api/milestones/{milestone}', {'version': 1, 'dispatch_hold': False}, 403),
            ('PATCH', f'/api/tasks/{held}', {'version': 1, 'status': 'done', 'result': 'Shipped'}, 403)]
        for mode in ('off', 'warn', 'enforce', 'signed in'):
            self.use_mode('warn' if mode == 'signed in' else mode)
            extra = {**BROWSER, **self.login()} if mode == 'signed in' else BROWSER
            expected = {'enforce': (401,), 'signed in': (200, 201)}.get(mode)
            for method, path, body, refused in requests:
                with self.subTest(mode=mode, path=path):
                    status, _, answer = self.call(method, path, body, auth=False, extra=extra)
                    self.assertIn(status, expected or (refused,), answer)

    def test_enforce_rejects_every_unauthenticated_write_and_keeps_reads_open(self) -> None:
        self.use_mode('enforce')
        status, _, body = self.create({'X-Agent': 'claude-mac'})
        self.assertEqual((status, body['code']), (401, 'token_required'))
        status, _, body = self.create({'X-Agent': 'claude-mac', 'Authorization': 'Bearer wbt_forged'})
        self.assertEqual((status, body['code']), (401, 'invalid_token'))
        self.assertEqual(self.call('GET', '/api/tasks', auth=False)[0], 200)
        self.assertEqual(self.call('GET', '/api/projects', extra={'Authorization': 'Bearer legacy-key'})[0], 200)

    def test_token_sets_actor_and_authenticated_flag(self) -> None:
        token = self.mint('claude-mac')
        for mode in ('off', 'warn', 'enforce'):
            self.use_mode(mode)
            status, _, task = self.create(self.bearer(token, 'claude-mac'))
            self.assertEqual(status, 201, mode)
            self.assertEqual(task['created_by'], 'claude-mac')
            self.assertTrue(task['created_by_authenticated'])
            status, _, task = self.create(self.bearer(token))
            self.assertEqual((status, task['created_by']), (201, 'claude-mac'))
            self.assertTrue(self.call('GET', '/api/tasks/' + task['id'])[2]['created_by_authenticated'])
        self.use_mode('off')
        signed_in, unsigned = self.bearer(token, 'claude-mac'), {'X-Agent': 'claude-mac'}
        for headers, expected in ((signed_in, True), (unsigned, False)):
            claims = ('/api/tasks/{}/claim', '/api/claim-next', '/api/tasks/next')
            for path, body in zip(claims, ({}, {'project_id': 'tst'}, {'project_id': 'tst'}), strict=True):
                with self.subTest(path=path, signed_in=expected):
                    task_id = self.create(signed_in)[2]['id']
                    claimed = self.call('POST', path.format(task_id), body, auth=False, extra=headers)[2]
                    claimed = claimed.get('next_task', claimed)
                    renew, held = f"/api/tasks/{claimed['id']}/heartbeat", {'X-Claim-Token': claimed['claim_token']}
                    self.call('POST', renew, {}, auth=False, extra={**headers, **held})
                    read = self.call('GET', '/api/tasks/' + claimed['id'])[2]
                    self.assertIs(read['claim_owner_authenticated'], expected)
                    beats = [self.call('POST', renew, {}, auth=False, extra={**renewer, **held})[0]
                             for renewer in (unsigned, signed_in)]
                    renewed = self.call('GET', '/api/tasks/' + claimed['id'])[2]
                    self.assertEqual([*beats, renewed['claim_owner_authenticated']], [200, 200, False], 'BULLPEN-341')
                    released = self.call(
                        'POST', f"/api/tasks/{claimed['id']}/release", {}, auth=False,
                        extra={**headers, 'X-Claim-Token': claimed['claim_token']})[2]
                    self.assertIs(released['claim_owner_authenticated'], False)
                    self.call('PATCH', '/api/tasks/' + claimed['id'],
                              {'version': released['version'], 'status': 'cancelled'}, auth=False, extra=signed_in)

    def run_wb(self, home: str, credential: str, argv: list[str]) -> tuple[str, str]:
        def forward(req: object, _timeout: float) -> io.BytesIO:
            headers = {k.title(): v for k, v in req.header_items() if k.lower() in ('x-agent', 'authorization')}
            body = json.loads(req.data) if req.data else None
            _, _, reply = self.call(req.get_method(), req.selector, body, auth=False, extra=headers)
            return io.BytesIO(json.dumps(reply).encode())

        (Path(home) / 'token').write_text(credential)
        environment = {'WORKBENCH_URL': 'http://localhost', 'WORKBENCH_AGENT': 'claude-mac',
                       'WORKBENCH_TOKEN_FILE': str(Path(home) / 'token'),
                       'WORKBENCH_CLAIM_CACHE': str(Path(home) / 'claims.json')}
        out, err = io.StringIO(), io.StringIO()
        with (mock.patch.dict(os.environ, environment, clear=True),
              mock.patch.object(client, 'open_api', forward), mock.patch.object(sys, 'argv', ['wb.py', *argv]),
              contextlib.redirect_stdout(out), contextlib.redirect_stderr(err)):
            client.main()
        return out.getvalue(), err.getvalue()

    def test_bench_161_wb_warns_on_stderr_only_when_a_create_comes_back_unauthenticated(self) -> None:
        token = self.mint('claude-mac')['token']
        create = ['POST', '/api/tasks', json.dumps({'project_id': 'tst', 'title': 't'})]
        cases = (('unauthenticated create', '', create, False), ('authenticated create', token, create, True),
                 ('read of an unauthenticated ticket', '', ['GET', '/api/tasks/TST-1'], False))
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        for label, credential, argv, authenticated in cases:
            warns = label == 'unauthenticated create'
            with self.subTest(label):
                out, err = self.run_wb(directory.name, credential, argv)
                printed = json.loads(out)
                self.assertEqual(bool(err), warns, err)
                self.assertEqual(printed['created_by_authenticated'], authenticated)
                if warns:
                    self.assertEqual(err.count('\n'), 1)
                    self.assertIn(f"{printed['id']} filed under the unauthenticated name 'claude-mac'", err)

    def test_token_with_mismatching_x_agent_is_rejected(self) -> None:
        token = self.mint('agent-a-leon')
        for mode in ('off', 'warn', 'enforce'):
            self.use_mode(mode)
            status, _, body = self.create(self.bearer(token, 'claude-mac'))
            self.assertEqual(status, 403, mode)
            self.assertEqual(body['code'], 'agent_mismatch')

    def test_prefix_token_covers_only_its_namespace(self) -> None:
        token = self.mint('agent-a', scope='prefix')
        for name in ('agent-a', 'agent-a-leon', 'agent-a-coord-proj-3'):
            status, _, task = self.create(self.bearer(token, name))
            self.assertEqual(status, 201, name)
            self.assertEqual(task['created_by'], name)
            self.assertTrue(task['created_by_authenticated'])
        for name in ('agent-ax', 'claude-mac', 'human'):
            status, _, _ = self.create(self.bearer(token, name))
            self.assertIn(status, (400, 403), name)
        exact = self.mint('claude-mac')
        self.assertEqual(self.create(self.bearer(exact, 'claude-mac-2'))[0], 403)

    def test_revoked_or_unknown_token_counts_as_no_credential_until_enforced(self) -> None:
        token = self.mint('claude-mac')
        AuthStore(self.server.store).revoke_token(token['id'], 'test')
        status, _, task = self.create(self.bearer(token, 'claude-mac'))
        self.assertEqual(status, 201)
        self.assertFalse(task['created_by_authenticated'])
        legacy = self.create({'X-Agent': 'agent-b', 'Authorization': 'Bearer legacy-access-key-value'})
        self.assertEqual(legacy[0], 201)
        self.assertFalse(legacy[2]['created_by_authenticated'])
        self.use_mode('enforce')
        status, _, body = self.create(self.bearer(token, 'claude-mac'))
        self.assertEqual((status, body['code']), (401, 'invalid_token'))

    def test_tokens_cannot_be_issued_for_human(self) -> None:
        with self.assertRaises(Exception):
            self.mint('human')

    def test_batch_create_records_authentication(self) -> None:
        token = self.mint('claude-mac')
        body = {'project_id': 'tst', 'tasks': [{'title': 'a'}, {'title': 'b'}]}
        status, _, result = self.call(
            'POST', '/api/tasks/batch', body, auth=False, extra=self.bearer(token, 'claude-mac'))
        self.assertEqual(status, 201, result)
        for item in result['items'] if 'items' in result else result['tasks']:
            detail = self.call('GET', '/api/tasks/' + item['id'])[2]
            self.assertTrue(detail['created_by_authenticated'])
        status, _, result = self.call('POST', '/api/tasks/batch', body, extra={})
        self.assertEqual(status, 201)
        for item in result['items'] if 'items' in result else result['tasks']:
            self.assertFalse(self.call('GET', '/api/tasks/' + item['id'])[2]['created_by_authenticated'])

    def test_warn_mode_records_unauthenticated_writes_only(self) -> None:
        self.use_mode('warn')
        token = self.mint('claude-mac')
        self.create({'X-Agent': 'codex-mac'})
        self.create({'X-Agent': 'codex-mac'})
        self.create(self.bearer(token, 'claude-mac'))
        task = self.create({'X-Agent': 'codex-mac'})[2]
        self.call(
            'POST', '/api/tasks/' + task['id'] + '/comments', {'body': 'hi'}, auth=False, extra={'X-Agent': 'codex-mac'}
        )
        rows = {(r['actor'], r['method'], r['route']): r['count']
            for r in AuthStore(self.server.store).unauthenticated_writes()}
        self.assertEqual(
            rows, {('codex-mac', 'POST', '/api/tasks'): 3, ('codex-mac', 'POST', '/api/tasks/{id}/comments'): 1})

    def test_unauthenticated_write_table_is_capped(self) -> None:
        auth = AuthStore(self.server.store)
        with mock.patch('workbench.auth.UNAUTHENTICATED_WRITE_ROWS_LIMIT', 2):
            auth.record_unauthenticated_write('a', 'POST', '/api/tasks')
            auth.record_unauthenticated_write('b', 'POST', '/api/' + 'x' * 500)
            auth.record_unauthenticated_write('c', 'POST', '/api/tasks')
            auth.record_unauthenticated_write('a', 'POST', '/api/tasks')
        rows = {r['actor']: r for r in auth.unauthenticated_writes()}
        self.assertEqual(sorted(rows), ['a', 'b'])
        self.assertEqual(rows['a']['count'], 2)
        self.assertEqual(len(rows['b']['route']), 120)

    def test_off_mode_records_nothing(self) -> None:
        self.create({'X-Agent': 'codex-mac'})
        self.assertEqual(AuthStore(self.server.store).unauthenticated_writes(), [])

    def test_login_session_authenticates_human_and_logout_ends_it(self) -> None:
        self.use_mode('enforce')
        session = self.login()
        status, _, task = self.create({**BROWSER, **session})
        self.assertEqual((status, task['created_by']), (201, 'human'))
        self.assertTrue(task['created_by_authenticated'])
        state = self.call('GET', '/api/auth/session', auth=False, extra=session)[2]
        self.assertEqual(state,
            {'actor': 'human', 'authenticated': True, 'signed_in': True, 'mode': 'enforce', 'login_configured': True},
        )
        self.assertEqual(self.create(session)[0], 403)
        self.call('POST', '/api/auth/logout', auth=False, extra=session)
        self.assertEqual(self.create({**BROWSER, **session})[0], 401)

    def test_wrong_passwords_never_lock_out_the_right_one(self) -> None:
        for _ in range(10):
            status, _, body = self.call('POST', '/api/auth/login', {'password': 'wrong password!'}, auth=False)
            self.assertEqual((status, body['code']), (401, 'login_failed'))
        self.assertEqual(self.call('POST', '/api/auth/login', {'password': 42}, auth=False)[0], 401)
        self.login()

    def test_failed_sign_in_waits_while_holding_the_gate(self) -> None:
        from workbench.auth import LoginGate
        gate = LoginGate(failure_delay=0.05)
        encoded = hash_password(PASSWORD, iterations=TEST_ITERATIONS)
        with mock.patch('workbench.auth.time.sleep') as sleep:
            self.assertFalse(gate.verify('wrong password!', encoded))
            self.assertTrue(gate.verify(PASSWORD, encoded))
        sleep.assert_called_once_with(0.05)

    def test_busy_gate_answers_429_instead_of_queueing_forever(self) -> None:
        from workbench.auth import LoginGate
        from workbench.store import Problem
        gate = LoginGate(failure_delay=0, queue_timeout=0.01)
        gate.lock.acquire()
        try:
            with self.assertRaises(Problem) as raised:
                gate.verify(PASSWORD, hash_password(PASSWORD, iterations=TEST_ITERATIONS))
            self.assertEqual(raised.exception.status, 429)
        finally:
            gate.lock.release()

    def test_bench_381_one_device_failing_does_not_block_another(self) -> None:
        from workbench.auth import LoginGate
        from workbench.store import Problem
        encoded = hash_password(PASSWORD, iterations=TEST_ITERATIONS)
        gate = LoginGate(failure_delay=1, queue_timeout=0.2)
        failing, release = threading.Event(), threading.Event()

        def held_delay(_: float) -> None:
            failing.set()
            release.wait(5)

        with mock.patch('workbench.auth.time.sleep', held_delay):
            attacker = threading.Thread(target=gate.verify, args=('wrong password!', encoded, '192.0.2.1'))
            attacker.start()
            self.assertTrue(failing.wait(5))
            self.assertTrue(gate.verify(PASSWORD, encoded, '192.0.2.2'))
            with self.assertRaises(Problem):
                gate.verify('wrong password!', encoded, '192.0.2.1')
            release.set()
            attacker.join()
        self.assertEqual(gate.lanes, {})

    def test_bench_381_only_the_proxy_says_which_address_is_signing_in(self) -> None:
        proxy, direct = ('127.0.0.1',), ('10.0.0.1',)
        cases = {
            'from the proxy': (proxy, '192.0.2.7', '192.0.2.7'),
            'from anyone else': (direct, '192.0.2.7', '127.0.0.1'),
            'a neighbour of an IPv6 proxy': (('2001:db8::5',), '192.0.2.7', '127.0.0.1'),
            'last of several values': (proxy, '198.51.100.9, 192.0.2.7', '192.0.2.7'),
            'last of several header lines': (proxy, '198.51.100.9\r\nX-Forwarded-For: 192.0.2.7', '192.0.2.7'),
            'not an address': (proxy, 'kevin', '127.0.0.1'),
            'one IPv6 network': (proxy, '2001:db8:1:2:aaaa::1', '2001:db8:1:2::/64'),
            'mapped IPv4': (proxy, '::ffff:192.0.2.7', '192.0.2.7'),
        }
        for name, (trusted, forwarded, expected) in cases.items():
            with self.subTest(name):
                self.server.auth_settings = AuthSettings(mode='off', trusted_proxies=trusted)
                info = self.call('GET', '/api/auth/info', auth=False, extra={'X-Forwarded-For': forwarded})[2]
                self.assertEqual(info['address_seen'], expected)

    def test_bench_381_only_a_named_proxy_is_trusted(self) -> None:
        for environ, expected in (({}, ()), ({'WORKBENCH_TRUSTED_PROXY': '10.0.0.2'}, ('10.0.0.2',))):
            self.assertEqual(settings_from_environment(environ).trusted_proxies, expected)

    def test_bench_381_many_addresses_share_a_cap_that_spares_a_device_kevin_has_used(self) -> None:
        from workbench.auth import LOGIN_FAILURE_CAP, LOGIN_FREE_FAILURES, LOGIN_OVERFLOW_CAP, LoginGate
        from workbench.store import Problem
        gate = LoginGate(failure_delay=0)
        encoded = hash_password(PASSWORD, iterations=TEST_ITERATIONS)
        checked = 0
        for attempt in range(3 * LOGIN_FAILURE_CAP):
            try:
                gate.verify('wrong password!', encoded, f'attacker-{attempt}')
                checked += 1
            except Problem as refusal:
                self.assertEqual(refusal.status, 429)
        self.assertEqual(checked, LOGIN_FAILURE_CAP + LOGIN_OVERFLOW_CAP)
        gate.queue_timeout = 0.2
        with gate.lock:
            for _ in range(LOGIN_FREE_FAILURES + 1):
                self.assertFalse(gate.verify('wrong password!', encoded, 'kevin', known=True))
            self.assertTrue(gate.verify(PASSWORD, encoded, 'kevin', known=True))
        gate.overflow.clear()
        self.assertFalse(gate.verify('wrong password!', encoded, 'new-device'))
        self.assertTrue(gate.verify(PASSWORD, encoded, 'new-device'))

    def test_bench_381_strangers_behind_the_proxy_cannot_block_a_device_that_signed_in(self) -> None:
        from workbench.auth import LOGIN_FAILURE_CAP, LOGIN_OVERFLOW_CAP
        self.server.auth_settings = AuthSettings(
            mode='off', password_hash=self.server.auth_settings.password_hash, trusted_proxies=('127.0.0.1',))

        def sign_in(address: str, password: str) -> int:
            return self.call('POST', '/api/auth/login', {'password': password}, auth=False,
                             extra={'X-Forwarded-For': address})[0]

        self.assertEqual(sign_in('192.0.2.7', PASSWORD), 200)
        for attempt in range(LOGIN_FAILURE_CAP + LOGIN_OVERFLOW_CAP):
            sign_in(f'198.51.100.{attempt}', 'wrong password!')
        self.assertEqual(sign_in('203.0.113.1', PASSWORD), 429)
        self.assertEqual(sign_in('192.0.2.7', PASSWORD), 200)
        self.server.auth_settings = AuthSettings(mode='off')
        with self.assertLogs('workbench.auth', 'WARNING'):
            self.call('GET', '/api/auth/info', auth=False, extra={'X-Forwarded-For': '192.0.2.7'})

    def test_bench_381_a_sign_in_is_remembered_for_that_device_only(self) -> None:
        with mock.patch.object(LOGIN_GATE, 'verify', wraps=LOGIN_GATE.verify) as verify:
            self.server.auth_settings = AuthSettings(
                mode='off', password_hash=self.server.auth_settings.password_hash, trusted_proxies=('127.0.0.1',))
            for forwarded in ('192.0.2.7', '192.0.2.7', '192.0.2.8'):
                self.call('POST', '/api/auth/login', {'password': PASSWORD}, auth=False,
                          extra={'X-Forwarded-For': forwarded})
        self.assertEqual([call.args[3] for call in verify.call_args_list], [False, True, False])
        self.assertNotIn('192.0.2.7', json.dumps(self.call('GET', '/api/events')[2]))

    def test_changing_the_password_ends_existing_sessions(self) -> None:
        session = self.login()
        self.assertTrue(self.create({**BROWSER, **session})[2]['created_by_authenticated'])
        self.server.auth_settings = AuthSettings(
            mode='off', password_hash=hash_password('a different password', iterations=TEST_ITERATIONS))
        self.assertFalse(self.create({**BROWSER, **session})[2]['created_by_authenticated'])

    def test_sign_out_everywhere_ends_every_session(self) -> None:
        first, second = self.login(), self.login()
        self.assertEqual(
            self.call('POST', '/api/auth/sign-out-everywhere', {}, auth=False, extra={**BROWSER, **first})[0], 200)
        self.assertFalse(self.create({**BROWSER, **second})[2]['created_by_authenticated'])

    def test_login_without_configured_password_is_unavailable(self) -> None:
        self.use_mode('off', login=False)
        status, _, body = self.call('POST', '/api/auth/login', {'password': PASSWORD}, auth=False)
        self.assertEqual((status, body['code']), (503, 'login_not_configured'))

    def test_session_from_another_server_is_ignored_without_login_configured(self) -> None:
        session = self.login()
        self.use_mode('off', login=False)
        task = self.create({**BROWSER, **session})[2]
        self.assertFalse(task['created_by_authenticated'])

    def test_review_decisions_need_the_session_under_enforce(self) -> None:
        token = self.mint('claude-mac')
        agent = self.bearer(token, 'claude-mac')
        task = self.call(
            'POST', '/api/tasks', {'project_id': 'tst', 'title': 'r', 'status': 'ready'}, auth=False, extra=agent)[2]
        reviewed = self.call('PATCH', '/api/tasks/' + task['id'],
            {'version': task['version'], 'status': 'review', **DECIDE, 'result': 'Evidence'}, auth=False, extra=agent
        )[2]
        self.use_mode('enforce')
        decision = {'version': reviewed['version'], 'action': 'approve'}
        self.assertEqual(
            self.call('POST', '/api/tasks/' + task['id'] + '/review', decision, auth=False, extra=agent)[0], 403)
        self.assertEqual(
            self.call('POST', '/api/tasks/' + task['id'] + '/review', decision, auth=False, extra=BROWSER)[0], 401)
        status, _, approved = self.call(
            'POST', '/api/tasks/' + task['id'] + '/review', decision, auth=False, extra={**BROWSER, **self.login()})
        self.assertEqual(status, 200, approved)
        self.assertEqual(approved['status'], 'done')

    def test_bench_146_agent_token_never_moves_a_security_ticket_out_of_review(self) -> None:
        self.use_mode('enforce')
        kevin = {**BROWSER, **self.login()}
        agent = self.bearer(self.mint('claude-mac'), 'claude-mac')
        exits = ({'status': 'done', 'result': 'Shipped'}, {'status': 'cancelled'}, {'status': 'ready', 'reason': 'x'})
        for label in ('security', 'Security ', '\u200bsecurity', '\uff53ecurity'):
            with self.subTest(label=label):
                body = {'project_id': 'tst', 'title': 's', 'labels': [label], 'result': 'Evidence'}
                key = self.call('POST', '/api/tasks', body, auth=False, extra=kevin)[2]['id']
                with self.server.store.transaction() as db:
                    db.execute("UPDATE tasks SET status='review',review_reason=NULL WHERE id=?", (key,))
                for exit_change in exits:
                    task = self.call('GET', '/api/tasks/' + key, auth=False, extra=agent)[2]
                    status, _, moved = self.call(
                        'PATCH', '/api/tasks/' + key, {'version': task['version'], **exit_change}, auth=False,
                        extra=agent)
                    self.assertEqual(status, 403, (exit_change, moved))
                decision = {'version': task['version'], 'action': 'approve'}
                closed = self.call('POST', '/api/tasks/' + key + '/review', decision, auth=False, extra=kevin)[2]
                self.assertEqual(closed['status'], 'done', closed)

    def test_bench_160_close_as_done_closes_for_kevin_and_refuses_an_unclaimed_agent(self) -> None:
        self.use_mode('enforce')
        kevin = {**BROWSER, **self.login()}
        agent = self.bearer(self.mint('claude-mac'), 'claude-mac')
        blocker = {'cause': 'user_input', 'reason': 'Kevin decides',
                   'resolution': {'owner': 'user', 'action': 'Decide'}}
        for status_before in ('ready', 'blocked'):
            with self.subTest(status=status_before):
                body = {'project_id': 'tst', 'title': 'c', 'status': status_before}
                if status_before == 'blocked':
                    body['blocker'] = blocker
                key = self.call('POST', '/api/tasks', body, auth=False, extra=kevin)[2]['id']
                task = self.call('GET', '/api/tasks/' + key, auth=False, extra=kevin)[2]
                close = {'version': task['version'], 'status': 'done', 'blocker': None,
                         'result': 'Closed as done from the ticket page. Already shipped'}
                status, _, refused = self.call('PATCH', '/api/tasks/' + key, close, auth=False, extra=agent)
                self.assertEqual((status, refused['code']), (409, 'not_claimed'), refused)
                self.assertIn('retroactive_reason', refused['error'])
                status, _, closed = self.call('PATCH', '/api/tasks/' + key, close, auth=False, extra=kevin)
                self.assertEqual((status, closed['status'], closed['blocker']), (200, 'done', None), closed)
                events = self.call('GET', '/api/tasks/' + key + '?events=full', auth=False, extra=kevin)[2]['events']
                done = [e for e in events if '"status": "done"' in e['body']]
                self.assertEqual([e['actor'] for e in done], ['human'])

    def test_token_status_is_full_for_kevins_identities_and_own_rows_for_others(self) -> None:
        self.use_mode('warn')
        token = self.mint('claude-mac')
        prefixed = self.mint('agent-a', scope='prefix')
        keg = self.mint('agent-b')
        self.create({'X-Agent': 'codex-mac'})
        self.create({'X-Agent': 'agent-a-leon'})
        self.create(BROWSER)
        self.assertEqual(self.call('GET', '/api/auth/tokens', auth=False, extra={'X-Agent': 'claude-mac'})[0], 401)
        status, _, listing = self.call('GET', '/api/auth/tokens', auth=False, extra=self.bearer(token, 'claude-mac'))
        self.assertEqual((status, listing['scope']), (200, 'all'))
        self.assertEqual(sorted(item['agent'] for item in listing['items']), ['agent-a', 'agent-b', 'claude-mac'])
        actors = sorted(row['actor'] for row in listing['unauthenticated_writes'])
        self.assertEqual(actors, ['agent-a-leon', 'codex-mac', 'signed-out'])
        exposed = json.dumps(listing)
        for raw in (token['token'], prefixed['token'], keg['token']):
            self.assertNotIn(raw, exposed)
            self.assertNotIn(raw[:12], exposed)
        self.assertNotIn('token_hash', exposed)
        self.assertEqual(
            set(listing['unauthenticated_writes'][0]), {'actor', 'method', 'route', 'count', 'first_seen', 'last_seen'}
        )
        status, _, own = self.call('GET', '/api/auth/tokens', auth=False, extra=self.bearer(prefixed, 'agent-a-leon'))
        self.assertEqual((status, own['scope']), (200, 'own'))
        self.assertEqual([item['agent'] for item in own['items']], ['agent-a'])
        self.assertEqual([row['actor'] for row in own['unauthenticated_writes']], ['agent-a-leon'])
        own = self.call('GET', '/api/auth/tokens', auth=False, extra=self.bearer(keg, 'agent-b'))[2]
        self.assertEqual(([item['agent'] for item in own['items']], own['unauthenticated_writes']), (['agent-b'], []))
        prefix_named_like_kevin = self.mint('claude-mac', scope='prefix')
        self.assertEqual(self.call(
                'GET', '/api/auth/tokens', auth=False, extra=self.bearer(prefix_named_like_kevin, 'claude-mac-x')
            )[2]['scope'], 'own')

    def test_token_status_cannot_change_tokens_without_the_session(self) -> None:
        token = self.mint('claude-mac')
        self.assertEqual(
            self.call('POST', '/api/auth/tokens', {'agent': 'x'}, auth=False, extra=self.bearer(token, 'claude-mac'))[
                0], 401)
        self.assertEqual(self.call('POST', '/api/auth/tokens/' + token['id'] + '/revoke', {}, auth=False,
                extra=self.bearer(token, 'claude-mac'))[0], 401)

    def test_token_admin_needs_a_signed_in_human_and_never_reveals_tokens_again(self) -> None:
        agent_token = self.mint('claude-mac')
        request = {'agent': 'agent-b', 'label': 'Keg'}
        self.assertEqual(
            self.call('POST', '/api/auth/tokens', request, auth=False, extra=self.bearer(agent_token, 'claude-mac'))[0],
            401)
        self.assertEqual(self.call('POST', '/api/auth/tokens', request, auth=False, extra=BROWSER)[0], 401)
        admin = {**BROWSER, **self.login()}
        status, _, minted = self.call('POST', '/api/auth/tokens', request, auth=False, extra=admin)
        self.assertEqual(status, 201)
        self.assertTrue(minted['token'].startswith('wbt_'))
        self.assertEqual(self.create({'Authorization': 'Bearer ' + minted['token']})[0], 403)
        granted = {**BROWSER, **self.login()}
        status, _, granted_token = self.call(
            'POST', '/api/auth/tokens', {'agent': 'agent-c', 'label': 'Keg', 'capabilities': ['workbench_write']},
            auth=False, extra=granted)
        self.assertEqual(status, 201)
        self.assertEqual(self.create({'Authorization': 'Bearer ' + granted_token['token']})[2]['created_by'], 'agent-c')
        listing = self.call('GET', '/api/auth/tokens', auth=False, extra=admin)[2]
        exposed = json.dumps([listing, self.call('GET', '/api/events')[2], self.call('GET', '/api/export')[2],
                self.call('GET', '/api/audit')[2]])
        for raw in (minted['token'], agent_token['token']):
            self.assertNotIn(raw, exposed)
        self.assertNotIn('token_hash', exposed)
        status, _, revoked = self.call(
            'POST', '/api/auth/tokens/' + minted['id'] + '/revoke', {}, auth=False, extra=admin)
        self.assertEqual(status, 200)
        self.assertIsNotNone(revoked['revoked_at'])
        self.assertFalse(self.create({'Authorization': 'Bearer ' + minted['token'], 'X-Agent': 'agent-b'})[2][
                'created_by_authenticated'])


class CutoverBench85(unittest.TestCase):
    tearDown = test_http.HTTP.tearDown
    call = test_http.HTTP.call
    setUp = test_http.HTTP.setUp

    def test_cutover_is_fixed_once_and_public(self) -> None:
        self.assertIsNone(self.call('GET', '/api/auth/info', auth=False)[2]['authenticated_since'])
        auth = AuthStore(self.server.store)
        for mode in ('off', 'warn'):
            with self.assertRaises(ValueError):
                auth.record_cutover(mode)
        first = auth.record_cutover('enforce')
        self.assertEqual(auth.record_cutover('enforce'), first)
        self.server.auth_settings = AuthSettings(mode='enforce')
        info = self.call('GET', '/api/auth/info', auth=False)[2]
        self.assertEqual(info, {'mode': 'enforce', 'login_configured': False, 'authenticated_since': first,
                                'address_seen': '127.0.0.1'})
        self.server.auth_settings = AuthSettings(mode='off')
        self.call('POST', '/api/projects', {'id': 'tst', 'name': 'Test'})
        task = self.call('POST', '/api/tasks', {'project_id': 'tst', 'title': 't', 'status': 'ready'})[2]
        detail = self.call('GET', '/api/tasks/' + task['id'], auth=False)[2]
        self.assertEqual(detail['authenticated_since'], first)
        summary = self.call('GET', '/api/tasks?project_id=tst&status=ready', auth=False)[2]['items'][0]
        self.assertEqual({k: summary[k] for k in ('created_by', 'created_by_authenticated')},
            {'created_by': 'agent-one', 'created_by_authenticated': False})


class SettingsBench85(unittest.TestCase):
    def test_mode_defaults_off_and_rejects_unknown_values(self) -> None:
        self.assertEqual(settings_from_environment({}).mode, 'off')
        self.assertEqual(settings_from_environment({'WORKBENCH_AUTH_MODE': 'Enforce'}).mode, 'enforce')
        with self.assertRaises(ValueError):
            settings_from_environment({'WORKBENCH_AUTH_MODE': 'strict'})

    def test_malformed_password_hash_disables_login(self) -> None:
        with mock.patch('builtins.print'):
            settings = settings_from_environment({'WORKBENCH_ADMIN_PASSWORD_HASH': 'plaintext'})
        self.assertFalse(settings.login_configured)

    def test_short_password_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            hash_password('short')


@contextlib.contextmanager
def token_home(*hidden: str) -> Iterator[Path]:
    with tempfile.TemporaryDirectory() as home:
        tokens = Path(home) / 'tokens'
        tokens.mkdir()
        env = {k: v for k, v in os.environ.items() if k not in hidden}
        with mock.patch.object(client, 'DEFAULT_TOKEN_DIRECTORY', tokens), mock.patch.dict(os.environ, env, clear=True):
            yield tokens


class ClientAgentNameBench85(unittest.TestCase):
    def test_bench_206_unnamed_run_uses_claude_mac_when_its_stored_token_exists(self) -> None:
        with token_home('WORKBENCH_AGENT', 'WORKBENCH_TOKEN_FILE') as tokens:
            self.assertNotEqual(client.agent_name(), 'claude-mac')
            (tokens / 'claude-mac').write_text('wbt_mac\n')
            self.assertEqual(client.agent_name(), 'claude-mac')
            with mock.patch.dict(os.environ, {'WORKBENCH_AGENT': 'claude-mac-tdarr161'}):
                self.assertEqual(client.agent_name(), 'claude-mac-tdarr161')

    def test_bench_206_claude_mac_worker_falls_back_to_the_shared_workers_token(self) -> None:
        with token_home('WORKBENCH_TOKEN_FILE') as tokens:
            (tokens / 'claude-mac-workers').write_text('wbt_shared\n')
            self.assertEqual(client.read_agent_token('claude-mac-tdarr161'), 'wbt_shared')
            (tokens / 'claude-mac-tdarr161').write_text('wbt_own\n')
            self.assertEqual(client.read_agent_token('claude-mac-tdarr161'), 'wbt_own')
            self.assertEqual(client.read_agent_token('codex-mac'), '')

    def test_bench_206_unnamed_run_without_a_stored_token_keeps_the_host_name(self) -> None:
        with token_home('WORKBENCH_AGENT', 'WORKBENCH_TOKEN_FILE'):
            self.assertTrue(client.agent_name().startswith('agent-'))


class ClientTokenBench85(unittest.TestCase):
    def test_client_skips_legacy_key_files_and_reads_the_agent_token_file(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            legacy = Path(home) / 'legacy-key'
            legacy.write_text('legacy-access-key-value\n')
            tokens = Path(home) / 'tokens'
            tokens.mkdir()
            with (mock.patch.object(client, 'DEFAULT_TOKEN_DIRECTORY', tokens),
                mock.patch.dict(os.environ, {'WORKBENCH_TOKEN_FILE': str(legacy)})):
                self.assertEqual(client.read_agent_token('codex-mac'), '')
                (tokens / 'codex-mac').write_text('wbt_example\n')
                self.assertEqual(client.read_agent_token('codex-mac'), 'wbt_example')
                legacy.write_text('wbt_explicit')
                self.assertEqual(client.read_agent_token('codex-mac'), 'wbt_explicit')


if __name__ == '__main__':
    unittest.main()


class LiveReleaseWiringBench252(unittest.TestCase):
    tearDown = test_http.HTTP.tearDown
    call = test_http.HTTP.call

    def setUp(self) -> None:
        test_http.HTTP.setUp(self)
        LOGIN_GATE.failure_delay = 0
        LOGIN_GATE.failures.clear()
        LOGIN_GATE.overflow.clear()
        LOGIN_GATE.known_failures.clear()
        self.server.auth_settings = AuthSettings(mode='off', password_hash='')
        status, _, _ = self.call('POST', '/api/projects', {'id': 'tst', 'name': 'Test'})
        self.assertEqual(status, 201)
        self.server.auth_settings = AuthSettings(mode='enforce', password_hash='')

    def mint(self, agent: str, scope: str) -> dict:
        return AuthStore(self.server.store).mint_token({'agent': agent, 'scope': scope, 'label': 'test'}, 'test')

    def bearer(self, token: dict, agent: str | None) -> dict:
        headers = {'Authorization': 'Bearer ' + token['token']}
        if agent is not None:
            headers['X-Agent'] = agent
        return headers

    def record(self, headers: dict) -> tuple:
        body = {'project_id': 'tst', 'commit_sha': 'abc1234', 'release_id': 'rel-1', 'covers': ['abc1234']}
        return self.call('POST', '/api/live-releases', body, auth=False, extra=headers)

    def test_bench_252_an_exact_claude_mac_token_may_record_a_live_release(self) -> None:
        token = self.mint('claude-mac', 'exact')
        for agent in ('claude-mac', None):
            with self.subTest(x_agent=agent):
                status, _, _ = self.record(self.bearer(token, agent))
                self.assertEqual(status, 201)

    def test_bench_252_a_prefix_claude_mac_token_cannot_record_a_live_release_by_naming_itself(self) -> None:
        token = self.mint('claude-mac', 'prefix')
        for agent in ('claude-mac', None):
            with self.subTest(x_agent=agent):
                status, _, _ = self.record(self.bearer(token, agent))
                self.assertEqual(status, 403)
        rows = self.server.store.connect().execute('SELECT COUNT(*) FROM live_releases').fetchone()
        self.assertEqual(rows[0], 0)

    def test_bench_252_a_non_numeric_release_id_is_not_found_not_a_server_error(self) -> None:
        token = self.mint('claude-mac', 'exact')
        status, _, _ = self.call('POST', '/api/live-releases/abc/void', {'reason': 'x'}, auth=False,
                                 extra=self.bearer(token, 'claude-mac'))
        self.assertEqual(status, 404)


class WriteGrantBench240(unittest.TestCase):
    tearDown = test_http.HTTP.tearDown
    call = test_http.HTTP.call

    setUp = LiveReleaseWiringBench252.setUp

    def mint(self, agent: str) -> dict:
        return AuthStore(self.server.store).mint_token({'agent': agent, 'scope': 'exact', 'label': 'test'}, 'test')

    def bearer(self, token: dict, agent: str) -> dict:
        return {'Authorization': 'Bearer ' + token['token'], 'X-Agent': agent}

    def create(self, headers: dict) -> tuple:
        return self.call('POST', '/api/tasks', {'project_id': 'tst', 'title': 't'}, auth=False, extra=headers)

    def grant(self, agent: str, capabilities: list[str]) -> dict:
        return AuthStore(self.server.store).mint_token(
            {'agent': agent, 'scope': 'exact', 'label': 'test', 'capabilities': capabilities}, 'test')

    def test_bench_240_a_token_minted_without_a_grant_reads_but_cannot_write(self) -> None:
        token = AuthStore(self.server.store).mint_token(
            with_default_grant({'agent': 'new-agent', 'scope': 'exact', 'label': 'test'}), 'test')
        status, _, body = self.create(self.bearer(token, 'new-agent'))
        self.assertEqual((status, body['code']), (403, 'write_access_required'))
        self.assertIn('Kevin', body['error'])
        self.assertEqual(self.call('GET', '/api/tasks', extra=self.bearer(token, 'new-agent'))[0], 200)

    def test_bench_240_a_granted_token_writes(self) -> None:
        token = self.grant('granted-agent', ['workbench_write'])
        status, _, _ = self.create(self.bearer(token, 'granted-agent'))
        self.assertEqual(status, 201)

    def test_bench_240_a_legacy_token_with_no_recorded_capabilities_still_writes(self) -> None:
        token = self.mint('legacy-agent')
        with self.server.store.connect() as db:
            db.execute('UPDATE agent_tokens SET capabilities = NULL WHERE id = ?', (token['id'],))
        status, _, _ = self.create(self.bearer(token, 'legacy-agent'))
        self.assertEqual(status, 201)

    def new_identity(self, agent: str) -> dict:
        return AuthStore(self.server.store).mint_token(
            with_default_grant({'agent': agent, 'scope': 'exact', 'label': 'test'}), 'test')

    def live_server(self) -> http.server.ThreadingHTTPServer:
        from test_http import QuietHandler

        httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), QuietHandler)
        httpd.store = self.server.store
        httpd.auth_settings = self.server.auth_settings
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return httpd

    def client_env(self, token: dict, agent: str, url: str) -> dict:
        token_file = Path(self.directory.name) / f'{agent}.token'
        token_file.write_text(token['token'])
        return {'WORKBENCH_URL': url, 'WORKBENCH_TOKEN_FILE': str(token_file), 'WORKBENCH_AGENT': agent}

    def test_bench_240_cli_and_mcp_writes_from_a_new_identity_are_refused_with_the_access_message(self) -> None:
        httpd = self.live_server()
        url = f'http://127.0.0.1:{httpd.server_address[1]}'
        token = self.new_identity('cli-agent')
        with mock.patch.dict(os.environ, self.client_env(token, 'cli-agent', url)):
            with self.assertRaises(RuntimeError) as cli_refused:
                client.request('POST', '/api/tasks', {'project_id': 'tst', 'title': 'cli'})
            with self.assertRaises(RuntimeError) as mcp_refused:
                mcp.route_request({'method': 'POST', 'path': '/api/tasks'}, {'project_id': 'tst', 'title': 'mcp'})
        for refused in (cli_refused, mcp_refused):
            self.assertIn('write_access_required', str(refused.exception))
            self.assertIn('Ask Kevin', str(refused.exception))
        rows = self.server.store.connect().execute("SELECT id FROM tasks WHERE title IN ('cli','mcp')").fetchall()
        self.assertEqual(len(rows), 0)

    def test_bench_240_cli_and_mcp_writes_from_a_granted_identity_succeed(self) -> None:
        httpd = self.live_server()
        url = f'http://127.0.0.1:{httpd.server_address[1]}'
        token = self.grant('cli-writer', ['workbench_write'])
        with mock.patch.dict(os.environ, self.client_env(token, 'cli-writer', url)):
            created = client.request('POST', '/api/tasks', {'project_id': 'tst', 'title': 'cli'})
            mcp_created = mcp.route_request(
                {'method': 'POST', 'path': '/api/tasks'}, {'project_id': 'tst', 'title': 'mcp'})
        self.assertEqual((created['created_by'], mcp_created['created_by']), ('cli-writer', 'cli-writer'))

    def test_bench_240_a_granted_token_reads_ordinary_endpoints(self) -> None:
        writer = self.grant('reader', ['workbench_write'])
        self.assertEqual(self.call('GET', '/api/tasks', extra=self.bearer(writer, 'reader'))[0], 200)

    def test_bench_240_a_read_only_token_reads_its_own_token_status(self) -> None:
        token = self.new_identity('viewer')
        status = self.call('GET', '/api/auth/tokens', extra=self.bearer(token, 'viewer'))[0]
        self.assertEqual(status, 200)
        refused = self.call(
            'POST', '/api/auth/tokens', {'agent': 'x', 'label': 'x'}, extra=self.bearer(token, 'viewer'))
        self.assertEqual(refused[0], 403)

    def test_bench_240_existing_scoped_tokens_keep_their_own_endpoints_and_no_ordinary_writes(self) -> None:
        sync = self.grant('boardroom', ['boardroom_sync'])
        self.assertEqual(self.call('GET', '/api/boardroom/sync', extra=self.bearer(sync, 'boardroom'))[0], 200)
        status, _, _ = self.create(self.bearer(sync, 'boardroom'))
        self.assertEqual(status, 403)
        writer = self.grant('chief-of-staff', ['boardroom_write'])
        self.assertEqual(self.create(self.bearer(writer, 'chief-of-staff'))[0], 403)
