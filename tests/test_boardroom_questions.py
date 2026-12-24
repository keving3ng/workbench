import tempfile
import unittest
from pathlib import Path

from workbench.boardroom import AskResolution
from workbench.errors import Problem
from workbench.store import Store


def options(*labels: str) -> list[dict]:
    return [{'label': label} for label in labels]


class BoardroomQuestions(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.ticket = self.store.create_task({'project_id': 'app', 'title': 'Work', 'status': 'ready'}, 'worker', '')
        self.claim = self.store.claim({}, 'worker', self.ticket['id'])

    def tearDown(self) -> None:
        self.directory.cleanup()

    def body(self, **overrides) -> dict:
        return {
            'what': 'Rotate the Cloudflare key',
            'why': 'The old key is in a log',
            'recommendation': 'Rotate now',
            'kind': 'access_or_login',
            'task_id': self.ticket['id'],
            'options': options('Rotate now', 'Wait'),
            **overrides,
        }

    def file(self, body: dict | None = None, bearer: str = 'tok-a') -> dict:
        return self.store.file_question(body or self.body(), 'filer', bearer, 'filer', self.claim['claim_token'])

    def confirm(self, ask_id: str, decision: str = 'confirm', bearer: str = 'tok-b') -> dict:
        return self.store.confirm_question(
            ask_id, {'version': 1, 'decision': decision, 'reason': 'Real'}, bearer, 'reviewer', 'reviewer',
        )

    def open_ids(self) -> list[str]:
        return [item['id'] for item in self.store.list_open_asks(human=True)]

    def test_bench_309_filed_question_is_hidden_until_another_token_confirms(self) -> None:
        ask = self.file()
        self.assertTrue(ask['body']['question'])
        self.assertIsNone(ask['body']['deadline'])
        self.assertEqual(self.open_ids(), [])
        self.assertEqual(self.confirm(ask['id'])['body']['decision'], 'confirm')
        self.assertEqual(self.open_ids(), [ask['id']])

    def test_bench_309_filing_token_cannot_confirm_its_own_question(self) -> None:
        ask = self.file()
        for bearer in ('tok-a', ''):
            with self.subTest(bearer=bearer), self.assertRaises(Problem) as raised:
                self.confirm(ask['id'], bearer=bearer)
            self.assertEqual(raised.exception.status, 403)
        self.assertEqual(self.open_ids(), [])

    def test_bench_309_filing_needs_a_bearer_and_an_active_claim_on_the_ticket(self) -> None:
        with self.assertRaises(Problem) as no_bearer:
            self.file(bearer='')
        self.assertEqual(no_bearer.exception.status, 403)
        with self.assertRaises(Problem) as wrong_claim:
            self.store.file_question(self.body(), 'filer', 'tok-a', 'filer', 'not-the-claim')
        self.assertEqual(wrong_claim.exception.status, 403)
        with self.assertRaises(Problem) as missing_ticket:
            self.store.file_question(self.body(task_id='APP-999'), 'filer', 'tok-a', 'filer', self.claim['claim_token'])
        self.assertEqual(missing_ticket.exception.status, 404)

    def test_bench_309_same_agent_with_another_token_cannot_confirm(self) -> None:
        ask = self.file()
        with self.assertRaises(Problem) as raised:
            self.store.confirm_question(ask['id'], {'version': 1, 'decision': 'confirm', 'reason': 'Real'},
                                        'tok-b', 'filer', 'filer')
        self.assertEqual(raised.exception.status, 403)
        self.assertEqual(self.open_ids(), [])

    def test_bench_309_declined_question_never_appears_and_is_decided_once(self) -> None:
        ask = self.file()
        self.confirm(ask['id'], decision='decline')
        self.assertEqual(self.open_ids(), [])
        with self.assertRaises(Problem) as raised:
            self.confirm(ask['id'], bearer='tok-c')
        self.assertEqual(raised.exception.status, 409)

    def test_bench_309_web_answer_to_a_question_is_refused(self) -> None:
        ask = self.file()
        self.confirm(ask['id'])
        with self.assertRaises(Problem) as raised:
            self.store.resolve_request(AskResolution(ask['id'], 1, 'Rotate now', 'kevin', None), human=True)
        self.assertEqual(raised.exception.status, 403)
        self.assertEqual(self.open_ids(), [ask['id']])

    def test_bench_309_telegram_answer_chooses_an_option_and_closes_the_question(self) -> None:
        ask = self.file()
        self.confirm(ask['id'])
        resolution = self.store.approve_ask_from_telegram(AskResolution(ask['id'], 1, 'Wait', 'kevin', None), '123')
        self.assertEqual(resolution['body']['outcome'], 'Wait')
        self.assertEqual(self.open_ids(), [])

    def block_ticket(self, ask_id: str) -> None:
        blocker = {
            'cause': 'user_input',
            'reason': f'Waiting on Kevin: {ask_id}',
            'resolution': {'owner': 'agent', 'action': 'Wait'},
        }
        self.store.update_task(
            self.ticket['id'], {'version': self.claim['version'], 'status': 'blocked', 'blocker': blocker},
            'worker', self.claim['claim_token'],
        )

    def test_bench_309_answer_is_recorded_on_the_ticket_and_done_waits_for_the_normal_completion_path(self) -> None:
        ask = self.file(self.body(options=[{'label': 'Rotate now', 'next': 'done'}, {'label': 'Wait'}]))
        self.block_ticket(ask['id'])
        self.confirm(ask['id'])
        self.store.approve_ask_from_telegram(AskResolution(ask['id'], 1, 'Rotate now', 'kevin', None), '123')
        ticket = self.store.detail(self.ticket['id'])
        self.assertEqual(ticket['status'], 'ready')
        self.assertIn('Kevin answered: Rotate now', [event['body'] for event in ticket['events']])

    def test_bench_309_answer_does_not_touch_a_ticket_blocked_for_another_reason(self) -> None:
        ask = self.file()
        self.block_ticket('APP-999')
        self.confirm(ask['id'])
        self.store.approve_ask_from_telegram(AskResolution(ask['id'], 1, 'Wait', 'kevin', None), '123')
        self.assertEqual(self.store.detail(self.ticket['id'])['status'], 'blocked')

    def test_bench_309_answer_without_next_done_hands_the_ticket_back_to_an_agent(self) -> None:
        ask = self.file()
        self.block_ticket(ask['id'])
        self.confirm(ask['id'])
        self.store.approve_ask_from_telegram(AskResolution(ask['id'], 1, 'Wait', 'kevin', None), '123')
        self.assertEqual(self.store.detail(self.ticket['id'])['status'], 'ready')

    def test_bench_309_answer_outside_the_options_is_refused(self) -> None:
        ask = self.file()
        self.confirm(ask['id'])
        with self.assertRaises(Problem) as raised:
            self.store.approve_ask_from_telegram(AskResolution(ask['id'], 1, 'approved', 'kevin', None), '123')
        self.assertEqual(raised.exception.status, 400)

    def test_bench_309_one_question_at_a_time_money_first(self) -> None:
        first = self.file(self.body(what='Lower priority'))
        money = self.file(self.body(what='Refund a player', kind='money_or_player_data'), bearer='tok-c')
        self.confirm(first['id'])
        self.confirm(money['id'])
        self.assertEqual(self.open_ids(), [money['id']])

    def test_bench_309_invalid_questions_are_refused(self) -> None:
        invalid = [
            self.body(kind='nonsense'),
            self.body(options=options('only one')),
            self.body(options=options(*['a'] * 5)),
            self.body(options=[{'label': ' '}, {'label': 'b'}]),
            self.body(options=[{'label': 'a', 'next': 'nowhere'}, {'label': 'b'}]),
            self.body(options=options('a', 'a')),
            self.body(recommendation=''),
            self.body(task_id=''),
            self.body(what=None),
        ]
        for body in invalid:
            with self.subTest(body=body), self.assertRaises(Problem):
                self.file(body)
        self.assertEqual(self.store.list_open_asks(human=True), [])
