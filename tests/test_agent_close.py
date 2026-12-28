import tempfile
import unittest
from pathlib import Path

from workbench.errors import Problem
from workbench.store import Store

COMMIT = 'abc1234def'
MAC = 'claude-mac'
MESSAGE = 'cmsg_01FXQRE46CReqFacxfsLHjMZ'


class AgentCloseBench375(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name) / 'db.sqlite')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')

    def held(self, **fields) -> str:
        task = {'project_id': 'app', 'title': 'Held', 'status': 'ready', 'labels': ['security', 'needs-kevin'],
                **fields}
        return self.store.create_task(task, 'human')['id']

    def go_live(self, *keys: str) -> None:
        for key in keys:
            self.store.update_task(key, {'version': self.store.detail(key)['version'], 'result': COMMIT}, 'human', '')
        self.store.record_live_release('app', {'commit_sha': COMMIT, 'release_id': 'r1', 'covers': [COMMIT]},
                                       MAC, verified_agent=MAC)

    def proof(self, **review) -> dict:
        passed = {'reviewer': 'opus-review', 'verdict': 'pass', 'reference': 'ticket comment 1', 'commit': COMMIT}
        return {'commit': COMMIT, 'live': 'release r1', 'review': {**passed, **review}}

    def close(self, key: str, actor: str = MAC, verified: str | None = MAC, **fields) -> dict:
        body = {'version': self.store.detail(key)['version'], 'outcome': 'done', 'proof': self.proof(), **fields}
        return self.store.agent_close(key, body, actor, verified)

    def report(self, key: str) -> int:
        answer = {'message_id': MESSAGE, 'words': 'no, agents do it', 'question': 'Should Kevin do it?'}
        return self.store.report_answer(key, answer, MAC, MAC)['answer_id']

    def test_close_needs_the_mac_token_live_record_and_a_passing_review(self) -> None:
        key = self.held()
        with self.assertRaises(Problem):
            self.close(key)
        self.go_live(key)
        cases = [('other agent', {'actor': 'bullpen', 'verified': 'bullpen'}), ('no token', {'verified': None}),
                 ('failed review', {'proof': self.proof(verdict='fail')}),
                 ('review of another commit', {'proof': self.proof(commit='fff9999')}),
                 ('self review', {'proof': self.proof(reviewer='claude_mac')}), ('no proof', {'proof': None})]
        for name, change in cases:
            with self.subTest(name), self.assertRaises(Problem):
                self.close(key, **change)
        closed = self.close(key)
        self.assertEqual((closed['status'], closed['labels']), ('done', ['security', 'needs-kevin']))
        listed = self.store.agent_closes()['items']
        self.assertEqual([(item['kind'], item['task_id']) for item in listed], [('agent_closed', key)])

    def test_reported_answer_closes_wont_do_but_is_never_kevins_decision(self) -> None:
        key = self.held()
        with self.assertRaises(Problem):
            self.close(key, outcome='wont_do', proof=None)
        answer = self.report(key)
        self.assertEqual(self.store.detail(key)['decisions'], [])
        with self.assertRaises(Problem):
            self.store.update_task(key, {'version': self.store.detail(key)['version'], 'status': 'done',
                                         'result': 'x'}, MAC, '')
        closed = self.close(key, outcome='wont_do', proof=None, answer_id=answer)
        self.assertEqual((closed['status'], closed['cancellation']['resolution']), ('cancelled', 'wont_do'))
        mine, sent = self.held(), {'status': 'review', 'review_reason': 'security_close', 'result': 'x'}
        token = self.store.claim({}, MAC, mine)['claim_token']
        with self.assertRaisesRegex(Problem, 'closes security tickets itself'):
            self.store.update_task(mine, {**sent, 'version': self.store.detail(mine)['version']}, MAC, token)

    def test_kevin_reopening_needs_an_answer_reported_since(self) -> None:
        key = self.held()
        self.go_live(key)
        old_answer = self.report(key)
        self.close(key)
        self.store.update_task(key, {'version': self.store.detail(key)['version'], 'status': 'ready'}, 'human', '')
        for stale in ({}, {'answer_id': old_answer}):
            with self.subTest(stale), self.assertRaises(Problem):
                self.close(key, **stale)
        self.assertEqual(self.close(key, answer_id=self.report(key))['status'], 'done')

    def test_claims_subtickets_implementers_and_pending_decisions_still_block(self) -> None:
        claimed, own, parent, built = self.held(labels=[]), self.held(labels=[]), self.held(), self.held(labels=[])
        waiting = self.held(status='blocked', blocker={'cause': 'user_input', 'reason': 'A or B?',
            'resolution': {'owner': 'user', 'action': 'Choose', 'options': ['A', 'B']}})
        self.held(title='Child', parent_id=parent)
        self.go_live(claimed, own, parent, built, waiting)
        self.store.claim({}, 'codex', claimed)
        self.store.claim({}, MAC, own)
        reviewing = self.store.claim({}, 'opus-review', built)['claim_token']
        self.store.claim({}, 'opus-review', built, reviewing, 'release')
        cleared = self.held()
        early = self.report(cleared)
        self.go_live(cleared)
        token = self.store.claim({}, 'codex', cleared)['claim_token']
        for held, change in ((token, {'status': 'blocked', 'blocker': self.store.detail(waiting)['blocker']}),
                             ('', {'status': 'ready'})):
            self.store.update_task(cleared, {'version': self.store.detail(cleared)['version'], **change}, 'codex', held)
        for key in (claimed, own, parent, built, waiting, cleared):
            with self.subTest(key), self.assertRaises(Problem):
                self.close(key)
        with self.assertRaises(Problem):
            self.close(cleared, answer_id=early)
        self.assertEqual(self.close(waiting, answer_id=self.report(waiting))['status'], 'done')


if __name__ == '__main__':
    unittest.main()
