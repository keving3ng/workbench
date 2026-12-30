import itertools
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

    def step(self, kind: str | None = 'hands_on', labels: tuple = (), owner: str = 'user') -> str:
        resolution = {'owner': owner, 'action': 'Do', 'user_action': 'Do', **({'kind': kind} if kind else {})}
        blocker = {'cause': 'user_input', 'reason': 'Step', 'check_after': 2e9, 'resolution': resolution}
        return self.held(status='blocked', labels=list(labels), blocker=blocker)

    def said(self, key: str, words: str = 'done', **extra) -> int:
        steps = {'steps_message_id': f"cmsg_steps00000{key.replace('-', '')}", 'steps_words': 'Press it'}
        answer = {'message_id': f'cmsg_{next(self.ids):010}', 'words': words, 'question': 'Done?', **steps}
        return self.store.report_answer(key, {**answer, 'bare_done_only_ask': True, **extra}, MAC, MAC)['answer_id']

    def finish(self, key: str, answer: int, actor: str = MAC, **fields) -> dict:
        body = {'outcome': 'hand_step_done', 'answer_id': answer, 'verified': 'Saw it on', 'not_verified': 'nothing'}
        body |= {'version': self.store.detail(key)['version'], **fields}
        return self.store.agent_close(key, body, actor, actor)

    def edit(self, key: str, actor: str = MAC, **change) -> None:
        self.store.update_task(key, {'version': self.store.detail(key)['version'], **change}, actor, '')

    def test_bench_432_kevins_done_closes_only_the_step_it_is_tied_to_and_reopens_once(self) -> None:
        self.ids = itertools.count(1)
        alone = self.step()
        self.assertRaises(Problem, self.finish, alone, self.said(alone, bare_done_only_ask=False))
        self.assertEqual(self.finish(alone, self.said(alone, 'OK, Done!'))['status'], 'done')
        key, other = self.step(), self.step(None, ('human-only',))
        words = ['almost done', f'{key} will be done tomorrow', f'{key} done once I get home', 'partly done',
                 f'{key} is done, B still to do', 'aint done', f'{key} done?', f'{alone} done', 'ok', 'done']
        same_report = {'in_reply_to': f"cmsg_steps00000{key.replace('-', '')}"}
        replies = [('done', same_report), (f'{key} done', {'in_reply_to': 'cmsg_elsewhere01'})]
        for said, extra in [*replies, *((text, {}) for text in words)]:
            with self.subTest((said, extra)), self.assertRaises(Problem) as refused:
                self.finish(key, self.said(key, said, **extra))
            self.assertEqual(refused.exception.details['next_action'], 'ask Kevin which step his done answers')
        good, blocker = self.said(key, f'{key} done'), self.store.detail(key)['blocker']
        for change in ({'verified': ' '}, {'not_verified': ''}, {'actor': 'bullpen'}, {'answer_id': None}):
            with self.subTest(change), self.assertRaises(Problem):
                self.finish(key, good, **change)
        self.edit(key, 'human', priority=1)
        self.assertRaisesRegex(Problem, 'older than the last change', self.finish, key, good)
        closed = self.finish(key, self.said(key, f'done with {key}', message_id=MESSAGE))
        self.assertEqual((closed['status'], self.store.detail(key)['decisions']), ('done', []))
        self.assertIn("## Closed on Kevin's done, as reported by an agent", closed['result'])
        self.store.comment(key, {'body': '{"status": "ready"}'}, MAC)
        listed = next(item for item in self.store.closed_on_kevins_done() if item['task_id'] == key)
        self.assertEqual((listed['words'], listed['not_verified']), (f'done with {key}', 'nothing'))
        self.assertIn('Not done', self.store.agent_closes()['items'][0]['body']['reopen'])
        self.assertRaises(Problem, self.store.reopen_hand_step, key, {'version': listed['version']}, MAC)
        reopened = self.store.reopen_hand_step(key, {'version': listed['version']}, 'human')
        self.assertEqual((reopened['status'], reopened['blocker']), ('blocked', blocker))
        self.assertNotIn(key, [item['task_id'] for item in self.store.closed_on_kevins_done()])
        spent = self.said(key, f'{key} done', message_id=MESSAGE)
        self.assertRaisesRegex(Problem, 'cannot close again', self.finish, key, spent)
        reused = self.said(other, message_id=MESSAGE)
        self.assertRaisesRegex(Problem, 'cannot be used again', self.close, other, outcome='wont_do', proof=None,
                               answer_id=reused)
        self.said(other, 'on my way', steps_message_id='cmsg_shared0000001')
        shared = self.said(key, in_reply_to='cmsg_shared0000001', steps_message_id='cmsg_shared0000001')
        self.assertRaises(Problem, self.finish, key, shared)
        self.said(key, 'on my way')
        replied = self.said(key, 'yes done', in_reply_to=same_report['in_reply_to'], steps_message_id='')
        self.assertEqual(self.finish(key, replied)['status'], 'done')

    def test_bench_432_a_ticket_that_ever_needed_more_than_hands_stays_with_kevin(self) -> None:
        self.ids = itertools.count(1)
        labels = ('security,security-core,decision,design-choice,human-signoff,human,privacy,hold,on hold,held: x,'
                  'needs-kevin,money,player_data,access,sign-in,destructive,first-publish,product-direction')
        kinds = ['money_or_player_data', 'access_or_login', 'destructive_or_first_publish', 'product_direction']
        unfit = [{'labels': (label,)} for label in labels.split(',')] + [{'kind': None}, {'owner': 'shared'}]
        for case in unfit + [{'kind': kind, 'labels': ('human-step',)} for kind in kinds]:
            key = self.step(**case)
            with self.subTest(case), self.assertRaisesRegex(Problem, 'cannot close on a done'):
                self.finish(key, self.said(key, f'{key} done'))
        clean = self.step()
        self.assertRaises(Problem, self.finish, clean, self.said(clean))
        plain = self.store.detail(clean)['blocker']
        worn = [{'labels': (label,)} for label in ('held: x', 'money', 'privacy')]
        worn += [{'kind': kind} for kind in kinds]
        asked = {**plain, 'resolution': {**plain['resolution'], 'options': ['A', 'B']}}
        for case in [*worn, {'options': asked}]:
            with self.subTest(case):
                key = self.step(**({} if 'options' in case else case))
                if 'options' in case:
                    self.edit(key, blocker=asked)
                self.edit(key, labels=[], blocker=plain)
                self.assertRaisesRegex(Problem, 'Kevin did not remove', self.finish, key, self.said(key, f'{key} done'))
        lifted = self.step('access_or_login', ('security',))
        self.edit(lifted, 'human', labels=[], blocker=plain)
        self.assertEqual(self.finish(lifted, self.said(lifted, f'{lifted} is done'))['status'], 'done')
