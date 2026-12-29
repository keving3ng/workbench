import sqlite3
import tempfile
import unittest
from pathlib import Path

from workbench.store import Problem, Store

PROOF_LINES = {
    'change': 'abc1234 on main, pushed to origin/main',
    'slop': 'n/a: this repo has no slop kit',
    'tests': '`npm test` exit 0, 120 passed (artifact: tests-npm.txt)',
    'red/green': 'n/a: not a fix (no --red-green given)',
    'ui': 'n/a: no UI change',
    'live': 'n/a: not a runtime change',
    'not verified': 'n/a: nothing outstanding',
}
NO_SLOPKIT = 'n/a: no slopkit in this repo; '
RECEIPT = {'commit_sha': 'abc1234', 'branch': 'main', 'health_status': 'healthy'}
BLOCKER = {'cause': 'verification', 'reason': 'PR not merged', 'resolution': {'owner': 'agent', 'action': 'merge it'}}


def proof(**changes) -> str:
    lines = {**PROOF_LINES, **changes}
    return 'Done.\n\n## Proof\n' + '\n'.join(f'{name}: {value}' for name, value in lines.items()) + '\n'


class VerifiedDoneBench115(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'verified.db'
        self.store = Store(self.path)
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')

    def start(self, **fields) -> tuple[str, str]:
        task = self.store.create_task({'project_id': 'app', 'title': 'Ship', 'status': 'ready', **fields}, 'human')
        claim = self.store.claim({}, 'agent', task['id'])
        return task['id'], claim['claim_token']

    def update(self, key: str, actor: str = 'agent', token: str = '', **fields) -> dict:
        return self.store.update_task(key, {'version': self.store.detail(key)['version'], **fields}, actor, token)

    def submit(self, result: str, **fields) -> dict:
        key, token = self.start(**fields)
        return self.update(key, token=token, status='review', result=result)

    def in_review(self, result: str = 'Done, see PR.', **fields) -> str:
        key, token = self.start(**fields)
        submitted = self.update(key, token=token, status='review', result=result, review_reason='decision',
                                reason='Ship it as is?')
        return submitted['id']

    def legacy_review(self, result: str = 'Done, see PR.', **fields) -> str:
        key = self.in_review(result, **fields)
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE tasks SET review_reason=NULL WHERE id=?', (key,))
        return key

    def refused_submit(self, result: str, **fields) -> str:
        key, token = self.start(**fields)
        with self.assertRaises(Problem) as raised:
            self.update(key, token=token, status='review', result=result)
        self.assertEqual(raised.exception.status, 400)
        self.assertEqual(self.store.detail(key)['status'], 'in_progress')
        return raised.exception.message

    def kinds(self, key: str) -> list[str]:
        return [event['kind'] for event in self.store.detail(key)['events']]

    def refused(self, key: str, result: str) -> str:
        with self.assertRaises(Problem) as raised:
            self.update(key, status='done', result=result)
        self.assertEqual(raised.exception.status, 403)
        return raised.exception.message

    def test_valid_proof_on_submit_lands_in_done_with_the_audit_event(self) -> None:
        lint_instead = self.submit(proof(slop=NO_SLOPKIT + '`ruff check .` exit 0'))
        self.assertEqual(lint_instead['status'], 'done', 'BENCH-145: a repo without the slop kit names its lint')
        task = self.submit(proof())
        self.assertEqual(task['status'], 'done')
        events = {event['kind']: event['body'] for event in self.store.detail(task['id'])['events']}
        self.assertIn('auto-done: verified', events['auto_done'])
        self.assertEqual(self.store.recently_auto_done()[0]['task_id'], task['id'])

    def test_bench_409_an_agent_finishes_a_verified_review_unless_it_waits_for_kevins_decision(self) -> None:
        key = self.legacy_review()
        self.assertIn('no `## Proof` block', self.refused(key, 'Done, see PR.'))
        self.update(key, status='review', result=proof())
        self.assertEqual(self.update(key, status='done')['status'], 'done')
        self.assertIn('auto_done', self.kinds(key))
        key, token = self.start()
        closing = {'task_id': key, 'what': 'Close?', 'outcome': 'Yes', 'closes': True}
        self.store.add_decision(closing, 'human', True, None)
        asked = self.update(key, token=token, status='review', result=proof(), review_reason='decision',
                            reason='Ship it as is?')['id']
        self.assertIn("Kevin's decision", self.refused(asked, proof()))
        self.assertEqual(self.store.reevaluate_reviews('admin'), [])
        self.assertEqual(self.store.detail(asked)['status'], 'review')
        approval = {'action': 'approve', 'version': self.store.detail(asked)['version']}
        self.assertEqual(self.store.review_task(asked, approval, 'human', human=True)['status'], 'done')

    def test_invalid_proofs_are_refused_and_name_the_problem(self) -> None:
        cases = {
            'failing tests': (proof(tests='`npm test` exit 1, 3 failed'), 'failing test'),
            'tests n/a': (proof(tests='n/a: no tests'), 'tests'),
            'tests without a command': (proof(tests='all green'), 'command in backticks'),
            'not pushed': (proof(change='abc1234 on main, NOT pushed'), 'NOT pushed'),
            'side branch': (proof(change='abc1234 on feature, pushed to origin/feature'), 'default branch'),
            'uncommitted': (
                proof(change='abc1234 on main, pushed to origin/main, plus uncommitted changes'),
                'uncommitted',
            ),
            'slop failed': (proof(slop='kit 1, check FAIL (exit 1)'), 'check PASS'),
            'red/green unproven': (proof(**{'red/green': 'NOT PROVEN: `t` fails at x'}), 'NOT PROVEN'),
            'missing line': ('## Proof\nchange: abc on main, pushed to origin/main\n', 'missing the line'),
            'empty line': (proof(ui=''), 'is empty'),
            'BENCH-132 empty n/a on slop': (proof(slop='n/a:'), 'slop'),
            'BENCH-132 empty n/a on red/green': (proof(**{'red/green': 'n/a:'}), 'red/green'),
            'BENCH-145 failing lint': (proof(slop=NO_SLOPKIT + '`ruff check .` exit 1'), 'failing lint'),
            'BENCH-145 lint without backticks': (proof(slop=NO_SLOPKIT + 'ruff check . exit 0'), 'lint command'),
        }
        for name, (result, expected) in cases.items():
            with self.subTest(name):
                self.assertIn(expected, self.refused_submit(result))

    def test_a_fix_needs_red_green_evidence(self) -> None:
        self.assertIn('red/green', self.refused_submit(proof(), labels=['bug']))
        proven = proof(**{'red/green': '`pytest t` fails at abc (exit 1), passes at def (exit 0)'})
        self.assertEqual(self.submit(proven, labels=['bug'])['status'], 'done')

    def test_proposals_and_research_never_auto_complete_on_proof(self) -> None:
        for work_type in ('proposal', 'research'):
            with self.subTest(work_type):
                self.assertIn(work_type, self.refused_submit(proof(), work_type=work_type))
                self.assertIn(work_type, self.refused(self.legacy_review(proof(), work_type=work_type), proof()))

    def test_a_pending_document_keeps_the_task_in_review(self) -> None:
        key, token = self.start()
        doc = self.store.save_document(
            {'task_id': key, 'title': 'Plan', 'content': 'x', 'kind': 'proposal'}, 'agent', token=token
        )
        submitted_doc = self.store.review_document(
            doc['id'], {'version': doc['version'], 'revision': doc['revision'], 'action': 'submit'}, 'agent', token
        )
        self.store.review_document(doc['id'], {'version': submitted_doc['version'], 'revision': doc['revision'],
            'action': 'request_changes', 'feedback': 'Revise.'}, 'human', human=True)
        token = self.store.claim({}, 'agent', key)['claim_token']
        with self.assertRaises(Problem) as raised:
            self.update(key, token=token, status='review', result=proof())
        self.assertIn('document', raised.exception.message)

    def test_bench_410_runtime_change_needs_its_newest_delivery_for_the_proof_commit_healthy(self) -> None:
        live = proof(live='https://workbench.example/readyz returned 200 on release rel-1')
        self.assertIn('delivery record', self.refused_submit(live))
        refused = {
            'another commit': [{**RECEIPT, 'commit_sha': 'fff9999'}],
            'unhealthy after healthy': [RECEIPT, {**RECEIPT, 'health_status': 'unhealthy'}],
            'unhealthy, unreadable commit': [RECEIPT, {**RECEIPT, 'commit_sha': 'HEAD', 'health_status': 'unhealthy'}],
        }
        for name, receipts in refused.items():
            with self.subTest(name):
                key, token = self.start()
                for receipt in receipts:
                    self.store.record_delivery(key, receipt, 'agent', token)
                with self.assertRaises(Problem) as raised:
                    self.update(key, token=token, status='review', result=live)
                self.assertIn('delivery record', raised.exception.message)
        key, token = self.start()
        self.store.record_delivery(key, RECEIPT, 'agent', token)
        self.assertEqual(self.update(key, token=token, status='review', result=live)['status'], 'done')

    def test_bench_132_live_may_not_be_n_a_when_a_delivery_was_recorded(self) -> None:
        key, token = self.start()
        self.store.record_delivery(key, RECEIPT, 'agent', token)
        with self.assertRaises(Problem) as raised:
            self.update(key, token=token, status='review', result=proof())
        self.assertIn('live', raised.exception.message)

    def test_agents_cannot_approve_reject_or_use_the_human_path(self) -> None:
        key = self.in_review()
        for actor, status in (('agent', 'cancelled'), ('agent', 'in_progress'), ('human', 'done')):
            with self.subTest(actor + status):
                with self.assertRaises(Problem) as raised:
                    self.update(key, actor=actor, status=status, result=proof())
                self.assertEqual(raised.exception.status, 403)

    def test_any_agent_can_withdraw_from_review_with_a_reason(self) -> None:
        for target, extra in (('ready', {}), ('blocked', {'blocker': BLOCKER})):
            with self.subTest(target):
                key = self.in_review()
                with self.assertRaises(Problem) as missing:
                    self.update(key, actor='agent', status=target, **extra)
                self.assertEqual(missing.exception.status, 400)
                self.assertIn('reason', missing.exception.message)
                withdrawn = self.update(key, actor='agent', status=target, reason='PR is not merged yet', **extra)
                self.assertEqual(withdrawn['status'], target)
                event = [e for e in self.store.detail(key)['events'] if e['kind'] == 'review_withdrawn'][0]
                self.assertIn('agent', event['body'])
                self.assertIn('PR is not merged yet', event['body'])

    def test_bench_115_gate_uses_stored_type_labels_and_result_not_the_request(self) -> None:
        attacks = {'work_type': {'work_type': 'planned'}, 'labels': {'labels': []}, 'result': {'result': proof()}}
        for name, change in attacks.items():
            with self.subTest(name):
                key = self.in_review(
                    proof() if name != 'result' else 'Done, see PR.', work_type='proposal', labels=['human-step']
                )
                with self.assertRaises(Problem) as raised:
                    self.update(key, status='done', **change)
                self.assertEqual(raised.exception.status, 403)
                self.assertEqual(self.store.detail(key)['status'], 'review')

    def test_only_a_human_removes_human_only_labels_or_retypes_a_review(self) -> None:
        key = self.in_review(work_type='proposal', labels=['human-step'])
        for change in ({'labels': []}, {'work_type': 'planned'}):
            with self.subTest(str(change)):
                with self.assertRaises(Problem) as raised:
                    self.update(key, status='review', **change)
                self.assertEqual(raised.exception.status, 403)
        self.assertEqual(self.update(key, actor='human', status='review', labels=[])['labels'], [])

    def test_submit_gate_uses_stored_type_and_labels(self) -> None:
        for name, change in {'work_type': {'work_type': 'planned'}, 'labels': {'labels': ['docs']}}.items():
            with self.subTest(name):
                key, token = self.start(work_type='proposal')
                with self.assertRaises(Problem) as raised:
                    self.update(key, token=token, status='review', result=proof(), **change)
                self.assertIn('save those first', raised.exception.message)

    def test_submit_cannot_strip_a_human_only_label_to_auto_done(self) -> None:
        key, token = self.start(labels=['security-core'])
        with self.assertRaises(Problem) as raised:
            self.update(key, token=token, status='review', result=proof(), labels=[])
        self.assertEqual(raised.exception.status, 403)

    def test_only_the_submitting_agent_completes_or_withdraws_a_review(self) -> None:
        key = self.in_review()
        self.update(key, status='review', result=proof())
        with self.assertRaises(Problem) as done:
            self.update(key, actor='bystander', status='done')
        self.assertEqual(done.exception.status, 403)
        with self.assertRaises(Problem) as withdrawn:
            self.update(key, actor='bystander', status='ready', reason='not mine')
        self.assertEqual(withdrawn.exception.status, 403)
        self.assertEqual(self.update(key, actor='human', status='ready', reason='looking again')['status'], 'ready')

    def test_reevaluation_closes_only_verified_reviews_and_is_idempotent(self) -> None:
        verified = self.legacy_review()
        self.update(verified, result=proof(), status='review')
        unverified = self.legacy_review()
        proposal = self.legacy_review(work_type='proposal')
        self.update(proposal, result=proof(), status='review')
        self.assertEqual(self.store.reevaluate_reviews('admin', dry_run=True), [verified])
        self.assertEqual(self.store.detail(verified)['status'], 'review')
        self.assertEqual(self.store.reevaluate_reviews('admin'), [verified])
        self.assertEqual(self.store.reevaluate_reviews('admin'), [])
        statuses = [self.store.detail(key)['status'] for key in (verified, unverified, proposal)]
        self.assertEqual(statuses, ['done', 'review', 'review'])
        self.assertIn('auto_done', self.kinds(verified))

    def test_startup_migration_runs_once_so_a_reopened_task_stays_open(self) -> None:
        key = self.legacy_review()
        self.update(key, result=proof(), status='review')
        with sqlite3.connect(self.path) as db:
            db.execute('DELETE FROM one_off_migrations')
        self.assertEqual(Store(self.path).detail(key)['status'], 'done')
        reopened = Store(self.path)
        reopened.update_task(key, {'version': reopened.detail(key)['version'], 'status': 'ready'}, 'human', '')
        self.assertEqual(Store(self.path).detail(key)['status'], 'ready')
