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
        with self.store.transaction() as db:
            db.execute('DROP TABLE permissions')
        type(self.store)(self.store.path)
        self.assertEqual(self.answer_for(), 'ask')

    def test_the_later_word_wins_whatever_order_it_is_confirmed_in(self) -> None:
        self.confirmed(effect='deny', said_at=2000)
        self.confirmed(said_at=1000)
        self.assertEqual(self.answer_for(), 'no')
        self.confirmed(said_at=3000)
        self.confirmed(effect='deny', said_at=2500)
        self.assertEqual(self.answer_for(), 'no')
        latest = self.confirmed(said_at=3000)
        self.assertEqual(self.answer_for(), 'yes')
        self.assertEqual(self.decide(latest, 'revoke', self.approver, 'approver-agent', base.KEVIN_TELEGRAM_ID), 200)
        self.assertEqual(self.answer_for(), 'ask')

    def ask(self, status: int = 201, **changes: object) -> dict:
        ticket = self.store.create_task({'project_id': 'app', 'title': 'Work', 'status': 'ready'}, 'filer-agent', '')
        claim = self.store.claim({}, 'filer-agent', ticket['id'])
        options = [{'label': 'Yes', 'effect': 'proceed', 'rule': 'allow'}, {'label': 'Once', 'effect': 'proceed'},
                   {'label': 'No', 'rule': 'deny'}]
        body = {'task_id': ticket['id'], 'claim_token': claim['claim_token'], 'what': 'Push it?', 'why': 'Ready.',
                'recommendation': 'Yes', 'kind': 'access_or_login', 'action': 'push', 'target': 'app',
                'options': options, **changes}
        got, _, filed = self.call('POST', '/api/boardroom/questions', body, self.as_token(self.filer, 'filer-agent'))
        self.assertEqual(got, status, filed)
        return filed

    def test_only_kevins_tap_on_a_marked_button_sets_the_rule_and_then_the_question_is_refused(self) -> None:
        filed = self.ask()
        self.assertIn('push on app', filed['body']['why'])
        self.assertEqual([option['label'] for option in filed['body']['options']],
                         ['Always allow', 'Once', 'Never allow'])
        self.call('POST', f'/api/boardroom/questions/{filed["id"]}/confirm',
                  {'version': 1, 'decision': 'confirm', 'reason': 'Real'},
                  self.as_token(self.reviewer, 'reviewer-agent'))
        answer = {'version': 1, 'outcome': 'Always allow'}
        for token, agent, telegram_id, status, known in (
            (self.filer, 'filer-agent', base.KEVIN_TELEGRAM_ID, 403, 'ask'),
            (self.approver, 'approver-agent', None, 403, 'ask'),
            (self.approver, 'approver-agent', '1', 403, 'ask'),
            (self.approver, 'approver-agent', base.KEVIN_TELEGRAM_ID, 200, 'yes'),
        ):
            with self.subTest(agent=agent, telegram_id=telegram_id):
                sent = answer if telegram_id is None else {**answer, 'telegram_user_id': telegram_id}
                got = self.call('POST', f'/api/boardroom/asks/{filed["id"]}/resolve', sent,
                                self.as_token(token, agent))[0]
                self.assertEqual((got, self.answer_for('push', 'app')), (status, known))
        self.assertIn('PERM-', str(self.ask(409, what='Push again?')))
        for kind in ('hands_on', 'money_or_player_data', 'destructive_or_first_publish'):
            self.ask(what=f'{kind}?', kind=kind, options=[{'label': 'Done'}, {'label': 'No'}])
        self.confirmed(action='merge', target='app', conditions='after tests')
        self.ask(409, action='merge')

    def test_an_always_ask_action_or_a_mismatched_button_cannot_set_an_allow_rule(self) -> None:
        status, _, _ = self.call('POST', '/api/permissions', self.rule(action='jonas_install'),
                                 self.as_token(self.filer, 'filer-agent'))
        self.assertEqual(status, 400)
        refused = {'action': 'jonas_install'}, {'action': None, 'target': None}, {'kind': 'product_direction'}, {
            'options': [{'label': 'Yes', 'rule': 'allow'}, {'label': 'No'}]}, {
            'options': [{'label': 'Do not', 'effect': 'proceed', 'rule': 'allow'}, {'label': 'No'}]}, {
            'options': [{'label': 'Yes', 'effect': 'proceed', 'rule': 'allow'}, {'label': 'No'}]}, {
            'options': [{'label': '- "Never-allow"'}, {'label': 'No'}]}, {'kind': 'money_or_player_data'}, {
            'options': [{'label': 'Yes', 'rule': 'allow', 'effect': 'proceed'}, {'label': 'No', 'effect': 'proceed'}]}
        for changes in refused:
            with self.subTest(changes=changes):
                self.ask(400, **changes)
