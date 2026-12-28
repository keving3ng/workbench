import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.test_http import QuietHandler, Socket
from workbench.auth import AuthSettings, AuthStore
from workbench.errors import Problem
from workbench.routes import KEVIN_TELEGRAM_ENV
from workbench.store import Store

KEVIN_TELEGRAM_ID = '424242'


class BoardroomQuestionsHTTP(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'db.sqlite')
        self.server = SimpleNamespace(store=self.store, auth_settings=AuthSettings(mode='enforce', password_hash=''))
        self.env = mock.patch.dict(os.environ, {KEVIN_TELEGRAM_ENV: KEVIN_TELEGRAM_ID})
        self.env.start()
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.filer = self.mint('filer-agent', ['workbench_write'])
        self.reviewer = self.mint('reviewer-agent', ['question_confirm'])
        self.approver = self.mint('approver-agent', ['workbench_write', 'boardroom_approve'])
        self.full = self.mint('full-agent', None)
        self.ticket = self.store.create_task(
            {'project_id': 'app', 'title': 'Work', 'status': 'ready'}, 'filer-agent', '', )
        self.claim = self.store.claim({}, 'filer-agent', self.ticket['id'])

    def tearDown(self) -> None:
        self.env.stop()
        self.directory.cleanup()

    def call(self, method: str, path: str, body: dict | None = None, extra: dict | None = None) -> tuple:
        headers = {'Host': 'localhost', 'Connection': 'close'}
        headers.update(extra or {})
        raw = json.dumps(body).encode() if body is not None else b''
        if raw:
            headers['Content-Length'] = str(len(raw))
        request = (
            method + ' ' + path + ' HTTP/1.0\r\n' + ''.join(k + ': ' + v + '\r\n' for k, v in headers.items()) + '\r\n'
        ).encode() + raw
        socket = Socket(request)
        QuietHandler(socket, ('127.0.0.1', 1234), self.server)
        head, content = bytes(socket.output).split(b'\r\n\r\n', 1)
        status = int(head.split()[1])
        return status, head.decode(), json.loads(content) if b'application/json' in head else content

    def mint(self, agent: str, capabilities: list[str] | None) -> dict:
        return AuthStore(self.store).mint_token({'agent': agent, 'capabilities': capabilities, 'label': 'test'}, 'test')

    def as_token(self, token: dict, agent: str) -> dict:
        return {'Authorization': 'Bearer ' + token['token'], 'X-Agent': agent}

    def hold(self, token: dict, agent: str, telegram_id: str | None, path: str = '/api/boardroom/holds') -> int:
        body = {'task_id': self.ticket['id'], 'reason': 'Run stopped: no',
                'version': self.store.detail(self.ticket['id'])['version']}
        if telegram_id is not None:
            body['telegram_user_id'] = telegram_id
        return self.call('POST', path, body, extra=self.as_token(token, agent))[0]

    def test_bench_309_only_kevins_approve_token_places_and_lifts_a_hold(self) -> None:
        refused = [(self.filer, 'filer-agent', KEVIN_TELEGRAM_ID), (self.full, 'full-agent', KEVIN_TELEGRAM_ID),
                   (self.reviewer, 'reviewer-agent', KEVIN_TELEGRAM_ID), (self.approver, 'approver-agent', None),
                   (self.approver, 'approver-agent', '1')]
        for token, agent, telegram_id in refused:
            with self.subTest(place=agent, telegram_id=telegram_id):
                self.assertEqual(self.hold(token, agent, telegram_id), 403)
        self.assertEqual(self.hold(self.approver, 'approver-agent', KEVIN_TELEGRAM_ID), 200)
        held = self.store.detail(self.ticket['id'])
        self.assertEqual((held['status'], held['blocker']['resolution']['owner'], held['claim_owner']),
                         ('blocked', 'user', None))
        self.assertEqual(held['kevin_hold']['placed_by'], 'approver-agent')
        for token, agent, telegram_id in refused:
            with self.subTest(lift=agent, telegram_id=telegram_id):
                self.assertEqual(self.hold(token, agent, telegram_id, '/api/boardroom/holds/lift'), 403)
        lift = '/api/boardroom/holds/lift'
        self.assertEqual(self.hold(self.approver, 'approver-agent', KEVIN_TELEGRAM_ID, lift), 200)
        self.assertIsNone(self.store.detail(self.ticket['id'])['kevin_hold'])
        moved = {'status': 'ready', 'blocker': None, 'version': self.store.detail(self.ticket['id'])['version']}
        self.store.update_task(self.ticket['id'], moved, 'filer-agent', '')

    def file_question(self, kind: str = 'access_or_login') -> str:
        status, _, body = self.call('POST', '/api/boardroom/questions', {
                'what': 'Rotate the key', 'why': 'In a log', 'recommendation': 'Rotate now',
                'kind': kind, 'task_id': self.ticket['id'],
                'options': [{'label': 'Rotate now', 'next': 'done'}, {'label': 'Later'}], },
            extra={**self.as_token(self.filer, 'filer-agent'), 'X-Claim-Token': self.claim['claim_token']}, )
        self.assertEqual(status, 201, body)
        return body['id']

    def confirm(self, ask_id: str) -> None:
        status, _, body = self.call('POST', f'/api/boardroom/questions/{ask_id}/confirm',
            {'version': 1, 'decision': 'confirm', 'reason': 'Real key'},
            extra=self.as_token(self.reviewer, 'reviewer-agent'), )
        self.assertEqual(status, 200, body)

    def answer(self, ask_id: str, token: dict | None, agent: str, telegram_id: str | None = KEVIN_TELEGRAM_ID) -> int:
        body = {'version': 1, 'outcome': 'Later'}
        if telegram_id is not None:
            body['telegram_user_id'] = telegram_id
        status, _, _ = self.call(
            'POST', f'/api/boardroom/asks/{ask_id}/resolve', body, extra=self.as_token(token, agent) if token else {},
        )
        return status

    def test_bench_309_only_a_boardroom_approve_token_with_kevin_telegram_id_answers(self) -> None:
        ask_id = self.file_question()
        self.confirm(ask_id)
        self.assertEqual(self.answer(ask_id, self.filer, 'filer-agent'), 403)
        self.assertEqual(self.answer(ask_id, self.reviewer, 'reviewer-agent'), 403)
        self.assertEqual(self.answer(ask_id, self.full, 'full-agent'), 403)
        self.assertEqual(self.answer(ask_id, self.approver, 'approver-agent', telegram_id='1'), 403)
        self.assertEqual(self.answer(ask_id, self.approver, 'approver-agent', telegram_id=None), 403)
        self.assertEqual(self.answer(ask_id, self.approver, 'approver-agent'), 200)

    def test_bullpen_494_only_the_approver_with_kevins_id_reports_a_question_shown_and_starts_its_clock(self) -> None:
        ask_id = self.file_question('product_direction')
        self.confirm(ask_id)
        later = time.time() + 4 * 24 * 3600
        for token, agent, telegram_id, expected in (
            (self.filer, 'filer-agent', KEVIN_TELEGRAM_ID, 403), (self.full, 'full-agent', KEVIN_TELEGRAM_ID, 403),
            (self.approver, 'approver-agent', '1', 403), (self.approver, 'approver-agent', KEVIN_TELEGRAM_ID, 200),
        ):
            self.assertEqual(self.store.take_lapsed_recommendations(later), [])
            status, _, _ = self.call('POST', f'/api/boardroom/questions/{ask_id}/shown',
                                     {'telegram_user_id': telegram_id}, extra=self.as_token(token, agent))
            self.assertEqual(status, expected, agent)
        self.assertEqual(self.store.take_lapsed_recommendations(later), [ask_id])

    def test_bench_309_a_confirm_only_token_confirms_and_can_write_nothing_else(self) -> None:
        ask_id = self.file_question()
        agent = self.as_token(self.reviewer, 'reviewer-agent')
        status, _, body = self.call('GET', '/api/boardroom/questions/pending', extra=agent)
        self.assertEqual((status, body['items'][0]['task_id']), (200, self.ticket['id']))
        for method, path in (('PATCH', '/api/tasks/' + self.ticket['id']), ('POST', '/api/tasks'),
                             ('POST', f'/api/boardroom/asks/{ask_id}/resolve'),
                             ('POST', '/api/boardroom/questions')):
            status, _, _ = self.call(method, path, {'title': 'x', 'project_id': 'app', 'version': 1}, extra=agent)
            self.assertEqual(status, 403, path)
        self.confirm(ask_id)

    def test_bench_309_filing_over_http_needs_the_real_claim(self) -> None:
        status, _, body = self.call('POST', '/api/boardroom/questions',
            {'what': 'x', 'why': 'x', 'recommendation': 'x', 'kind': 'hands_on', 'task_id': self.ticket['id'],
             'options': [{'label': 'a'}, {'label': 'b'}]},
            extra={**self.as_token(self.filer, 'filer-agent'), 'X-Claim-Token': 'invented'}, )
        self.assertEqual(status, 403, body)

    def test_bench_309_one_token_cannot_confirm_and_approve_and_full_access_cannot_confirm(self) -> None:
        with self.assertRaises(Problem) as raised:
            self.mint('both-agent', ['workbench_write', 'question_confirm', 'boardroom_approve'])
        self.assertEqual(raised.exception.status, 400)
        ask_id = self.file_question()
        status, _, _ = self.call('POST', f'/api/boardroom/questions/{ask_id}/confirm',
            {'version': 1, 'decision': 'confirm', 'reason': 'Real key'}, extra=self.as_token(self.full, 'full-agent'),
        )
        self.assertEqual(status, 403)

    def test_bench_309_agent_cannot_settle_a_confirmed_question_over_http(self) -> None:
        ask_id = self.file_question()
        self.confirm(ask_id)
        version = self.store.detail(self.ticket['id'])['version']
        path = '/api/tasks/' + self.ticket['id']
        agent = self.as_token(self.filer, 'filer-agent')
        status, _, _ = self.call('PATCH', path, {'version': version, 'settle_open_question': True}, extra=agent)
        self.assertEqual(status, 409)
        status, _, _ = self.call('POST', path + '/complete', {'version': version, 'retroactive_reason': 'done',
                                 'settle_open_question': True}, extra=agent)
        self.assertEqual(status, 409)
        decision = {'task_id': self.ticket['id'], 'what': 'x', 'outcome': 'y'}
        status, _, _ = self.call('POST', '/api/boardroom/decisions', decision, extra=agent)
        self.assertEqual(status, 403)
        self.assertEqual(self.store.detail(self.ticket['id'])['status'], 'blocked')
        self.assertIn(ask_id, [item['id'] for item in self.store.list_open_asks(human=True)])

    def test_bench_309_unconfirmed_question_is_not_listed_to_agents_without_the_right_token(self) -> None:
        self.file_question()
        status, _, _ = self.call(
            'GET', '/api/boardroom/questions/pending', extra=self.as_token(self.filer, 'filer-agent'), )
        self.assertEqual(status, 403)
        status, _, body = self.call(
            'GET', '/api/boardroom/questions/pending', extra=self.as_token(self.reviewer, 'reviewer-agent'), )
        self.assertEqual(status, 200)
        self.assertEqual(body['count'], 1)
