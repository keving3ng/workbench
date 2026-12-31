import unittest
from unittest import mock

import test_routine_documents

from workbench.errors import Problem

BOT = 'bullpen'
MAC = 'claude-mac'
ANSWER = {'message_id': 'cmsg_01FXQRE46CReqFacxfsLHjMZ', 'words': 'leave it', 'question': 'Close it?'}
ON_KEVIN = {'cause': 'custom', 'reason': 'Ask', 'check_after': 2e9, 'resolution': {'owner': 'user', 'action': 'Answer'}}


class OwnDuplicateSecurityTicketBench442(unittest.TestCase):
    setUp = test_routine_documents.RoutineDocuments.setUp

    def filed(self, actor: str = BOT, authenticated: bool = True, **fields) -> str:
        task = {'project_id': 'app', 'title': 'Leak', 'labels': ['security'], **fields}
        return self.store.create_task(task, actor, authenticated=authenticated)['id']

    def update(self, key: str, actor: str = BOT, authenticated: bool = True, **change) -> dict:
        change = {'version': self.store.detail(key)['version'], **change}
        return self.store.update_task(key, change, actor, '', authenticated=authenticated)

    def cancel(self, key: str, original: str, **by) -> dict:
        outcome = {'resolution': 'duplicate', 'reason': f'Duplicate of {original}'}
        return self.update(key, status='cancelled', cancellation=outcome, **by)

    def sql(self, statement: str, *values: str) -> None:
        with self.store.transaction() as db:
            db.execute(statement, values)

    def refused(self, key: str, original: str, because: str, **by) -> None:
        with self.assertRaisesRegex(Problem, because):
            self.cancel(key, original, **by)
        self.assertNotEqual(self.store.detail(key)['status'], 'cancelled')

    def test_an_agent_closes_its_own_duplicate_and_kevin_can_reopen_it(self) -> None:
        original = self.filed()
        duplicate = self.filed(labels=['security', 'no-bullpen'])
        waiting = self.filed(labels=[], depends_on=[duplicate])
        self.assertEqual(self.cancel(duplicate, original)['status'], 'cancelled')
        kept = self.store.detail(original)
        self.assertEqual((kept['status'], kept['labels']), ('ready', ['security']))
        self.assertEqual(self.store.detail(waiting)['depends_on'], [original])
        record = self.store.detail(duplicate)
        self.assertEqual(record['cancellation']['reason'], f'Duplicate of {original}')
        self.update(duplicate, 'human', status='ready')
        self.refused(duplicate, original, 'Kevin has acted')

    def test_every_limit_keeps_the_ticket_for_kevin(self) -> None:
        def blocked_then_freed(key: str) -> None:
            with mock.patch('workbench.store.refuse_agent_kevin_blocker'):
                self.update(key, status='blocked', blocker=ON_KEVIN)
            self.update(key, status='ready')

        def sent_to_review(key: str) -> None:
            token = self.store.claim({}, BOT, key)['claim_token']
            sent = {'version': self.store.detail(key)['version'], 'status': 'review', 'result': 'x',
                    'review_reason': 'security_close'}
            self.store.update_task(key, sent, BOT, token, authenticated=True)

        def held_then_lifted(key: str) -> None:
            hold = {'task_id': key, 'reason': 'Stop', 'telegram_user_id': 1}
            self.store.place_kevin_hold(hold, 'leon')
            self.store.lift_kevin_hold({**hold, 'version': self.store.detail(key)['version']}, 'leon')

        def decided(key: str) -> None:
            decision = {'task_id': key, 'what': 'Close?', 'outcome': 'No', 'closes': False}
            self.store.add_decision(decision, 'human', True, None)

        def documented(key: str) -> None:
            self.store.save_document({'task_id': key, 'title': 'Note', 'content': 'x', 'kind': 'proposal'}, BOT)

        def has_its_own_duplicate(key: str) -> None:
            self.cancel(self.filed(), key)

        involved = 'Kevin has acted'
        touched = (
            (lambda key: self.store.comment(key, {'body': 'Hm'}, 'human'), involved),
            (lambda key: self.store.report_answer(key, ANSWER, MAC, MAC), involved),
            (lambda key: self.update(key, 'human', priority=0), involved),
            (blocked_then_freed, involved), (sent_to_review, 'out of review'), (held_then_lifted, involved),
            (decided, involved), (documented, involved),
            (lambda key: self.sql("DELETE FROM events WHERE task_id=? AND kind='created'", key), involved),
            (lambda key: self.sql("UPDATE events SET body='broken' WHERE task_id=?", key), involved),
            (lambda key: self.update(key, 'codex', title='Other'), 'edited by someone else'),
            (has_its_own_duplicate, 'itself the original'),
        )
        for index, (touch, because) in enumerate(touched):
            with self.subTest(index=index, because=because):
                original, duplicate = self.filed(), self.filed()
                touch(duplicate)
                self.refused(duplicate, original, because)

        original = self.filed()
        finished = self.filed()
        self.update(finished, 'human', status='done', result='Fixed')
        cancelled = self.filed()
        self.cancel(cancelled, original)
        mine = self.filed()
        for name, duplicate, target, because, by in (
            ('another agent filed it', self.filed('codex'), original, 'did not file', {}),
            ('Kevin filed it', self.filed('human'), original, 'did not file', {}),
            ('filed without a token', self.filed(authenticated=False), original, 'did not file', {}),
            ('closed without a token', mine, original, 'no agent token', {'authenticated': False}),
            ('another held label', self.filed(labels=['security', 'needs-kevin']), original, 'also carries', {}),
            ('original done', mine, finished, 'not open', {}),
            ('original already a duplicate', mine, cancelled, 'not open', {}),
            ('original missing', mine, 'APP-999', 'exactly one', {}),
            ('itself', mine, mine, 'exactly one', {}),
            ('two originals', mine, f'{original} and {finished}', 'exactly one', {}),
            ('original lacks the label', mine, self.filed(labels=[]), 'does not carry security', {}),
        ):
            with self.subTest(name):
                self.refused(duplicate, target, because, **by)
        with self.subTest('not a duplicate resolution'), self.assertRaisesRegex(Problem, 'only Kevin closes'):
            self.update(mine, status='cancelled', cancellation={'resolution': 'wont_do', 'reason': original})
        with self.subTest('held label that is not security'), self.assertRaisesRegex(Problem, 'waiting on Kevin'):
            self.cancel(self.filed(labels=['human-step']), original)
        self.assertEqual(self.cancel(mine, original, actor='human')['status'], 'cancelled')

    def test_security_scan_rewriting_a_duplicate_does_not_free_the_original(self) -> None:
        original, elsewhere = self.filed(), self.filed()
        duplicate = self.filed()
        self.cancel(duplicate, original)
        rewritten = {'resolution': 'duplicate', 'reason': f'Duplicate of {elsewhere}'}
        by_kevin = self.filed()
        self.update(by_kevin, 'human', status='cancelled', cancellation={'resolution': 'wont_do', 'reason': 'No'})
        plain = self.filed(labels=[])
        self.cancel(plain, original)
        for key, outcome in ((duplicate, rewritten), (duplicate, None), (by_kevin, rewritten), (plain, rewritten)):
            with self.subTest(key=key, outcome=outcome), self.assertRaisesRegex(Problem, 'Only Kevin changes'):
                self.update(key, cancellation=outcome)
        self.update(duplicate, result='Note')
        self.update(duplicate, status='ready')
        self.refused(original, elsewhere, 'itself the original')
        self.update(plain, 'human', cancellation=rewritten)
        self.refused(original, elsewhere, 'itself the original')

    def test_review_labels_that_are_kevins_and_dependants_that_would_lose_their_wait_refuse(self) -> None:
        for label in ('needs-kevin-security', 'needs-kevin: security call', 'security-hold', 'pre-security',
                      'money', 'privacy', 'held:kevin', 'destructive'):
            for labels in (['security', label], ['security-review', label]):
                with self.subTest(labels=labels), self.assertRaises(Problem):
                    self.cancel(self.filed(labels=labels), self.filed(labels=labels))
        with self.subTest('a needs-kevin label alone'), self.assertRaises(Problem):
            labels = ['needs-kevin-security']
            self.cancel(self.filed(labels=labels), self.filed(labels=labels))
        family = ['security', 'security-core', 'security-review']
        self.assertEqual(self.cancel(self.filed(labels=family), self.filed(labels=family))['status'], 'cancelled')
        original, duplicate = self.filed(), self.filed()
        waiting = self.filed('human', labels=[])
        token = self.store.claim({}, BOT, waiting)['claim_token']
        wait = {'check_after': 2e9, 'reason': 'Running', 'metric': 'errors'}
        change = {'version': self.store.detail(waiting)['version'], 'status': 'waiting_for_results', 'waiting': wait}
        self.store.update_task(waiting, change, BOT, token)
        self.update(waiting, 'human', depends_on=[duplicate])
        self.refused(duplicate, original, f'{waiting} depends on it')

    def test_security_scan_an_original_named_in_non_ascii_letters_stays_guarded(self) -> None:
        self.store.save_project({'id': 'is', 'name': 'Is'}, 'human')
        original = self.filed(project_id='is')
        self.cancel(self.filed(project_id='is'), '\u0131\u017f-1')
        self.assertEqual(original, 'IS-1')
        self.refused(original, self.filed(project_id='is'), 'itself the original')
