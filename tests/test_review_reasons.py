import itertools
import sqlite3
import unittest
from unittest.mock import patch

import test_http
import test_store_regressions
from proof_fixture import good_proof
from session_fixture import signed_in

from workbench.store import Problem

DAY = 24 * 3600
USER_BLOCKER = {'cause': 'user_input', 'reason': 'Needs a DNS record',
    'resolution': {'owner': 'user', 'action': 'Add the record', 'user_action': '1. Open Cloudflare\n2. Add CNAME'}}

SHOWN_AS_HELD = {'needs-kevin': ['needs-kevin'], 'human-signoff': ['human-signoff'],
                 'Security Review': ['security-review'], 'Human_Only': ['human-only'], 'bug': []}
DONE = {'status': 'done', 'result': 'x', 'retroactive_reason': 'Old'}
DROP = {'status': 'cancelled', 'cancellation': {'resolution': 'wont_do', 'reason': 'No'}}

class ReviewReasonsBench145(unittest.TestCase):
    setUp = test_store_regressions.StoreCase.setUp

    def start(self, **fields) -> tuple[str, str]:
        task = self.store.create_task({'project_id': 'app', 'title': 'Work', 'status': 'ready', **fields}, 'human')
        return task['id'], self.store.claim({}, 'agent', task['id'])['claim_token']

    def update(self, key: str, actor: str = 'agent', token: str = '', authenticated: bool = False, **fields) -> dict:
        body = {'version': self.store.detail(key)['version'], **fields}
        return self.store.update_task(key, body, actor, token, authenticated=authenticated)

    def submit(self, key: str, token: str, **fields) -> dict:
        return self.update(key, token=token, status='review', result='Findings attached.', **fields)

    def read_as_held(self, label: str) -> tuple[list[str], list[str]]:
        key = self.held(label, 'ready')[0]
        listed = next(t for t in self.store.listing({'project_id': 'app'}) if t['id'] == key)
        return self.store.detail(key)['held_for_human'], listed['held_for_human']

    def held(self, label: str, status: str) -> tuple[str, str]:
        if status == 'ready':
            task = {'project_id': 'app', 'title': 'Held', 'status': 'ready', 'labels': [label]}
            return self.store.create_task(task, 'human')['id'], ''
        key, token = self.start(labels=[label])
        if status == 'review':
            self.submit(key, token, review_reason='decision', reason='Ship it?')
        return key, '' if status == 'review' else token

    def assert_kept(self, key: str, token: str, change: dict) -> None:
        before = self.store.detail(key)
        with self.assertRaises(Problem) as raised:
            self.update(key, token=token, **change)
        self.assertIn(before['labels'][0].lower(), raised.exception.message)
        self.assertNotIn('file_question', str(raised.exception.details))
        after = self.store.detail(key)
        self.assertEqual((after['status'], after['labels']), (before['status'], before['labels']))

    def submitted_document(self, key: str, token: str, actor: str = 'agent') -> dict:
        doc = self.store.save_document({'task_id': key, 'title': 'Findings', 'content': 'x', 'kind': 'research'},
                                       actor, token=token)
        return self.store.review_document(
            doc['id'], {'version': doc['version'], 'revision': 1, 'action': 'submit'}, actor, token
        )

    def refused(self, key: str, token: str, **fields) -> Problem:
        with self.assertRaises(Problem) as raised:
            self.submit(key, token, **fields)
        self.assertEqual(self.store.detail(key)['status'], 'in_progress')
        return raised.exception

    def test_decision_waits_in_review_with_its_question_and_needs_one(self) -> None:
        key, token = self.start()
        self.assertIn('question', self.refused(key, token, review_reason='decision').message)
        submitted = self.submit(key, token, review_reason='decision', reason='Build it now or after BENCH-9?')
        self.assertEqual((submitted['status'], submitted['auto_done']), ('review', False))
        queued = self.store.review_queue()[0]['task']
        self.assertEqual((queued['review_reason'], queued['review_question']),
                         ('decision', 'Build it now or after BENCH-9?'))
        withdrawn = self.update(key, status='ready', reason='Kevin answered in chat')
        self.assertEqual((withdrawn['review_reason'], withdrawn['review_question']), (None, None))

    def test_security_close_is_only_for_security_labelled_tickets(self) -> None:
        key, token = self.start()
        self.assertIn('security', self.refused(key, token, review_reason='security_close').message)
        key, token = self.start(labels=['security'])
        self.assertEqual(self.submit(key, token, review_reason='security_close')['review_reason'], 'security_close')

    def test_proposal_review_completes_an_investigation_with_a_submitted_document(self) -> None:
        cases = (('research', 'Survey caches'), ('proposal', 'Propose caching'), ('planned', 'Investigate: caching'))
        for work_type, title in cases:
            with self.subTest(work_type):
                key, token = self.start(work_type=work_type, title=title)
                self.assertIn('submit_document', self.refused(key, token, review_reason='proposal_review').message)
                self.store.save_document({'task_id': key, 'title': 'Findings', 'content': 'x', 'kind': 'research'},
                                         'agent', token=token)
                self.store.update_task(
                    key, {'version': self.store.detail(key)['version'], 'status': 'in_progress'}, 'agent', token)
                doc = self.store.detail(key)['documents'][0]
                with sqlite3.connect(self.path) as db:
                    db.execute("UPDATE documents SET status='approved' WHERE id=?", (doc['id'],))
                done = self.submit(key, token, review_reason='proposal_review')
                self.assertEqual(done['status'], 'done')
        key, token = self.start(title='Ship caching')
        self.assertIn('Investigate:', self.refused(key, token, review_reason='proposal_review').message)

    def test_agent_document_submit_closes_the_investigation_and_the_document_stays_the_human_gate(self) -> None:
        key, token = self.start(work_type='research')
        doc = self.submitted_document(key, token)
        task = self.store.detail(key)
        self.assertEqual(task['status'], 'done')
        self.assertIn(doc['id'], task['result'])
        self.assertIn('auto_done', [event['kind'] for event in task['events']])
        queue = self.store.review_queue()
        self.assertEqual([(item['kind'], item['key']) for item in queue], [('document', doc['id'])])
        changed = self.store.review_document(doc['id'],
            {'version': doc['version'], 'revision': 1, 'action': 'request_changes', 'feedback': 'Add costs'}, 'human',
            human=True)
        self.assertEqual(changed['status'], 'changes_requested')
        reopened = self.store.detail(key)
        self.assertEqual((reopened['status'], reopened['completed_at']), ('ready', None))

    def test_bench_145_an_unclaimed_document_submit_never_completes_an_investigation(self) -> None:
        key = self.store.create_task(
            {'project_id': 'app', 'title': 'Work', 'status': 'ready', 'work_type': 'research'}, 'human'
        )['id']
        self.submitted_document(key, '', actor='drive-by')
        task = self.store.detail(key)
        self.assertEqual((task['status'], task['review_reason']), ('review', 'proposal_review'))
        self.assertNotIn('auto_done', [event['kind'] for event in task['events']])

    def idle(self, actor: str) -> None:
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE events SET created_at=created_at-? WHERE actor=?', (DAY + 60, actor))
            db.execute('UPDATE tasks SET updated_at=updated_at-? WHERE updated_by=?', (DAY + 60, actor))

    def test_any_authenticated_agent_moves_a_review_whose_submitter_is_unknown_or_inactive(self) -> None:
        legacy = self.store.create_task({'project_id': 'app', 'title': 'Legacy'}, 'human')['id']
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE tasks SET status='review' WHERE id=?", (legacy,))
        idle_key, idle_token = self.start()
        self.submit(idle_key, idle_token, review_reason='decision', reason='Ship?')
        self.idle('agent')
        for key in (legacy, idle_key):
            with self.subTest(key):
                with self.assertRaises(Problem) as anonymous:
                    self.update(key, actor='sweeper', status='ready', reason='Stuck in review')
                self.assertEqual(anonymous.exception.status, 403)
                moved = self.update(key, actor='sweeper', authenticated=True, status='ready', reason='Stuck')
                self.assertEqual(moved['status'], 'ready')

    def test_bench_145_review_2_document_submit_names_this_cycles_submitter(self) -> None:
        key, token = self.start()
        self.submitted_document(key, token)
        with self.assertRaises(Problem) as fresh:
            self.update(key, actor='sweeper', authenticated=True, status='ready', reason='Stuck')
        self.assertEqual(fresh.exception.status, 403)
        self.update(key, status='ready', reason='Revising')
        token = self.store.claim({}, 'writer-two', key)['claim_token']
        doc = self.store.detail(key)['documents'][0]
        revised = self.store.save_document({'version': doc['version'], 'title': 'Findings', 'content': 'y'},
                                           'writer-two', doc['id'], token)
        self.store.review_document(
            doc['id'], {'version': revised['version'], 'revision': 2, 'action': 'submit'}, 'writer-two', token
        )
        with self.assertRaises(Problem) as earlier:
            self.update(key, actor='agent', authenticated=True, status='ready', reason='Mine')
        self.assertIn('writer-two', earlier.exception.message)

    def test_review_3_a_human_submitter_never_counts_as_stale(self) -> None:
        key = self.store.create_task({'project_id': 'app', 'title': 'Kevin asks'}, 'human')['id']
        self.update(key, actor='human', status='review', result='Waiting on me.')
        self.idle('human')
        with self.assertRaises(Problem) as raised:
            self.update(key, actor='sweeper', authenticated=True, status='ready', reason='Stuck')
        self.assertEqual(raised.exception.status, 403)

    def test_bench_145_review_1_held_labels_keep_every_review_exit_with_the_human(self) -> None:
        for reason in ('decision', 'proposal_review'):
            with self.subTest(reason):
                key, token = self.start(labels=['security'], work_type='research')
                self.assertIn('security_close', self.refused(key, token, review_reason=reason, reason='Q?').message)
        live = self.store.create_task({'project_id': 'app', 'title': 'Replacement'}, 'human')['id']
        key, token = self.start(labels=['human-step'])
        self.submit(key, token, review_reason='decision', reason='Run the migration?')
        exits = {'submitter withdraws': ('agent', {'status': 'ready', 'reason': 'Later'}),
            'superseded': ('agent', {'status': 'cancelled',
                                     'cancellation': {'resolution': 'superseded', 'reason': f'By {live}'}})}
        for name, (actor, change) in exits.items():
            with self.subTest(name), self.assertRaises(Problem) as raised:
                self.update(key, actor=actor, authenticated=True, **change)
            self.assertIn('human-step', raised.exception.message)
        self.store.save_document({'task_id': key, 'title': 'Notes', 'content': 'x'}, 'agent')
        self.assertEqual(self.store.detail(key)['status'], 'review')
        self.idle('agent')
        with self.assertRaises(Problem) as rescue:
            self.update(key, actor='sweeper', authenticated=True, status='ready', reason='Stuck')
        self.assertIn('human-step', rescue.exception.message)

    def test_bench_320_a_held_ticket_leaves_review_or_completes_only_by_a_human(self) -> None:
        done = {'status': 'done', 'result': 'Shipped.'}
        cancel = {'status': 'cancelled', 'cancellation': {'resolution': 'wont_do', 'reason': 'No'}}
        for label, change in (('decision', done), ('human-step', done), ('security', done), ('security', cancel)):
            key, token = self.start(labels=[label])
            answer = {'task_id': key, 'what': 'Close?', 'outcome': 'Yes', 'closes': label != 'human-step'}
            self.store.add_decision(answer, 'bullpen', False, '1')
            if label == 'decision':
                self.assertEqual(self.update(key, token=token, **change)['status'], 'done', 'BENCH-338')
                self.update(key, actor='human', status='ready')
                again = self.store.claim({}, 'agent', key)['claim_token']
                self.assert_kept(key, again, change)
                self.store.claim({'to_status': 'ready'}, 'agent', key, again, 'release')
                self.store.add_decision(answer, 'bullpen', False, '1')
                for status, blocker in (('blocked', USER_BLOCKER), ('ready', None)):
                    self.update(key, actor='human', status=status, blocker=blocker)
                self.assert_kept(key, self.store.claim({}, 'agent', key)['claim_token'], change)
            else:
                self.assert_kept(key, token, change)
        changes = {'withdraw': ('review', {'status': 'ready', 'reason': 'Later'}),
                   'strip in review': ('review', {'labels': []}), 'strip in progress': ('in_progress', {'labels': []}),
                   'submit': ('in_progress', {'status': 'review', 'result': good_proof('abc1234')}),
                   'complete': ('in_progress', done), 'review done': ('review', done),
                   'retroactive': ('ready', {**done, 'retroactive_reason': 'Old'})}
        for label in ('needs-kevin-deploy', 'Hold', 'human-step', 'human-only', 'security-core'):
            for name, (status, change) in changes.items():
                key, token = self.held(label, status)
                with self.subTest(f'{label}: {name}'):
                    self.assert_kept(key, token, change)
            key, token = self.held(label, 'in_progress')
            current = {'id': key, 'version': self.store.detail(key)['version'], 'claim_token': token, 'result': 'Done.'}
            with self.subTest(f'{label}: next_task'), self.assertRaises(Problem):
                self.store.next_task({'complete_current': current}, 'agent')
            investigation, token = self.start(labels=[label], work_type='research')
            self.submitted_document(investigation, token)
            with self.subTest(f'{label}: document submit'):
                self.assertEqual(self.store.detail(investigation)['status'], 'review')
        for label, held in SHOWN_AS_HELD.items():
            with self.subTest(f'bench_418 {label}'):
                self.assertEqual(self.read_as_held(label), (held, held))
            for actor, expected in (('agent', 'review'), ('human', 'ready')):
                key, _ = self.held(label, 'review')
                self.store.save_document({'task_id': key, 'title': 'Notes', 'content': 'x'}, actor)
                with self.subTest(f'{label}: {actor} saves a document'):
                    self.assertEqual(self.store.detail(key)['status'], expected)
            key, _ = self.held(label, 'review')
            self.assertEqual(self.update(key, actor='human', labels=[])['labels'], [])
            key, _ = self.held(label, 'ready')
            self.assertEqual(self.update(key, actor='human', **done)['status'], 'done')

    def test_review_4_only_a_human_makes_an_investigation_and_only_review_documents_close_one(self) -> None:
        key, token = self.start(title='Ship caching')
        for change in ({'title': 'Investigate: caching'}, {'work_type': 'research'}, {'work_type': 'proposal'}):
            with self.subTest(str(change)), self.assertRaises(Problem) as raised:
                self.update(key, token=token, **change)
            self.assertEqual(raised.exception.status, 403)
        key, token = self.start(work_type='research')
        doc = self.store.save_document({'task_id': key, 'title': 'Notes', 'content': 'x'}, 'agent', token=token)
        self.store.review_document(
            doc['id'], {'version': doc['version'], 'revision': 1, 'action': 'submit'}, 'agent', token)
        self.assertEqual(self.store.detail(key)['status'], 'review')

    def test_a_security_close_ticket_stays_with_the_human_when_its_submitter_is_gone(self) -> None:
        key, token = self.start(labels=['security'])
        self.submit(key, token, review_reason='security_close')
        self.idle('agent')
        with self.assertRaises(Problem) as raised:
            self.update(key, actor='sweeper', authenticated=True, status='ready', reason='Stuck')
        self.assertIn('security', raised.exception.message)

    def test_an_agent_cancels_as_superseded_only_naming_a_live_other_ticket(self) -> None:
        key, token = self.start()
        self.submit(key, token, review_reason='decision', reason='Keep?')
        live = self.store.create_task({'project_id': 'app', 'title': 'Replacement'}, 'human')['id']
        dropped = self.store.create_task({'project_id': 'app', 'title': 'Dropped', 'status': 'cancelled'}, 'human')
        self.store.save_project({'id': 'other', 'name': 'Other'}, 'human')
        elsewhere = self.store.create_task({'project_id': 'other', 'title': 'Elsewhere'}, 'human')['id']
        bad_reasons = {'no id': 'Replaced by newer work', 'itself': f'Replaced by {key}',
            'missing': 'Replaced by APP-999', 'cancelled': f"Replaced by {dropped['id']}",
            'security review: another project': f'Replaced by {elsewhere}'}
        for name, reason in bad_reasons.items():
            with self.subTest(name), self.assertRaises(Problem) as raised:
                self.update(key, authenticated=True, status='cancelled',
                            cancellation={'resolution': 'superseded', 'reason': reason})
            self.assertEqual(raised.exception.status, 400)
        superseded = {'resolution': 'superseded', 'reason': f'Replaced by {live}'}
        callers = {
            'security review: unauthenticated': ('agent', False), 'other agent, fresh submitter': ('sweeper', True)}
        for name, (actor, authenticated) in callers.items():
            with self.subTest(name), self.assertRaises(Problem) as raised:
                self.update(key, actor=actor, authenticated=authenticated, status='cancelled', cancellation=superseded)
            self.assertEqual(raised.exception.status, 403)
        with self.subTest('bench_435: Kevin has not answered'), self.assertRaises(Problem) as raised:
            self.update(key, authenticated=True, status='cancelled', cancellation=superseded)
        self.assertEqual(raised.exception.status, 403)
        answer = {'task_id': key, 'what': 'Keep?', 'outcome': 'No', 'closes': True}
        self.store.add_decision(answer, 'human', True, None)
        cancelled = self.update(key, authenticated=True, status='cancelled', cancellation=superseded)
        self.assertEqual(cancelled['status'], 'cancelled')

    def test_bench_433_a_block_kevin_set_moves_only_on_his_word(self) -> None:
        theirs = {**USER_BLOCKER, 'resolution': {'owner': 'agent', 'action': 'Do'}}
        words = ('Kevin moves it', 'reported answer', 'closing decision')
        changes = (DONE, DROP, {'status': 'ready'}, {'blocker': theirs}, {'blocker': {**theirs, 'cause': 'release'}})
        for cause, change, word in itertools.product(('user_input', 'release'), changes, words):
            key = self.held('bug', 'ready')[0]
            self.update(key, actor='human', status='blocked', blocker={**USER_BLOCKER, 'cause': cause})
            with self.subTest(f'bench_433 bench_441 {cause} {change}: {word}'):
                self.store.comment(key, {'body': '{"status": "ready", "to": "ready"}'}, 'agent')
                with self.assertRaisesRegex(Problem, 'on hold for himself'):
                    self.update(key, **change)
                self.update(key, actor=self.kevin_says(key, word), **change)
        key, due = self.held('bug', 'ready')[0], {'check_after': 2e9, 'reason': 'trial', 'metric': 'm'}
        self.update(key, actor='human', status='waiting_for_results', waiting=due)
        for end in (DONE, DROP):
            with self.subTest(f'bench_433 results wait: {end}'), self.assertRaisesRegex(Problem, 'on hold for'):
                self.update(key, **end)
        self.assertEqual(self.update(key, status='ready')['status'], 'ready')
        with self.subTest('bench_433 results wait: requeue, then finish'), self.assertRaises(Problem):
            self.update(key, **DONE)
        self.update(key, actor='human', status='waiting_for_results', waiting=due), self.store.return_due_results(3e9)
        with self.subTest('bench_433 results due'), self.assertRaisesRegex(Problem, 'on hold for'):
            self.update(key, status='ready')

    def kevin_says(self, key: str, word: str) -> str:
        if word == 'reported answer':
            said = {'message_id': 'cmsg_' + 'a' * 12, 'words': 'go', 'question': 'Go?'}
            self.store.report_answer(key, said, 'claude-mac', 'claude-mac')
        if word == 'closing decision':
            answer = {'task_id': key, 'what': 'Go?', 'outcome': 'Yes', 'closes': True}
            self.store.add_decision(answer, 'human', True, None)
        return 'human' if word == 'Kevin moves it' else 'agent'

    def test_bench_430_bench_438_an_open_question_to_kevin_keeps_an_agent_from_done(self) -> None:
        self.enterContext(patch('workbench.store.refuse_agent_kevin_blocker'))
        yes = {'what': 'Close?', 'outcome': 'Yes', 'closes': True}
        live = self.store.create_task({'project_id': 'app', 'title': 'Replacement'}, 'human')['id']
        superseded = {'resolution': 'superseded', 'reason': f'By {live}'}
        for name, early in (('bench_430: withdrawn review', False), ('bench_435: yes before the question', True)):
            key, token = self.start()
            if early:
                self.store.add_decision({**yes, 'task_id': key}, 'human', True, None)
            self.submit(key, token, review_reason='decision', reason='Ship?')
            if early:
                with self.subTest(f'{name}: superseded in review'), self.assertRaises(Problem):
                    self.update(key, authenticated=True, status='cancelled', cancellation=superseded)
            self.update(key, status='ready', reason='Later')
            for end in (DONE, DROP):
                with self.subTest(f'{name}: {end["status"]}'), self.assertRaises(Problem):
                    self.update(key, **end)
            token = self.store.claim({}, 'agent', key)['claim_token']
            with self.subTest(f'bench_431 {name}: claimed again'), self.assertRaisesRegex(Problem, "Kevin's decision"):
                self.update(key, token=token, **DONE)
            self.store.add_decision({**yes, 'task_id': key}, 'human', True, None)
            self.assertEqual(self.update(key, token=token, **DONE)['status'], 'done')
        key, token = self.start(labels=['needs-kevin'])
        self.store.add_decision({**yes, 'task_id': key}, 'human', True, None)
        self.store.claim({'to_status': 'blocked', 'blocker': USER_BLOCKER}, 'agent', key, token, 'release')
        with self.subTest('bench_438: yes spent by a new question'), self.assertRaises(Problem):
            self.update(key, **DONE)

    def test_bench_437_an_agent_cannot_drop_a_held_label_through_a_schedule(self) -> None:
        bare = {'labels': []}
        for label in ('needs-kevin', 'security'):
            every = {'kind': 'interval', 'hours': 6}
            data = {'project_id': 'app', 'title': label, 'labels': [label], 'recurrence': every}
            key = self.store.create_schedule(data, 'human')['id']
            writes = ((self.store.update_schedule, (bare, 'agent')),
                      (self.store.trigger_schedule, ('agent', None, bare)))
            for write, args in writes:
                with self.subTest(f'{label}: {write.__name__}'), self.assertRaisesRegex(Problem, 'Only a human'):
                    write(key, *args)
            self.assertEqual(self.store.update_schedule(key, bare, 'human')['labels'], [])

    def test_review_5_superseding_ids_may_hold_digits_and_underscores(self) -> None:
        self.store.save_project({'id': 'app_2', 'name': 'App 2'}, 'human')
        old = self.store.create_task({'project_id': 'app_2', 'title': 'Old'}, 'human')['id']
        new = self.store.create_task({'project_id': 'app_2', 'title': 'New'}, 'human')['id']
        superseded = {'resolution': 'superseded', 'reason': f'By {new}'}
        cancelled = self.update(old, status='cancelled', cancellation=superseded)
        self.assertEqual((new.split('-')[0], cancelled['status']), ('APP_2', 'cancelled'))

    def test_bench_145_security_review_proposal_review_never_closes_a_held_or_retitled_ticket(self) -> None:
        key, token = self.start(work_type='research', labels=['security'])
        self.submitted_document(key, token)
        held = self.store.detail(key)
        self.assertEqual((held['status'], held['review_reason']), ('review', 'security_close'),
                         'a security ticket waits for the human')
        key, token = self.start(title='Ship caching')
        doc = self.store.save_document({'task_id': key, 'title': 'Notes', 'content': 'x', 'kind': 'research'},
                                       'agent', token=token)
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE documents SET status='approved' WHERE id=?", (doc['id'],))
        for change in ({'title': 'Investigate: caching'}, {'work_type': 'research'}):
            with self.subTest(str(change)):
                refused = self.refused(key, token, review_reason='proposal_review', **change)
                self.assertNotEqual(refused.status, 200)
                self.assertEqual(self.store.detail(key)['title'], 'Ship caching')

    def test_bench_145_review_6_a_document_submit_on_a_task_in_review_keeps_its_submitter(self) -> None:
        key, token = self.start()
        self.submit(key, token, review_reason='decision', reason='Ship?')
        doc = self.store.save_document({'task_id': key, 'title': 'Notes', 'content': 'x', 'kind': 'research'},
                                       'agent-b')
        self.store.review_document(doc['id'], {'version': doc['version'], 'revision': 1, 'action': 'submit'}, 'agent-b')
        with self.store.connect() as db:
            self.assertEqual(self.store.review_submitter(db, key), 'agent')
        self.store.save_document({'task_id': key, 'title': 'Bench 391', 'content': 'x', 'kind': 'research'}, 'agent')
        self.assertEqual(self.store.detail(key)['review_reason'], 'decision')
        with self.assertRaises(Problem) as raised:
            self.update(key, actor='agent-b', authenticated=True, status='ready', reason='Mine now')
        self.assertEqual(raised.exception.status, 403)


class YourActionsAndReviewLimitBench145(unittest.TestCase):
    setUp = test_http.HTTP.setUp
    tearDown = test_http.HTTP.tearDown
    call = test_http.HTTP.call

    def task(self, title: str, **fields) -> dict:
        return self.call('POST', '/api/tasks', {'project_id': 'app', 'title': title, **fields})[2]

    def kevins(self, title: str, blocker: dict, **fields) -> dict:
        task = {'project_id': 'app', 'title': title, 'status': 'blocked', 'blocker': blocker, **fields}
        return self.server.store.create_task(task, 'human')

    def test_your_actions_lists_user_steps_oldest_first_and_only_the_human_marks_them_done(self) -> None:
        self.call('POST', '/api/projects', {'id': 'app', 'name': 'App'})
        first = self.kevins('DNS', USER_BLOCKER)
        shared = {**USER_BLOCKER, 'resolution': {'owner': 'shared', 'action': 'Rotate', 'user_action': 'Paste key'}}
        second = self.kevins('Key', shared)
        self.task('Run', status='blocked', blocker={**USER_BLOCKER, 'resolution': {'owner': 'agent', 'action': 'Do'}})
        wait = self.task('Design')
        self.kevins('B389', {**shared, 'cause': 'dependency'}, depends_on=[wait['id']])
        listed = self.call('GET', '/api/your-actions')[2]
        self.assertEqual([(item['id'], item['user_action']) for item in listed['items']],
                         [(first['id'], '1. Open Cloudflare\n2. Add CNAME'), (second['id'], 'Paste key')])
        done = {'version': first['version'], 'note': 'CNAME added'}
        self.assertEqual(self.call('POST', f"/api/tasks/{first['id']}/user-action-done", done)[0], 403)
        status, _, ready = self.call('POST', f"/api/tasks/{first['id']}/user-action-done", done, auth=False,
                                     extra=signed_in(self.server))
        self.assertEqual((status, ready['status'], ready['blocker']), (200, 'ready', None))
        said = [e['body'] for e in self.call('GET', f"/api/tasks/{first['id']}")[2]['events'] if e['kind'] == 'comment']
        self.assertEqual(said, ['Kevin: done. CNAME added'])
        end = {'version': wait['version'], 'status': 'cancelled', 'cancellation': {'resolution': 'wont_do'}}
        self.call('PATCH', f"/api/tasks/{wait['id']}", end)
        self.assertEqual(self.call('GET', '/api/your-actions')[2]['count'], 2)

    def test_more_than_five_reviews_are_flagged_and_listed_oldest_first(self) -> None:
        self.call('POST', '/api/projects', {'id': 'app', 'name': 'App'})
        keys = []
        for number in range(6):
            task = self.task(f'Decide {number}', status='ready')
            claim = self.call('POST', f"/api/tasks/{task['id']}/claim", {})[2]
            body = {'version': claim['version'], 'status': 'review', 'result': 'Options listed.',
                    'review_reason': 'decision', 'reason': 'Which one?'}
            self.call('PATCH', f"/api/tasks/{task['id']}", body, extra={'X-Claim-Token': claim['claim_token']})
            keys.append(task['id'])
            load = self.call('GET', '/api/reviews', auth=False)[2]['review_load']
            self.assertEqual((load['count'], load['warning'] is not None), (number + 1, number + 1 > load['limit']))
        listed = self.call('GET', '/api/reviews?project_id=app', auth=False)[2]
        self.assertEqual([item['key'] for item in listed['items']], keys)
        self.assertIn('6 tickets', listed['review_load']['warning'])
