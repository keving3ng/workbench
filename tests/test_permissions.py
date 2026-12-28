import unittest

from tests import test_boardroom_questions_http as base


class PermissionRules(unittest.TestCase):
    setUp = base.BoardroomQuestionsHTTP.setUp
    tearDown = base.BoardroomQuestionsHTTP.tearDown
    call = base.BoardroomQuestionsHTTP.call
    mint = base.BoardroomQuestionsHTTP.mint
    as_token = base.BoardroomQuestionsHTTP.as_token

    def rule(self, **changes: object) -> dict:
        return {'action': 'browse_site', 'target': 'kevin-prototypes', 'effect': 'allow', 'question': 'May I?',
                'words': 'Allow prototype sites', 'source': 'comment 17557', 'said_at': 1000, **changes}

    def draft(self, **changes: object) -> str:
        status, _, body = self.call('POST', '/api/permissions', self.rule(**changes),
                                    self.as_token(self.filer, 'filer-agent'))
        self.assertEqual(status, 201, body)
        return body['id']

    def decide(self, rule_id: str, verb: str, token: dict, agent: str, telegram_id: str | None) -> int:
        body = {} if telegram_id is None else {'telegram_user_id': telegram_id}
        status, _, _ = self.call('POST', f'/api/permissions/{rule_id}/{verb}', body, self.as_token(token, agent))
        return status

    def confirmed(self, **changes: object) -> str:
        rule_id = self.draft(**changes)
        self.assertEqual(self.decide(rule_id, 'confirm', self.approver, 'approver-agent', base.KEVIN_TELEGRAM_ID), 200)
        return rule_id

    def answer_for(self, action: str = 'browse_site', target: str = 'kevin-prototypes') -> str:
        status, _, body = self.call('GET', f'/api/permissions/check?action={action}&target={target}',
                                    extra=self.as_token(self.filer, 'filer-agent'))
        self.assertEqual(status, 200, body)
        return body['answer']

    def test_only_kevin_can_confirm_or_revoke(self) -> None:
        rule_id = self.draft()
        attempts = (
            (self.filer, 'filer-agent', base.KEVIN_TELEGRAM_ID),
            (self.full, 'full-agent', base.KEVIN_TELEGRAM_ID),
            (self.reviewer, 'reviewer-agent', base.KEVIN_TELEGRAM_ID),
            (self.approver, 'approver-agent', None),
            (self.approver, 'approver-agent', '1'),
        )
        for token, agent, telegram_id in attempts:
            for verb in ('confirm', 'revoke'):
                with self.subTest(agent=agent, verb=verb, telegram_id=telegram_id):
                    self.assertEqual(self.decide(rule_id, verb, token, agent, telegram_id), 403)
        self.assertEqual(self.answer_for(), 'ask')

    def test_lookup_answers_only_the_exact_confirmed_rule(self) -> None:
        self.confirmed()
        for action, target, expected in (
            ('browse_site', 'kevin-prototypes', 'yes'),
            ('browse_site', 'kevin-prototype', 'ask'),
            ('deploy', 'kevin-prototypes', 'ask'),
            ('unheard_of', 'kevin-prototypes', 'ask'),
            ('browse_site', '*', 'ask'),
        ):
            with self.subTest(action=action, target=target):
                self.assertEqual(self.answer_for(action, target), expected)

    def test_the_later_word_wins_whatever_order_it_is_confirmed_in(self) -> None:
        self.confirmed(effect='deny', said_at=2000)
        self.confirmed(said_at=1000)
        self.assertEqual(self.answer_for(), 'no')
        latest = self.confirmed(said_at=3000)
        self.assertEqual(self.answer_for(), 'yes')
        self.assertEqual(self.decide(latest, 'revoke', self.approver, 'approver-agent', base.KEVIN_TELEGRAM_ID), 200)
        self.assertEqual(self.answer_for(), 'ask')

    def test_an_always_ask_action_cannot_be_allowed(self) -> None:
        status, _, _ = self.call('POST', '/api/permissions', self.rule(action='jonas_install'),
                                 self.as_token(self.filer, 'filer-agent'))
        self.assertEqual(status, 400)
