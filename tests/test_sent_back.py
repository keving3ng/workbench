import tempfile
import unittest
from pathlib import Path

from tests.proof_fixture import good_proof
from workbench.boardroom import AskResolution
from workbench.errors import Problem
from workbench.store import Store

SHA = 'abc1234'
MAC = 'claude-mac'
KEVIN_SAYS = {'message_id': 'cmsg_01FXQRE46CReqFacxfsLHjMZ', 'words': 'close it', 'question': 'Close it now?'}


class SentBackBench369(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name) / 'db.sqlite')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')

    def update(self, key: str, actor: str = 'agent', token: str = '', **fields) -> dict:
        return self.store.update_task(key, {'version': self.store.detail(key)['version'], **fields}, actor, token)

    def claimed(self, **fields) -> tuple[str, str]:
        key = self.store.create_task({'project_id': 'app', 'title': 'Ship', **fields}, 'human')['id']
        return key, self.store.claim({}, 'agent', key)['claim_token']

    def decide(self, key: str, action: str) -> dict:
        body = {'action': action, 'feedback': 'Not yet', 'version': self.store.detail(key)['version']}
        return self.store.review_task(key, body, 'human', human=True)

    def sent_back(self, **fields) -> tuple[str, str]:
        key, token = self.claimed(**fields)
        self.update(key, token=token, status='review', result='Done', review_reason='decision', reason='Ship?')
        self.decide(key, 'request_changes')
        return key, self.store.claim({}, 'agent', key)['claim_token']

    def document(self, key: str, token: str, **change) -> dict:
        saved = {'project_id': 'app', 'task_id': key, 'title': 'Plan', 'content': 'Plan', 'kind': 'proposal', **change}
        return self.store.save_document(saved, 'agent', saved.get('id'), token)

    def review(self, doc: dict, action: str, actor: str = 'agent', token: str = '') -> dict:
        body = {'action': action, 'revision': doc['revision'], 'version': doc['version'], 'feedback': 'Not yet'}
        return self.store.review_document(doc['id'], body, actor, token, human=actor == 'human')

    def agent_paths(self, key: str, token: str) -> dict:
        held = {'id': key, 'version': self.store.detail(key)['version'], 'claim_token': token, 'result': 'x'}
        cancel = {'resolution': 'wont_do', 'reason': 'No'}
        superseded = {'resolution': 'superseded', 'reason': f'Replaced by {self.claimed()[0]}'}
        return {
            'complete': lambda: self.update(key, token=token, status='done', result=good_proof(SHA)),
            'retroactive': lambda: self.update(key, token=token, status='done', result=good_proof(SHA),
                                               retroactive_reason='elsewhere'),
            'cancel': lambda: self.update(key, token=token, status='cancelled', cancellation=cancel),
            'superseded': lambda: self.update(key, token=token, status='cancelled', cancellation=superseded),
            'next_task': lambda: self.store.next_task({'complete_current': held}, 'agent'),
            'verified done': lambda: self.update(key, token=token, status='review', result=good_proof(SHA)),
        }

    def agent_completes(self, key: str, token: str) -> bool:
        try:
            self.update(key, token=token, status='done', result=good_proof(SHA))
        except Problem as refusal:
            self.assertIn('sent this ticket back', str(refusal))
            return False
        return True

    def refused(self, key: str, token: str) -> None:
        for name, attempt in self.agent_paths(key, token).items():
            with self.subTest(name), self.assertRaises(Problem):
                attempt()
            self.assertEqual(self.store.detail(key)['status'], 'in_progress')

    def test_no_agent_path_closes_or_cancels_what_kevin_sent_back(self) -> None:
        for name in self.agent_paths(*self.claimed()):
            with self.subTest(control=name):
                closed = self.agent_paths(*self.claimed())[name]()
                self.assertIn(closed.get('completed_task', closed)['status'], ('done', 'cancelled'))
        key, token = self.sent_back()
        self.refused(key, token)
        self.store.claim({}, 'agent', key, token, 'release')
        with self.assertRaises(Problem):
            self.update(key, status='done', result=good_proof(SHA), retroactive_reason='requeued')
        token = self.store.claim({}, 'codex', key)['claim_token']
        self.update(key, 'codex', token, status='review', result=good_proof(SHA), review_reason='decision',
                    reason='Now?')
        with self.assertRaises(Problem):
            self.update(key, 'codex', status='done')
        self.assertEqual(self.store.reevaluate_reviews('test'), [])
        self.assertEqual(self.decide(key, 'approve')['status'], 'done')
        self.update(key, status='ready')
        token = self.store.claim({}, 'agent', key)['claim_token']
        self.assertEqual(self.update(key, token=token, status='done', result=good_proof(SHA))['status'], 'done',
                         'his approval settles the earlier send-back')

    def test_changes_requested_on_a_document_hold_the_ticket_too(self) -> None:
        for work_type in ('planned', 'research'):
            with self.subTest(work_type):
                key, token = self.claimed(work_type=work_type)
                draft = self.document(key, token)
                self.store.claim({}, 'agent', key, token, 'release')
                self.review(self.review(draft, 'submit'), 'request_changes', 'human')
                token = self.store.claim({}, 'agent', key)['claim_token']
                asked = self.store.list_documents({'task_id': key})[0]
                revised = self.document(key, token, id=asked['id'], version=asked['version'], content='Better')
                self.review(revised, 'submit', token=token)
                self.assertEqual(self.store.detail(key)['status'], 'review')
                with self.assertRaises(Problem):
                    self.update(key, status='done', result=good_proof(SHA))

    def test_a_recorded_decision_holds_the_ticket_unless_it_names_the_approval(self) -> None:
        cases = [('Request changes?', outcome, True) for outcome in ('Do it', 'Go ahead', 'Approved')]
        cases += [('Ship it?', outcome, True) for outcome in (
            'Yes', 'No', 'Option A', 'Not yet', 'Do not ship it', 'Ship it after the header is fixed',
            'No changes to the header, move it')]
        cases += [('Ship it?', outcome, False) for outcome in (
            'Ship it', 'Yes, ship it', 'No changes, ship it', 'Close it', 'No changes needed.')]
        for what, outcome, held in cases:
            with self.subTest(what=what, outcome=outcome):
                key, token = self.claimed()
                decision = {'task_id': key, 'what': what, 'outcome': outcome}
                self.store.add_decision(decision, 'relay-agent', False, '7')
                self.assertEqual(self.agent_completes(key, token), not held)

    def answer_on_telegram(self, what: str, outcome: str, effect: str = 'proceed') -> bool:
        key, token = self.claimed()
        options = [{'label': outcome}, {'label': 'Later'}]
        if effect:
            options = [{**options[0], 'effect': effect}, {**options[1], 'effect': 'refuse'}]
        question = {'what': what, 'why': 'Ready', 'recommendation': outcome, 'kind': 'hands_on', 'task_id': key,
                    'options': options}
        ask = self.store.file_question(question, 'agent', 'tok-a', 'agent', token)['id']
        confirmation = {'version': 1, 'decision': 'confirm', 'reason': 'Real'}
        self.store.confirm_question(ask, confirmation, 'tok-b', 'reviewer', 'reviewer')
        self.store.record_ask_resolution(AskResolution(ask, 1, outcome, 'relay-agent'), '7')
        if self.store.detail(key)['status'] == 'blocked':
            return not any(e['kind'] == 'changes_decided' and e['task_id'] == key for e in self.store.events(0))
        if self.store.detail(key)['status'] == 'needs_spec':
            self.update(key, status='ready')
        return self.agent_completes(key, self.store.claim({}, 'agent', key)['claim_token'])

    def test_a_plain_yes_counts_only_to_a_recorded_question_asking_for_the_step(self) -> None:
        cases = [(what, 'Yes', True) for what in (
            'Ship it?', 'Shall I release the fix?', 'OK to merge and deploy this change now?', 'Close it?')]
        cases += [(what, 'Yes', False) for what in (
            'Should this wait?', 'Ship it or change it?', 'Do not ship it?', 'Ship it after the header is fixed?',
            'Close it without shipping?', 'Release the hold?', 'Ship it? Or wait?', 'Request changes?',
            'Ship the fix with header change?', 'Ship the fix pending header change?',
            'Ship the fix except header change?', 'Ship the fix once headers change?', 'Release the ticket?',
            'Close this branch?', 'Close the change?')]
        cases += [('Ship it?', 'No', False), ('Ship it?', 'Yes, after the header', False)]
        for what, outcome, closes in cases:
            with self.subTest(what=what, outcome=outcome):
                self.assertEqual(self.answer_on_telegram(what, outcome), closes)
        for outcome, effect in (('Yes', 'refuse'), ('Yes, ship it', 'refuse'), ('Yes', '')):
            with self.subTest(outcome=outcome, effect=effect):
                self.assertFalse(self.answer_on_telegram('Ship it?', outcome, effect))

    def test_reopening_a_ticket_filed_as_done_counts(self) -> None:
        filed = {'project_id': 'app', 'title': 'Old', 'status': 'done', 'result': 'Done'}
        key = self.store.create_task(filed, 'human')['id']
        self.update(key, 'human', status='ready')
        token = self.store.claim({}, 'agent', key)['claim_token']
        with self.assertRaisesRegex(Problem, 'sent this ticket back'):
            self.update(key, token=token, status='done', result=good_proof(SHA))

    def test_kevins_later_word_lets_an_agent_close_it(self) -> None:
        key, token = self.sent_back()
        self.store.add_decision({'task_id': key, 'what': 'Close?', 'outcome': 'Yes', 'closes': True}, 'human', True,
                                None)
        self.assertEqual(self.update(key, token=token, status='done', result=good_proof(SHA))['status'], 'done')
        key, token = self.sent_back()
        answer = self.store.report_answer(key, KEVIN_SAYS, MAC, MAC)['answer_id']
        self.store.claim({}, 'agent', key, token, 'release')
        body = {'version': self.store.detail(key)['version'], 'outcome': 'wont_do', 'answer_id': answer}
        self.assertEqual(self.store.agent_close(key, body, MAC, MAC)['status'], 'cancelled')

    def test_agent_cannot_cancel_a_security_review_ticket(self) -> None:
        for label in ('security-review', 'Security Review', 'pre-security'):
            with self.subTest(label):
                key, token = self.claimed(labels=[label])
                with self.assertRaises(Problem):
                    self.update(key, token=token, status='cancelled',
                                cancellation={'resolution': 'wont_do', 'reason': 'No'})
