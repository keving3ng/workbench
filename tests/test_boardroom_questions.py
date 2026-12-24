import tempfile
import unittest
from pathlib import Path

from workbench.boardroom import AskResolution
from workbench.errors import Problem
from workbench.store import Store


def question(**overrides) -> dict:
    return {
        'what': 'Rotate the Cloudflare key',
        'why': 'The old key is in a log',
        'recommendation': 'Rotate now',
        'kind': 'access_or_login',
        'options': ['Rotate now', 'Wait'],
        **overrides,
    }


class BoardroomQuestions(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'db')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def file(self, body: dict | None = None, actor: str = 'filer', token: str = 'token-a') -> dict:
        return self.store.file_question(body or question(), actor, token)

    def confirm(self, ask_id: str, decision: str = 'confirm', reason: str = 'Real') -> dict:
        return self.store.confirm_question(ask_id, {'version': 1, 'decision': decision, 'reason': reason},
                                           'reviewer', 'token-b')

    def open_ids(self) -> list[str]:
        return [item['id'] for item in self.store.list_open_asks(human=True)]

    def test_bench_309_filed_question_is_hidden_until_another_agent_confirms(self) -> None:
        ask = self.file()
        self.assertTrue(ask['body']['question'])
        self.assertIsNone(ask['body']['deadline'])
        self.assertEqual(self.open_ids(), [])
        self.assertEqual(self.confirm(ask['id'])['body']['decision'], 'confirm')
        self.assertEqual(self.open_ids(), [ask['id']])

    def test_bench_309_filer_cannot_confirm_by_name_or_token(self) -> None:
        ask = self.file()
        refusals = [
            ('filer', 'token-b'),
            ('reviewer', 'token-a'),
            ('unknown', 'token-b'),
            ('reviewer', ''),
        ]
        for name, token in refusals:
            with self.subTest(name=name, token=token), self.assertRaises(Problem) as raised:
                self.store.confirm_question(
                    ask['id'], {'version': 1, 'decision': 'confirm', 'reason': 'ok'}, name, token,
                )
            self.assertEqual(raised.exception.status, 403)
        self.assertEqual(self.open_ids(), [])

    def test_bench_309_declined_question_never_appears_and_is_decided_once(self) -> None:
        ask = self.file()
        self.confirm(ask['id'], decision='decline', reason='Not Kevin')
        self.assertEqual(self.open_ids(), [])
        with self.assertRaises(Problem) as raised:
            self.store.confirm_question(ask['id'], {'version': 1, 'decision': 'confirm', 'reason': 'changed'},
                                        'third', 'token-c')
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

    def test_bench_309_answer_outside_the_options_is_refused(self) -> None:
        ask = self.file()
        self.confirm(ask['id'])
        with self.assertRaises(Problem) as raised:
            self.store.approve_ask_from_telegram(AskResolution(ask['id'], 1, 'approved', 'kevin', None), '123')
        self.assertEqual(raised.exception.status, 400)

    def test_bench_309_one_question_at_a_time_money_first(self) -> None:
        first = self.file(question(what='Lower priority'), actor='a', token='token-a')
        money = self.file(question(what='Refund a player', kind='money_or_player_data'), actor='b', token='token-c')
        self.confirm(first['id'])
        self.confirm(money['id'])
        self.assertEqual(self.open_ids(), [money['id']])

    def test_bench_309_invalid_questions_are_refused(self) -> None:
        invalid = [
            question(kind='nonsense'),
            question(options=['only one']),
            question(options=['a'] * 5),
            question(options=['a', ' ']),
            question(recommendation=''),
            question(what=None),
        ]
        for body in invalid:
            with self.subTest(body=body), self.assertRaises(Problem):
                self.file(body)
        self.assertEqual(self.store.list_open_asks(human=True), [])
