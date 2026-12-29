import json
import sqlite3
import time
import unittest
from unittest import mock

import test_blockers
from proof_fixture import FINDING, close_record, finished_wait, finished_wait_then_released, release_and_reevaluate

from workbench.auth import exact_token_agent
from workbench.confirmed_close import MERGED_WAIT_PROOF
from workbench.errors import Problem
from workbench.store import BLOCK_EXPIRY_LIMIT, LIVE_RELEASE_WRITERS, Store

DAY = 86400
LIVE_WAIT = {'owner': 'agent', 'action': 'Wait for the release',
             'condition': {'kind': 'commit_live', 'project': 'app', 'commit': 'abc1234'}}
OTHER_WAIT = {**LIVE_WAIT, 'condition': {**LIVE_WAIT['condition'], 'commit': 'fff9999'}}


class BlockExpiryBench157(unittest.TestCase):
    setUp = test_blockers.Blockers.setUp

    def tearDown(self) -> None:
        self.directory.cleanup()

    @staticmethod
    def blocker(owner: str = 'agent', reason: str = 'Waiting for the release', **extra) -> dict:
        return {'cause': 'custom', 'reason': reason, 'resolution': {'owner': owner, 'action': 'Check again'}, **extra}

    def blocked(self, **blocker) -> dict:
        return self.store.create_task(
            {'project_id': 'app', 'title': 'Work', 'status': 'blocked', 'blocker': self.blocker(**blocker)},
            'human' if blocker.get('owner') == 'user' else 'agent', authenticated=True)

    def reblock(self, key: str, blocker: dict) -> dict:
        version = self.store.detail(key)['version']
        return self.store.update_task(key, {'version': version, 'status': 'blocked', 'blocker': blocker}, 'agent', '')

    def kinds(self, key: str) -> list[str]:
        return [e['kind'] for e in self.store.detail(key)['events']]

    def test_bench_157_agent_block_without_a_date_gets_one_and_the_response_says_so(self) -> None:
        def via_update(blocker: dict) -> dict:
            return self.reblock(self.store.create_task({'project_id': 'app', 'title': 'Work'}, 'agent')['id'], blocker)
        def via_release(blocker: dict) -> dict:
            task = self.store.create_task({'project_id': 'app', 'title': 'Work'}, 'agent')
            claim = self.store.claim({}, 'worker', task['id'])
            return self.store.claim({'to_status': 'blocked', 'blocker': blocker}, 'worker', task['id'],
                                    claim['claim_token'], 'release')
        def via_create(blocker: dict) -> dict:
            return self.store.create_task(
                {'project_id': 'app', 'title': 'Work', 'status': 'blocked', 'blocker': blocker}, 'agent')
        for route in (via_create, via_update, via_release):
            with self.subTest(route=route.__name__):
                before = time.time()
                task = route(self.blocker())
                self.assertAlmostEqual(task['blocker']['check_after'], before + DAY, delta=60)
                self.assertEqual(len(task['warnings']), 1)
                self.assertIn('check_after was set to', task['warnings'][0])
                self.assertEqual(self.store.detail(task['id'])['blocker'], task['blocker'])
                given = route(self.blocker(check_after='2027-01-02T03:04:05Z'))
                self.assertEqual(given['blocker']['check_after'], 1798859045.0)
                self.assertNotIn('check_after was set', str(given.get('warnings', '')))
                user = route(self.blocker(owner='external_party'))
                self.assertIsNone(user['blocker']['check_after'])
                self.assertNotIn('warnings', user)
        dep = self.store.create_task({'project_id': 'app', 'title': 'Dependency'}, 'agent')
        waits = self.blocked(resolution={'owner': 'agent', 'action': 'Wait', 'task_id': dep['id']})
        self.assertIsNone(waits['blocker']['check_after'])
        self.assertNotIn('check_after was set', str(waits.get('warnings', '')))

    def test_bench_157_sweep_returns_an_overdue_agent_block_to_ready_once_and_leaves_user_blocks(self) -> None:
        agent, user = self.blocked(), self.blocked(owner='user', check_after=time.time() - DAY)
        later = self.blocked(check_after=time.time() + 2 * DAY)
        self.assertEqual(self.store.expire_blocks(), [])
        swept = self.store.expire_blocks(time.time() + DAY + 60)
        self.assertEqual([item['id'] for item in swept], [agent['id']])
        self.assertEqual(self.store.expire_blocks(time.time() + DAY + 120), [])
        task = self.store.detail(agent['id'])
        self.assertEqual((task['status'], task['blocker']), ('ready', None))
        self.assertEqual(self.kinds(agent['id']).count('block_expired'), 1)
        event = json.loads(task['events'][-1]['body'])
        self.assertEqual((event['reason'], event['expiry'], event['to']), ('Waiting for the release', 1, 'ready'))
        for key in (user['id'], later['id']):
            self.assertEqual(self.store.detail(key)['status'], 'blocked')
            self.assertNotIn('block_expired', self.kinds(key))
        self.assertEqual(self.store.expire_blocks(time.time() + 10 * 365 * DAY)[0]['id'], later['id'])
        self.assertEqual(self.store.detail(user['id'])['status'], 'blocked')

    def test_bench_252_unchanged_or_reworded_wait_backs_off_and_changed_evidence_retries(self) -> None:
        task, now = self.blocked(), time.time() + 2 * DAY
        results = [self.store.expire_blocks(now)[0]]
        for step, wording in enumerate(('Waiting for the release', 'Still waiting on the release build',
                                        'Release not yet live', 'Waiting for the next deploy'), start=1):
            self.reblock(task['id'], self.blocker(reason=wording))
            results.append(self.store.expire_blocks(now + step * 10 * DAY)[0])
            if step == 1:
                self.assertAlmostEqual(self.store.detail(task['id'])['blocker']['check_after'], now + 12 * DAY,
                                       delta=60)
        self.reblock(task['id'], {'cause': 'custom', 'reason': 'Waiting for the release', 'resolution': {
            'owner': 'agent', 'action': 'Check the new build', 'url': 'https://example.test/build-2'}})
        results.append(self.store.expire_blocks(now + 50 * DAY)[0])
        self.assertEqual([(item['result'], item['to']) for item in results], [
            ('retry_first', 'ready'), ('backed_off', 'blocked'), ('stale', 'blocked'), ('stale', 'blocked'),
            ('stale', 'blocked'), ('retry_changed_evidence', 'ready')])

    def test_bench_328_wait_only_time_would_retry_stays_blocked(self) -> None:
        cases = [{}, {'cause': 'dependency'}, {'cause': 'dependency', 'check_after': 1.0}, {'cause': 'dependency'}]
        *_, linked = keys = [self.blocked(**fields)['id'] for fields in cases]
        prior = self.blocked(owner='user')['id']
        self.store.update_task(linked, {'version': 1, 'depends_on': [prior]}, 'agent', '')
        self.store.update_task(prior, {'version': 1, 'status': 'cancelled', 'cancellation': {'resolution': 'wont_do'},
                                       'off_kevin_list': {'withdrawn': 'Not needed'}}, 'a', '')
        self.store.expire_blocks(time.time() + 2 * DAY)
        self.reblock(keys[0], self.blocker(resolution={'owner': 'agent', 'action': 'Leon reviews'}))
        self.store.expire_blocks(time.time() + 2 * DAY)
        self.assertEqual([self.store.detail(key)['status'] for key in keys], ['blocked', 'blocked', 'ready', 'ready'])
        swept = self.store.expire_blocks(time.time() + 10 * DAY)
        self.assertEqual([item['result'] for item in swept], ['retry_after_hold'] * 2)
        self.reblock(keys[0], self.blocker(resolution={'owner': 'agent', 'action': 'Leon reviews'}))
        for days in (20, 30):
            self.assertEqual(self.store.expire_blocks(time.time() + days * DAY)[0]['result'], 'stale')

    def test_bench_252_legacy_expiry_events_without_result_or_blocker_do_not_break_the_sweep(self) -> None:
        task, legacy = self.blocked(), json.dumps({'reason': 'Waiting for the release', 'expiry': 1, 'to': 'ready'})
        self.store.expire_blocks(time.time() + 2 * DAY)
        with self.store.transaction() as db:
            self.store.event(db, task['id'], 'app', 'block_expired', 'sweep', legacy)
        self.reblock(task['id'], self.blocker())
        results = [item['result'] for item in self.store.expire_blocks(time.time() + 4 * DAY)]
        self.assertEqual(results, ['retry_changed_evidence'])

    def test_bench_252_wait_on_a_commit_waits_for_its_check_then_goes_ready_when_the_commit_is_live(self) -> None:
        task = self.blocked(resolution=LIVE_WAIT)
        other = self.blocked(resolution=OTHER_WAIT, check_after=time.time() + DAY)
        release_and_reevaluate(self.store, 'abc1234def5678')
        self.assertEqual(self.store.detail(task['id'])['status'], 'ready')
        self.assertEqual(self.store.detail(other['id'])['status'], 'blocked')

    def test_bullpen_583_only_the_release_job_closes_a_confirmed_ticket_while_kevin_has_said_nothing(self) -> None:
        asked = dict(title='Work', description='', acceptance='', work_type='planned', labels=[])
        ids = [self.blocked(cause='dependency')['id'] for _ in range(11)]
        proof = MERGED_WAIT_PROOF.format(commit='abc1234')
        merged = {**LIVE_WAIT['condition'], 'kind': 'finished_live', 'proof': proof,
                  'open_check': True, 'set_with_authority': True}
        shipping = {'action': 'ships with next self-deploy', 'condition': merged}
        extras = [{'task_id': ids[1]}, {'condition': OTHER_WAIT['condition']}, shipping,
                  {**shipping, 'condition': {**merged, 'proof': proof + ' or checked'}}]
        with self.store.transaction() as db:
            db.execute("UPDATE tasks SET description='edited' WHERE id=?", (ids[1],))
            db.execute("UPDATE tasks SET labels=? WHERE id=?", (json.dumps(['on\u2011hold']), ids[2]))
            self.store.event(db, ids[3], 'app', 'review_decided', 'human', '{}')
            for key, extra in zip(ids[4:8], extras, strict=True):
                wait = json.dumps({'owner': 'agent', 'action': 'Wait', **extra})
                db.execute("UPDATE tasks SET blocker=json_set(blocker,'$.resolution',json(?)) WHERE id=?", (wait, key))
        retype = [(ids[10], 'agent', {'work_type': kind}) for kind in ('experimental', 'planned')]
        for key, actor, change in [(ids[9], 'bullpen', {'title': 'Less'}), *retype]:
            self.store.update_task(key, {'version': self.store.detail(key)['version'], **change}, actor, '', True)
        for label in ('security-review', 'Security audit'):
            guarded = self.store.create_task({'project_id': 'app', 'title': 'Held', 'labels': [label]}, 'agent')
            with self.subTest(label=label), self.assertRaises(Problem):
                self.store.update_task(guarded['id'], {'version': 1, 'labels': []}, 'agent', '')
        self.store.add_decision({'task_id': ids[8], 'what': 'Ship it?', 'outcome': 'No'}, 'bullpen-leon', False, '7')
        confirmed = {key: {'commits': ['abc1234'], 'asked': asked} for key in ids}
        confirmed[ids[9]] = {'commits': ['abc1234'], 'asked': {**asked, 'title': 'Less'}}
        confirmed[ids[2]] = {'commits': ['abc1234'], 'asked': {**asked, 'labels': ['on\u2011hold']}}
        release = dict(commit_sha='abc1234', release_id='rel-9', covers=['abc1234'], confirmed=confirmed)
        self.assertRaises(Problem, self.store.record_live_release, 'app', release, 'claude-mac', False, 'claude-mac')
        written = self.store.record_live_release('app', release, 'bullpen-release', False, 'bullpen-release')
        self.assertEqual((written['closed'], [self.store.detail(key)['status'] for key in ids]),
                         ([ids[0], ids[6]], ['done', *['blocked'] * 5, 'done', 'review', *['blocked'] * 3]))
        self.assertEqual(self.store.record_live_release('app', release, 'x', True, 'bullpen-release')['closed'], [])

    def test_bench_411_finishing_the_task_does_not_release_a_wait_on_a_missing_or_rolled_back_commit(self) -> None:
        finishing = self.store.create_task({'project_id': 'app', 'title': 'Finishing', 'status': 'ready'}, 'human')
        waiting = self.blocked(resolution={**LIVE_WAIT, 'task_id': finishing['id']})
        rolled_back = self.blocked(resolution={**OTHER_WAIT, 'task_id': finishing['id']})
        release_and_reevaluate(self.store, 'fff9999')
        undone = {'commit_sha': 'eee8888', 'release_id': 'rel-undo', 'covers': ['eee8888'], 'removed': ['fff9999']}
        self.store.record_live_release('app', undone, 'claude-mac', human=True)
        self.blocked(resolution=OTHER_WAIT)
        self.assertEqual(self.store.expire_blocks(time.time() + DAY)[0]['result'], 'waiting_condition')
        with self.store.transaction() as db:
            db.execute("UPDATE tasks SET status='done' WHERE id=?", (finishing['id'],))
            released = self.store.release_dependants(db, finishing['id'], 'agent')
        self.assertFalse({waiting['id'], rolled_back['id']} & set(released))
        self.assertEqual({self.store.detail(t['id'])['status'] for t in (waiting, rolled_back)}, {'blocked'})

    def test_bench_252_hold_cleared_wait_goes_ready_only_once_the_label_is_removed(self) -> None:
        condition = {'kind': 'hold_cleared', 'label': 'human-only'}
        blocker = self.blocker(resolution={'owner': 'agent', 'action': 'Wait', 'condition': condition})
        task = self.store.create_task({'project_id': 'app', 'title': 'Work', 'status': 'blocked',
                                       'labels': ['Human_Only'], 'blocker': blocker}, 'agent')
        self.assertEqual(self.store.expire_blocks(time.time() + DAY)[0]['result'], 'waiting_condition')
        with self.store.transaction() as db:
            db.execute("UPDATE tasks SET labels='[]' WHERE id=?", (task['id'],))
        met = self.store.expire_blocks(time.time() + 2 * DAY)
        self.assertEqual((met[0]['result'], met[0]['to']), ('retry_condition_met', 'ready'))

    def test_bench_252_only_listed_authenticated_writers_or_humans_record_and_void_releases(self) -> None:
        release = {'commit_sha': 'abc1234', 'release_id': 'rel-4', 'covers': ['abc1234']}
        with mock.patch('workbench.store.LIVE_RELEASE_WRITERS', frozenset({'release'})):
            for actor, verified in (('release', None), ('bullpen-leon', 'bullpen-leon'), ('claude-mac', 'bullpen'),
                                    ('stranger', None)):
                with self.subTest(actor=actor, verified=verified), self.assertRaises(Problem):
                    self.store.record_live_release('app', release, actor, verified_agent=verified)
            self.store.record_live_release('app', release, 'release', verified_agent='release')
            second = {'commit_sha': 'def5678', 'release_id': 'rel-5', 'covers': ['def5678']}
            written = self.store.record_live_release('app', second, 'release', verified_agent='release')
            self.assertEqual(written['commit_sha'], 'def5678')
            self.assertRaises(Problem, self.store.void_live_release, 1, 'no', 'bullpen-leon', False, 'bullpen-leon')
        for commit, covered in (('abc1234', 'def5678'), ('ABC1234', 'ABC1234')):
            bad = {'commit_sha': commit, 'release_id': 'rel-2', 'covers': [covered]}
            with self.subTest(commit=commit), self.assertRaises(Problem):
                self.store.record_live_release('app', bad, 'stranger', human=True)
        self.assertIsNone(exact_token_agent({'agent': 'claude-mac', 'scope': 'prefix'}))
        self.assertEqual(exact_token_agent({'agent': 'claude-mac', 'scope': 'exact'}), 'claude-mac')

    def test_bench_252_only_the_release_job_and_the_mac_agent_are_listed_writers(self) -> None:
        release = {'commit_sha': 'abc1234', 'release_id': 'rel-7', 'covers': ['abc1234']}
        self.assertEqual(sorted(LIVE_RELEASE_WRITERS), ['bullpen-release', 'claude-mac'])
        others = ('bullpen-leon', 'bullpen-supervisor', 'bullpen-audit', 'bullpen-x', 'bullpen', 'claude-mac:worker')
        for actor in others:
            with self.subTest(actor=actor), self.assertRaises(Problem):
                self.store.record_live_release('app', release, actor, verified_agent=actor)
        self.store.record_live_release('app', release, 'claude-mac', verified_agent='claude-mac')
        self.assertRaises(Problem, self.store.record_live_release, 'app', release, 'bullpen-release', False, 'bullpen')

    def test_bench_252_voided_release_no_longer_meets_a_wait_and_keeps_its_history(self) -> None:
        with mock.patch('workbench.store.LIVE_RELEASE_WRITERS', frozenset({'release'})):
            self.store.record_live_release('app', {'commit_sha': 'abc1234', 'release_id': 'rel-6',
                                                   'covers': ['abc1234']}, 'release', verified_agent='release')
            self.assertTrue(self.store.void_live_release(1, 'wrong', 'release', verified_agent='release')['voided'])
            with self.assertRaises(Problem):
                self.store.void_live_release(1, 'again', 'release', verified_agent='release')
        self.blocked(resolution=LIVE_WAIT)
        self.assertEqual(self.store.expire_blocks(time.time() + DAY)[0]['result'], 'waiting_condition')
        with self.store.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM live_releases WHERE release_id='rel-6'").fetchone()[0], 1)

    def test_bench_252_condition_wait_goes_stale_and_weekly_until_a_new_condition_restarts_the_count(self) -> None:
        condition = {'kind': 'commit_live', 'project': 'app', 'commit': 'abc1234'}
        task = self.blocked(resolution={'owner': 'agent', 'action': 'Wait', 'condition': condition})
        results = [self.store.expire_blocks(time.time() + day * 2 * DAY)[0]['result'] for day in range(1, 4)]
        self.assertEqual(results, ['waiting_condition', 'waiting_condition', 'stale'])
        self.assertEqual(self.store.expire_blocks(time.time() + 3 * DAY), [])
        self.assertEqual([item['id'] for item in self.store.report_stale_waits(time.time() + DAY)], [task['id']])
        with self.store.transaction() as db:
            db.execute("UPDATE tasks SET blocker=json_set(blocker,'$.resolution.condition',json(?)) WHERE id=?",
                       (json.dumps({**condition, 'commit': 'def5678'}), task['id']))
        self.assertEqual(self.store.expire_blocks(time.time() + 30 * DAY)[0]['result'], 'waiting_condition')

    def test_bench_252_wait_on_a_malformed_commit_condition_is_refused(self) -> None:
        for condition in ({'kind': 'commit_live', 'project': 'app', 'commit': 'ZZZ'},
                          {'kind': 'commit_live', 'project': 'app'},
                          {'kind': 'deploy', 'project': 'app', 'commit': 'abc1234'},
                          {'kind': 'hold_cleared', 'label': 'hold', 'commit': 'abc1234'}, {'kind': 'hold_cleared'},
                          {'kind': 'finished_live', 'project': 'app', 'commit': 'aaa1111', 'proof': 'Pass',
                           'open_check': 'no'}):
            with self.subTest(condition=condition), self.assertRaises(Problem):
                self.blocked(resolution={'owner': 'agent', 'action': 'Wait', 'condition': condition})
        self.assertRaises(Problem, self.blocked, owner='user', resolution={**LIVE_WAIT, 'owner': 'external_party'})

    def test_bench_427_finished_wait_closes_on_its_live_commit_or_goes_to_review(self) -> None:
        held, kept, back = ('review', [], False, 'agent'), ('review', [], False, 'human'), ('ready', [], False, '')
        closed, by_human = ('done', [('agent', 'release')], True, ''), ('done', [('human', 'release')], True, '')
        cases = [('closes with its proof', 'aaa1111', {}, 'aaa1111', closed),
            ('open check is reviewed', 'bbb2222', {'open_check': True, 'labels': ['release-finding']}, 'bbb2222', held),
            ('held finding', 'ccc3333', FINDING | {'labels': ['release-finding', 'needs-kevin']}, 'ccc3333', held),
            ('proof for another commit goes to review', 'eee5555', {}, 'eee9999', held),
            ('a named task still open goes to review', 'a7a7777', {'named_open': True}, 'a7a7777', held),
            ('bench 318: set without the claim goes to review', 'b3b3333', {'route': 'unclaimed'}, 'b3b3333', held),
            ('bench 318: set by the claim holder closes', 'b4b4444', {'route': 'update'}, 'b4b4444', closed),
            ('bench 318: set by a human closes', 'b5b5555', {'route': 'human'}, 'b5b5555', by_human),
            ('another project goes to review', 'b8b8888', {'project': 'other'}, 'b8b8888', held),
            ('a cancelled prerequisite goes to review', 'c9c9999', {'cancelled_prerequisite': 1}, 'c9c9999', held),
            ('a failing proof goes to review', 'd0d0000', {'failing': True}, 'd0d0000', held),
            ('bullpen 583: Kevin asked for changes', 'e1e1111', FINDING | {'kevin': True}, 'e1e1111', held),
            ('bullpen 583: agent wait on a bullpen ticket', 'e2e2222', {'home': 'bullpen'}, 'e2e2222', held),
            ('583: a human wait on one', 'e3e3333', {'home': 'bullpen', 'route': 'human'}, 'e3e3333', kept),
            ('bullpen 583: security label', 'e6e6666', {'labels': ['security-review']}, 'e6e6666', held),
            ('bench 384: open release finding', 'f1f1111', FINDING | {'open_check': True}, 'f1f1111', back)]
        self.store.save_project({'id': 'other', 'name': 'Other'}, 'human')
        for name, commit, options, proof_sha, expected in cases:
            task = finished_wait_then_released(self, commit, proof_sha, **options)
            self.assertEqual(close_record(self.store, task['id'], options.get('home', 'app')), expected, name)
        for route, editor, author in (('unclaimed', 'human', ('agent', False)), ('release', 'human', ('agent', True)),
                                      ('release', 'stranger', ('stranger', False))):
            wait = finished_wait(self, 'f0f0000', 'f0f0000', route=route)
            edit = {'version': wait['version'], 'blocker': {**wait['blocker'], 'reason': 'Typo fixed'}}
            edited = self.store.update_task(wait['id'], edit, editor, '')['blocker']['resolution']['condition']
            self.assertEqual((edited['set_by'], edited['set_with_authority']), author, f'BENCH-379: {editor} {route}')

    def test_bench_316_a_closing_wait_releases_its_dependants_once_in_either_sweep(self) -> None:
        for release_first, sha in ((True, 'f1f1111'), (False, 'f2f2222')):
            if release_first:
                release_and_reevaluate(self.store, sha)
            first = finished_wait(self, sha, sha)
            second = finished_wait(self, sha, sha, after=first['id'])
            self.store.update_task(second['id'], {'version': second['version'], 'depends_on': []}, 'agent', '')
            plain = self.blocked(resolution={'owner': 'agent', 'action': 'Wait', 'task_id': first['id']})
            swept = self.store.expire_blocks(time.time() + DAY + 60)
            if not release_first:
                self.assertEqual({item['result'] for item in swept}, {'waiting_condition'})
                release_and_reevaluate(self.store, sha)
            states = [self.store.detail(task['id'])['status'] for task in (first, second, plain)]
            self.assertEqual(states, ['done', 'done', 'ready'], release_first)
            results = [json.loads(e['body'])['result'] for e in self.store.detail(second['id'])['events']
                       if e['kind'] == 'block_expired']
            self.assertEqual(results.count('closed_on_release'), 1, release_first)

    def test_bench_317_a_diamond_shaped_dependant_is_released_once(self) -> None:
        ships = finished_wait(self, 'f3f3333', 'f3f3333')['blocker']['resolution']
        root = self.store.create_task({'project_id': 'app', 'title': 'Root'}, 'human')
        keys = [root['id']]
        for resolution in (ships, ships, {'owner': 'agent', 'action': 'Wait'}):
            keys.append(self.store.create_task(
                {'project_id': 'app', 'title': 'Work', 'status': 'blocked', 'depends_on': keys[:2],
                 'blocker': self.blocker(cause='dependency', resolution=resolution)}, 'human')['id'])
        release_and_reevaluate(self.store, 'f3f3333')
        self.store.update_task(root['id'], {'version': root['version'], 'status': 'done', 'result': 'Ok'}, 'human', '')
        self.assertEqual([self.store.detail(key)['status'] for key in keys], ['done', 'done', 'done', 'ready'])
        self.assertEqual([self.kinds(keys[2]).count('block_expired'), self.kinds(keys[2]).count('auto_done'),
                          self.kinds(keys[3]).count('dependencies_released')], [1, 1, 1])

    def test_bench_157_third_expiry_of_the_same_reason_stays_blocked_and_is_listed(self) -> None:
        task = self.blocked()
        self.assertIn('resolution.condition', task['warnings'][-1], 'bench 252: a wait with no condition is warned')
        for expiry in range(1, BLOCK_EXPIRY_LIMIT + 1):
            if expiry > 1:
                self.reblock(task['id'], self.blocker())
            swept = self.store.expire_blocks(time.time() + 2 * DAY)
            self.assertEqual([(item['expiry'], item['to']) for item in swept],
                             [(expiry, 'ready' if expiry == 1 else 'blocked')])
        now = time.time()
        self.assertEqual([item['id'] for item in self.store.report_stale_waits(now)], [task['id']])
        self.assertEqual(self.store.report_stale_waits(now + 60), [])
        self.assertEqual([item['id'] for item in self.store.report_stale_waits(now + DAY + 60)], [task['id']])
        self.assertIn('stale_wait_reported', self.kinds(task['id']))
        stuck = self.store.detail(task['id'])
        self.assertEqual((stuck['status'], stuck['blocker']['keeps_coming_back']), ('blocked', True))
        self.assertAlmostEqual(stuck['blocker']['check_after'], time.time() + 9 * DAY, delta=3600)
        self.assertEqual([(item['result'], item['to']) for item in self.store.expire_blocks(time.time() + 16 * DAY)],
                         [('stale', 'blocked')])
        row = self.store.listing_page({'view': 'list', 'status': 'blocked'})['items'][0]
        self.assertTrue(row['blocker']['keeps_coming_back'])
        edited = self.store.update_task(
            task['id'], {'version': self.store.detail(task['id'])['version'], 'title': 'Renamed'}, 'agent', '')
        self.assertTrue(edited['blocker']['keeps_coming_back'])

    def test_bench_157_upgrade_dates_existing_agent_blocks_over_48_hours(self) -> None:
        dep = self.store.create_task({'project_id': 'app', 'title': 'Dependency'}, 'agent')
        keys = [self.blocked()['id'] for _ in range(4)]
        user = self.blocked(owner='user')['id']
        waits = self.blocked(resolution={'owner': 'agent', 'action': 'Wait', 'task_id': dep['id']})['id']
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE tasks SET blocker=json_remove(blocker,'$.check_after')")
        before = time.time()
        Store(self.path)
        dates = sorted(self.store.detail(key)['blocker']['check_after'] - before for key in keys)
        self.assertEqual(len({round(d / 3600) for d in dates}), 4)
        self.assertGreater(dates[0], 11 * 3600)
        self.assertLess(dates[-1], 48 * 3600 + 60)
        self.assertAlmostEqual(dates[-1], 48 * 3600, delta=60)
        for key in (user, waits):
            self.assertIsNone(self.store.detail(key)['blocker'].get('check_after'))
        Store(self.path)
        self.assertEqual(sorted(self.store.detail(key)['blocker']['check_after'] - before for key in keys), dates)
