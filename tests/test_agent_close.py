import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
        task = {'project_id': 'app', 'title': 'Held', 'status': 'ready', 'labels': ['security', 'needs-kevin']}
        return self.store.create_task({**task, **fields}, 'human')['id']

    def go_live(self, *keys: str) -> None:
        for key in keys:
            self.store.update_task(key, {'version': self.store.detail(key)['version'], 'result': COMMIT}, 'human', '')
        self.store.record_live_release('app', {'commit_sha': COMMIT, 'release_id': 'r1', 'covers': [COMMIT]}, MAC, MAC)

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
        self.assertRaises(Problem, self.close, key)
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
        self.assertRaises(Problem, self.close, key, outcome='wont_do', proof=None)
        answer = self.report(key)
        self.assertEqual(self.store.detail(key)['decisions'], [])
        done = {'version': self.store.detail(key)['version'], 'status': 'done', 'result': 'x'}
        self.assertRaises(Problem, self.store.update_task, key, done, MAC, '')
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

    def apply(self, key: str, step: object) -> object:
        if callable(step):
            return step(key)
        actor, change = step
        free = actor == 'human' or change.get('status') == 'ready'
        token = '' if free else self.store.claim({}, actor, key)['claim_token']
        return self.store.update_task(key, {'version': self.store.detail(key)['version'], **change}, actor, token)

    def test_bench_390_claims_children_implementers_and_waits_kevin_set_block_but_agent_parks_do_not(self) -> None:
        self.enterContext(mock.patch('workbench.store.refuse_agent_kevin_blocker'))
        claimed, own, parent, built = [self.held(labels=[]) for _ in range(4)]
        self.held(title='Child', parent_id=parent), self.go_live(claimed, own, parent, built)
        self.store.claim({}, 'codex', claimed), self.store.claim({}, MAC, own)
        self.store.claim({}, 'opus-review', built, self.store.claim({}, 'opus-review', built)['claim_token'], 'release')
        for key in (claimed, own, parent, built):
            with self.subTest(key), self.assertRaises(Problem):
                self.close(key)
        user, agent = [{'status': 'blocked', 'blocker': {'cause': 'custom', 'reason': 'Wait', 'check_after': 2e9,
                        'resolution': {'owner': owner, 'action': 'Wait'}}} for owner in ('user', 'agent')]
        ask = {'status': 'review', 'review_reason': 'decision', 'reason': 'A or B?', 'result': COMMIT}
        gone = {'status': 'ready', 'off_kevin_list': {'withdrawn': 'No longer needed'}}
        park, requeue, lift = ('codex', user), ('codex', gone), ('human', {'status': 'ready'})
        due = {'check_after': 2e9, 'reason': 'trial', 'metric': 'm'}
        trial = ('human', {'status': 'waiting_for_results', 'waiting': due})
        closes = {'parked': [park], 'requeued': [park, requeue], 'Kevin lifted': [('human', agent), lift, park]}
        waits = {'Kevin blocked it': [('human', user)], 'Kevin blocked it for an agent': [('human', agent)],
                 'parked over Kevin': [('human', agent), requeue, park], 'asked': [('codex', ask)], 'On Hold': [park],
                 'Kevin commented': [lambda key: self.store.comment(key, {'body': 'Not yet'}, 'human'), park],
                 'Kevin decided no': [park, lift, lambda key: self.store.add_decision(
                     {'task_id': key, 'what': 'Close it?', 'outcome': 'No'}, 'human', True, None), park],
                 'results wait': [trial], 'requeued over it': [trial, requeue],
                 'results due': [trial, lambda key: self.store.return_due_results(3e9)],
                 'paused over Kevin': [('human', user), lambda key: [self.store.save_project(
                     {'status': state, 'status_reason': 'x'}, 'human', 'app') for state in ('paused', 'active')]]}
        for name, steps in {**closes, **waits}.items():
            with self.subTest(name):
                key = self.held(labels=['On Hold'] if name == 'On Hold' else [])
                early = self.report(key)
                for step in steps:
                    self.apply(key, step)
                self.go_live(key)
                stale = {'outcome': 'wont_do', 'proof': None, 'answer_id': early} if name in closes else {}
                self.assertRaises(Problem, self.close, key, **stale)
                said = {'answer_id': self.report(key)} if name in waits else {}
                self.assertEqual(self.close(key, **said)['status'], 'done')
        key = self.held(labels=[])
        self.apply(key, park), (bench_391_answer := self.report(key)), self.apply(key, requeue)
        self.close(key, outcome='wont_do', proof=None, answer_id=bench_391_answer)
        no, extended = lambda key: self.store.comment(key, {'body': 'No'}, 'human'), {**due, 'check_after': 3e9}
        hold, extend = ('human', {'labels': ['hold']}), ('human', {'waiting': extended})
        for labels, first, late in (([], park, no), ([], park, hold), (['On Hold'], lambda key: None, no),
                                    ([], ('codex', trial[1]), extend)):
            key = self.held(labels=labels)
            self.go_live(key), self.apply(key, first)
            older = self.report(key)
            self.apply(key, late)
            self.assertRaises(Problem, self.close, key, answer_id=older)
            self.assertEqual(self.close(key, answer_id=self.report(key))['status'], 'done')
