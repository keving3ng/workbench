import json
import tempfile
import time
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
        self.addCleanup(self.directory.cleanup)
        self.store = Store(Path(self.directory.name) / 'db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.ticket = None
        self.claim = None
        self.new_ticket()

    def new_ticket(self) -> None:
        self.ticket = self.store.create_task({'project_id': 'app', 'title': 'Work', 'status': 'ready'}, 'worker', '')
        self.claim = self.store.claim({}, 'worker', self.ticket['id'])

    def body(self, **overrides) -> dict:
        return {'what': 'Rotate the Cloudflare key', 'why': 'The old key is in a log', 'recommendation': 'Rotate now',
            'kind': 'access_or_login', 'task_id': self.ticket['id'], 'options': options('Rotate now', 'Wait'),
            **overrides, }

    def file(self, body: dict | None = None, bearer: str = 'tok-a') -> dict:
        if body is None:
            self.new_ticket()
        return self.store.file_question(body or self.body(), 'filer', bearer, 'filer', self.claim['claim_token'])

    def confirm(self, ask_id: str, decision: str = 'confirm', bearer: str = 'tok-b') -> dict:
        return self.store.confirm_question(
            ask_id, {'version': 1, 'decision': decision, 'reason': 'Real'}, bearer, 'reviewer', 'reviewer', )

    def open_ids(self) -> list[str]:
        return [item['id'] for item in self.store.list_open_asks(human=True)]

    def test_bench_309_filed_question_is_hidden_until_another_token_confirms(self) -> None:
        ask = self.file()
        self.assertTrue(ask['body']['question'])
        self.assertIsNone(ask['body']['deadline'])
        self.assertEqual(self.open_ids(), [])
        self.assertEqual(self.confirm(ask['id'])['body']['decision'], 'confirm')
        self.assertEqual(self.open_ids(), [ask['id']])

    def test_bench_309_filing_drops_the_pending_label_since_no_agent_can_write_after_it(self) -> None:
        self.new_ticket()
        labelled = {'version': self.claim['version'], 'labels': ['ui', 'question-pending']}
        self.store.update_task(self.ticket['id'], labelled, 'worker', self.claim['claim_token'])
        self.file(self.body())
        self.assertEqual(self.store.detail(self.ticket['id'])['labels'], ['ui'])

    def test_bench_309_an_option_states_its_effect_and_refuses_unless_it_says_proceed(self) -> None:
        ask = self.file(self.body(options=[{'label': 'Go', 'effect': 'proceed'}, {'label': 'Wait'}]))
        shown = [(option['label'], option['effect']) for option in ask['body']['options']]
        self.assertEqual(shown, [('Go', 'proceed'), ('Wait', 'refuse')])
        with self.assertRaisesRegex(Problem, 'proceed or refuse'):
            bad = [{'label': 'a', 'effect': 'maybe'}, {'label': 'b'}]
            self.file(self.body(options=bad, task_id=self.fresh_ticket()))
        for twin in ('G\u202eo', 'G\u3164o\ufe0f'):
            with self.assertRaisesRegex(Problem, 'must differ'):
                self.file(self.body(options=options('Go', twin), task_id=self.fresh_ticket()))
        hidden = self.file(self.body(kind='product_direction', recommendation='Ro\u00adtate  now\x07',
                                     options=options('\uff32otate\u2066 now', 'Wait'), task_id=self.fresh_ticket()))
        shown = (hidden['body']['options'][0]['label'], hidden['body']['recommendation'])
        self.assertEqual(shown, ('Rotate now', 'Rotate now'))
        unseen = '\u115f\u1160\u3164\uffa0\u2800\u034f\ufe0f\U000e0100\ue000\U000e0002'
        for extra in ({'options': options(unseen, 'Wait')}, {'recommendation': unseen}):
            with self.assertRaisesRegex(Problem, 'up to'):
                self.file(self.body(task_id=self.fresh_ticket(), **extra))

    def test_bench_309_a_question_filed_without_effects_holds_only_on_a_refusal(self) -> None:
        for ending, status in (('No', 'blocked'), ('Rotate now', 'needs_spec'), ('withdraw', 'needs_spec'),
                               ('decline', 'needs_spec')):
            with self.subTest(ending):
                ask = self.file(self.body(what=ending, task_id=self.fresh_ticket()))
                body = {**ask['body'], 'options': [{'label': 'Rotate now'}, {'label': 'No'}]}
                with self.store.transaction() as db:
                    db.execute('UPDATE boardroom_records SET body = ? WHERE id = ?', (json.dumps(body), ask['id']))
                if ending == 'withdraw':
                    self.store.withdraw_question(ask['id'], 'filer', 'tok-a', 'found another way')
                else:
                    self.confirm(ask['id'], 'decline' if ending == 'decline' else 'confirm')
                if status == 'blocked' or ending == 'Rotate now':
                    self.store.approve_ask_from_telegram(AskResolution(ask['id'], 1, ending, 'kevin', None), '123')
                ticket = self.store.detail(self.ticket['id'])
                self.assertEqual((ticket['status'], bool(ticket['kevin_hold'])), (status, status == 'blocked'))

    def test_bench_309_a_lapsed_recommendation_holds_as_the_same_answer_would(self) -> None:
        rows = (('Ship', {'effect': 'proceed'}, False), ('Ship', {'effect': 'refuse'}, True), ('Ship', {}, True),
                ('Do not ship', {'effect': 'proceed'}, True))
        for label, effect, held in rows:
            with self.subTest(label=label, effect=effect):
                ticket_id = self.fresh_ticket()
                options_filed = [{'label': label, **effect}, {'label': 'Later'}]
                ask = self.file(self.body(what=f'Ship {ticket_id}', kind='product_direction', recommendation=label,
                                          options=options_filed))
                self.confirm(ask['id'])
                with self.store.transaction() as db:
                    self.store.take_recommendation(db, ask['id'], ask['body'])
                self.assertEqual(bool(self.store.detail(ticket_id)['kevin_hold']), held)

    def test_bench_309_filing_blocks_the_ticket_with_the_question_id_in_one_step(self) -> None:
        ask = self.file()
        ticket = self.store.detail(self.ticket['id'])
        self.assertEqual(ticket['status'], 'blocked')
        self.assertIn(ask['id'], ticket['blocker']['reason'])
        self.assertIsNone(ticket['claim_owner'])

    def test_bench_309_filing_token_cannot_confirm_its_own_question(self) -> None:
        ask = self.file()
        for bearer in ('tok-a', ''):
            with self.subTest(bearer=bearer), self.assertRaises(Problem) as raised:
                self.confirm(ask['id'], bearer=bearer)
            self.assertEqual(raised.exception.status, 403)
        self.assertEqual(self.open_ids(), [])

    def test_bench_309_same_agent_or_a_prefix_sibling_cannot_confirm(self) -> None:
        for confirmer in ('filer', 'filer-2', 'FILER-1', 'filer ', 'unknown', ''):
            ask = self.file()
            with self.subTest(confirmer=confirmer), self.assertRaises(Problem) as raised:
                self.store.confirm_question(ask['id'], {'version': 1, 'decision': 'confirm', 'reason': 'Real'},
                                            'tok-b', confirmer, confirmer)
            self.assertEqual(raised.exception.status, 403)
        self.assertEqual(self.open_ids(), [])

    def test_bench_309_filing_needs_a_bearer_and_an_active_claim_on_the_ticket(self) -> None:
        with self.assertRaises(Problem) as no_bearer:
            self.store.file_question(self.body(), 'filer', '', '', self.claim['claim_token'])
        self.assertEqual(no_bearer.exception.status, 403)
        with self.assertRaises(Problem) as wrong_claim:
            self.store.file_question(self.body(), 'filer', 'tok-a', 'filer', 'not-the-claim')
        self.assertEqual(wrong_claim.exception.status, 403)
        with self.assertRaises(Problem) as missing_ticket:
            self.store.file_question(self.body(task_id='APP-999'), 'filer', 'tok-a', 'filer', self.claim['claim_token'])
        self.assertEqual(missing_ticket.exception.status, 404)
        with self.assertRaises(Problem) as unnamed:
            self.store.file_question(self.body(), 'filer', 'tok-a', 'unknown', self.claim['claim_token'])
        self.assertEqual(unnamed.exception.status, 403)

    def test_bench_309_a_different_agent_family_can_confirm(self) -> None:
        ask = self.file()
        confirmed = self.store.confirm_question(ask['id'], {'version': 1, 'decision': 'confirm', 'reason': 'Real'},
                                                'tok-z', 'bullpen-check', 'bullpen-check')
        self.assertEqual(confirmed['body']['decision'], 'confirm')

    def test_bench_309_replaying_an_answer_does_not_repeat_the_ticket_change(self) -> None:
        ask = self.file()
        self.confirm(ask['id'])
        request = AskResolution(ask['id'], 1, 'Wait', 'kevin', None)
        self.store.approve_ask_from_telegram(request, '123')
        self.store.approve_ask_from_telegram(request, '123')
        comments = [event['body'] for event in self.store.detail(self.ticket['id'])['events']
                    if event['body'] == 'Kevin answered, holds the ticket: Wait']
        self.assertEqual(len(comments), 1)

    def test_bench_309_declined_question_never_appears_and_is_decided_once(self) -> None:
        ask = self.file()
        self.confirm(ask['id'], decision='decline')
        self.assertEqual(self.open_ids(), [])
        with self.assertRaises(Problem) as raised:
            self.confirm(ask['id'], bearer='tok-c')
        self.assertEqual(raised.exception.status, 409)

    def test_bench_309_web_and_off_option_answers_are_refused(self) -> None:
        ask = self.file()
        self.confirm(ask['id'])
        with self.assertRaises(Problem) as raised:
            self.store.resolve_request(AskResolution(ask['id'], 1, 'Rotate now', 'kevin', None), human=True)
        self.assertEqual(raised.exception.status, 403)
        with self.assertRaises(Problem) as outside:
            self.store.approve_ask_from_telegram(AskResolution(ask['id'], 1, 'approved', 'kevin', None), '123')
        self.assertEqual(outside.exception.status, 400)
        self.assertEqual(self.open_ids(), [ask['id']])

    def test_bench_309_telegram_answer_chooses_an_option_and_closes_the_question(self) -> None:
        ask = self.file()
        self.confirm(ask['id'])
        resolution = self.store.approve_ask_from_telegram(AskResolution(ask['id'], 1, 'Wait', 'kevin', None), '123')
        self.assertEqual((resolution['body']['outcome'], self.open_ids()), ('Wait', []))
        self.assertEqual([d['outcome'] for d in self.store.detail(self.ticket['id'])['decisions']],
                         ['Wait'])
        self.assertTrue(self.store.detail(self.ticket['id'])['kevin_hold'])
        self.reclaim()
        self.assertRaisesRegex(Problem, 'already decided', self.file, self.body())

    def test_bench_309_only_an_option_marked_proceed_leaves_the_ticket_unheld(self) -> None:
        for label, effect, held in (('Rebuild the old container and go', 'proceed', False),
                                    ('Stop the old container and go', 'proceed', True), ('No', 'proceed', True),
                                    ('Yes', 'refuse', True), ('Rotate now', None, True)):
            with self.subTest(label=label, effect=effect):
                option = {'label': label, **({'effect': effect} if effect else {})}
                body = self.body(what=label, options=[option, {'label': 'Other'}], task_id=self.fresh_ticket())
                ask = self.file(body)
                self.assertEqual(ask['body']['options'][0]['effect'], effect or 'refuse')
                self.confirm(ask['id'])
                self.store.approve_ask_from_telegram(AskResolution(
                    ask['id'], 1, ask['body']['options'][0]['label'], 'kevin', None), '123')
                ticket = self.store.detail(self.ticket['id'])
                expected = ('blocked', True) if held else ('needs_spec', False)
                self.assertEqual((ticket['status'], bool(ticket['kevin_hold'])), expected)
                answered = f'Kevin answered, {"holds the ticket" if held else "goes ahead"}: {label}'
                self.assertEqual([decision['effect'] for decision in ticket['decisions']],
                                 ['refuse' if held else 'proceed'])
                self.assertIn(answered, [event['body'] for event in ticket['events']])

    def reclaim(self) -> None:
        version = self.store.detail(self.ticket['id'])['version']
        self.store.update_task(self.ticket['id'], {'version': version, 'status': 'ready'}, 'human', '')
        self.claim = self.store.claim({}, 'worker', self.ticket['id'])

    def test_bench_309_question_block_is_not_expired_after_a_day(self) -> None:
        ask = self.file()
        self.confirm(ask['id'])
        self.assertEqual(self.store.expire_blocks(time.time() + 2 * 86400), [])
        self.assertEqual(self.store.detail(self.ticket['id'])['status'], 'blocked')

    def test_bench_309_answer_does_not_touch_a_ticket_blocked_for_another_reason(self) -> None:
        ask = self.file()
        self.confirm(ask['id'])
        blocker = {'cause': 'user_input', 'reason': 'Unrelated', 'resolution': {'owner': 'agent', 'action': 'x'}}
        with self.store.transaction() as db:
            db.execute("UPDATE tasks SET blocker=? WHERE id=?", (json.dumps(blocker), self.ticket['id']))
        self.store.approve_ask_from_telegram(AskResolution(ask['id'], 1, 'Wait', 'kevin', None), '123')
        self.assertEqual(self.store.detail(self.ticket['id'])['status'], 'blocked')

    def test_bench_309_open_question_ticket_cannot_be_edited_claimed_or_marked_done(self) -> None:
        self.file()
        ticket = self.store.detail(self.ticket['id'])
        with self.assertRaises(Problem) as edit:
            self.store.update_task(self.ticket['id'], {'version': ticket['version'], 'status': 'ready'}, 'worker', '')
        self.assertEqual(edit.exception.status, 409)
        with self.assertRaises(Problem) as claim:
            self.store.claim({}, 'worker-2', self.ticket['id'])
        self.assertEqual(claim.exception.status, 409)
        with self.assertRaises(Problem) as done:
            self.store.complete_user_action(self.ticket['id'], {'version': ticket['version'], 'note': 'done'},
                                            'kevin', human=True)
        self.assertEqual(done.exception.status, 409)

    def test_bench_309_claim_holder_family_cannot_confirm_the_question_it_was_filed_under(self) -> None:
        ask = self.file()
        with self.assertRaises(Problem) as refused:
            self.store.confirm_question(
                ask['id'], {'version': 1, 'decision': 'confirm', 'reason': 'Real'}, 'tok-c', 'worker-b', 'worker-b', )
        self.assertEqual(refused.exception.status, 403)

    def test_bench_309_filing_agent_can_withdraw_and_the_ticket_goes_back(self) -> None:
        ask = self.file()
        self.store.withdraw_question(ask['id'], 'filer', 'tok-a', 'found another way')
        ticket = self.store.detail(self.ticket['id'])
        self.assertEqual((ticket['status'], ticket['blocker']), ('needs_spec', None))
        self.assertEqual(self.open_ids(), [])
        with self.assertRaisesRegex(Problem, 'waits on Kevin'):
            self.store.agent_close(ticket['id'], {'version': ticket['version'], 'outcome': 'done'},
                                   'claude-mac', 'claude-mac')
        with self.assertRaises(Problem) as answered:
            self.store.approve_ask_from_telegram(AskResolution(ask['id'], 1, 'Wait', 'kevin', None), '123')
        self.assertEqual(answered.exception.status, 409)
        with self.assertRaises(Problem) as confirmed:
            self.confirm(ask['id'])
        self.assertEqual(confirmed.exception.status, 409)

    def test_bench_309_other_token_cannot_withdraw_a_question(self) -> None:
        ask = self.file()
        with self.assertRaises(Problem) as refused:
            self.store.withdraw_question(ask['id'], 'reviewer', 'tok-b', 'nope')
        self.assertEqual(refused.exception.status, 403)

    def test_bench_309_unconfirmed_question_is_withdrawn_after_a_day_and_confirmed_one_stays(self) -> None:
        unconfirmed = self.file()
        self.new_ticket()
        confirmed = self.file()
        self.confirm(confirmed['id'])
        withdrawn = self.store.withdraw_stale_questions(time.time() + 2 * 86400)
        self.assertEqual(withdrawn, [unconfirmed['id']])
        self.assertIn(confirmed['id'], self.open_ids())

    def test_bench_309_same_question_within_a_week_needs_a_new_reason(self) -> None:
        ask = self.file()
        self.store.withdraw_question(ask['id'], 'filer', 'tok-a', 'found another way')
        self.reclaim()
        with self.assertRaises(Problem) as repeated:
            self.file(self.body())
        self.assertEqual(repeated.exception.status, 409)
        self.file(self.body(why='A different reason'))

    def test_bench_309_declined_question_cannot_be_refiled_within_a_week(self) -> None:
        ask = self.file()
        self.confirm(ask['id'], 'decline')
        self.reclaim()
        with self.assertRaises(Problem) as repeated:
            self.file(self.body())
        self.assertEqual(repeated.exception.status, 409)

    def test_bench_309_kevin_edit_with_a_stale_version_keeps_the_question(self) -> None:
        ask = self.file()
        self.confirm(ask['id'])
        with self.assertRaises(Problem):
            self.store.update_task(
                self.ticket['id'], {'version': 0, 'title': 'New', 'settle_open_question': True}, 'kevin', '', )
        self.assertEqual(self.store.detail(self.ticket['id'])['status'], 'blocked')
        self.assertIn(ask['id'], self.open_ids())

    def test_bench_309_kevin_edit_settles_a_confirmed_question(self) -> None:
        ask = self.file()
        self.confirm(ask['id'])
        ticket = self.store.detail(self.ticket['id'])
        edit = {'version': ticket['version'], 'title': 'New', 'settle_open_question': True}
        self.store.update_task(self.ticket['id'], edit, 'kevin', '')
        after = self.store.detail(self.ticket['id'])
        self.assertEqual((after['title'], after['status']), ('New', 'needs_spec'))
        self.assertNotIn(ask['id'], self.open_ids())
        self.new_ticket()
        self.confirm(self.file()['id'])
        form = self.store.detail(self.ticket['id'])
        self.store.update_task(self.ticket['id'], {
            'version': form['version'], 'status': 'blocked', 'blocker': form['blocker'], 'settle_open_question': True,
        }, 'kevin', '')
        self.assertEqual(self.store.detail(self.ticket['id'])['status'], 'needs_spec')

    def test_bench_309_refile_window_starts_at_closing_not_filing(self) -> None:
        ask = self.file()
        self.confirm(ask['id'])
        with self.store.transaction() as db:
            db.execute("UPDATE boardroom_records SET created_at = created_at - ? WHERE id = ?", (8 * 86400, ask['id']))
        self.store.approve_ask_from_telegram(AskResolution(ask['id'], 1, 'Wait', 'kevin', None), '123')
        self.reclaim()
        with self.assertRaises(Problem) as repeated:
            self.file(self.body())
        self.assertEqual(repeated.exception.status, 409)

    def test_bench_309_one_question_at_a_time_money_first(self) -> None:
        first = self.file(self.body(what='Lower priority'))
        self.new_ticket()
        money = self.file(self.body(what='Refund a player', kind='money_or_player_data'), bearer='tok-c')
        self.confirm(first['id'])
        self.confirm(money['id'])
        self.assertEqual(self.open_ids(), [money['id']])

    def test_bench_309_only_a_product_question_takes_its_recommendation_after_three_days(self) -> None:
        cases = [('product_direction', True), ('money_or_player_data', False), ('access_or_login', False),
                 ('destructive_or_first_publish', False), ('hands_on', False)]
        for kind, lapses in cases:
            with self.subTest(kind):
                chosen = [{'label': 'Rotate now', 'effect': 'proceed'}, {'label': 'Later'}]
                ask = self.file(self.body(what=f'Choose for {kind}', kind=kind, task_id=self.fresh_ticket(),
                                          options=chosen))
                self.confirm(ask['id'])
                later = time.time() + 4 * 24 * 3600
                self.assertEqual(self.store.take_lapsed_recommendations(later), [], 'never shown to him')
                self.assertEqual(self.open_ids(), [ask['id']])
                self.assertEqual(self.store.take_lapsed_recommendations(later), [], 'only a token fetched it')
                self.store.list_open_asks(human=True, seen_by_kevin=True)
                self.assertEqual(self.store.take_lapsed_recommendations(), [])
                if lapses:
                    money = self.file(self.body(what='Pay', kind='money_or_player_data', task_id=self.fresh_ticket()),
                                      bearer='tok-c')
                    self.confirm(money['id'])
                    self.assertEqual(self.store.take_lapsed_recommendations(later), [], 'hidden behind another')
                    self.store.withdraw_question(money['id'], 'human', None, 'next case')
                    self.assertEqual(self.store.take_lapsed_recommendations(later), [], 'the clock restarts')
                    self.store.list_open_asks(human=True, seen_by_kevin=True)
                self.assertEqual(ask['id'] in self.store.take_lapsed_recommendations(later), lapses)
                if lapses:
                    ticket = self.store.detail(ask['body']['task_id'])
                    self.assertEqual((ticket['status'], ticket['decisions']), ('needs_spec', []))
                else:
                    self.store.withdraw_question(ask['id'], 'human', None, 'next case')
        with self.assertRaisesRegex(Problem, 'up to 1000'):
            self.file(self.body(why='x' * 1001, task_id=self.fresh_ticket()))
        with self.assertRaisesRegex(Problem, 'option labels'):
            self.file(self.body(kind='product_direction', recommendation='Either', task_id=self.fresh_ticket()))

    def fresh_ticket(self) -> str:
        self.new_ticket()
        return self.ticket['id']

    def kevin_ticket_ids(self) -> list[str]:
        return [item['id'] for item in self.store.your_actions({'project_id': 'app'})['items']]

    def test_bench_309_unconfirmed_question_is_in_no_view_for_kevin(self) -> None:
        self.file()
        self.assertEqual(self.store.detail(self.ticket['id'])['blocker']['resolution']['owner'], 'agent')
        self.assertEqual(self.kevin_ticket_ids(), [])
        self.assertEqual(self.open_ids(), [])

    def test_bench_309_confirmed_question_moves_the_ticket_to_kevin(self) -> None:
        ask = self.file()
        self.confirm(ask['id'])
        self.assertEqual(self.store.detail(self.ticket['id'])['blocker']['resolution']['owner'], 'user')
        self.assertEqual(self.kevin_ticket_ids(), [self.ticket['id']])

    def test_bench_309_declined_question_hands_the_ticket_back_and_reaches_no_one(self) -> None:
        ask = self.file()
        self.confirm(ask['id'], decision='decline')
        ticket = self.store.detail(self.ticket['id'])
        self.assertEqual(ticket['status'], 'needs_spec')
        self.assertIsNone(ticket['blocker'])
        self.assertEqual(self.kevin_ticket_ids(), [])
        self.assertIn(f'Question {ask["id"]} declined: Real', [event['body'] for event in ticket['events']])

    def test_bench_309_invalid_questions_are_refused(self) -> None:
        invalid = [
            self.body(kind='nonsense'), self.body(options=options('only one')), self.body(options=options(*['a'] * 5)),
            self.body(options=[{'label': ' '}, {'label': 'b'}]),
            self.body(options=[{'label': 'a', 'next': 'nowhere'}, {'label': 'b'}]),
            self.body(options=options('a', 'a')), self.body(recommendation=''), self.body(task_id=''),
            self.body(what=None), ]
        for body in invalid:
            with self.subTest(body=body), self.assertRaises(Problem):
                self.file(body)
        self.assertEqual(self.store.list_open_asks(human=True), [])
