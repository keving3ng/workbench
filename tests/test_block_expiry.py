import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from workbench.auth import exact_token_agent
from workbench.errors import Problem
from workbench.store import BLOCK_EXPIRY_LIMIT, LIVE_RELEASE_WRITERS, Store

DAY = 86400


class BlockExpiryBench157(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'db'
        self.store = Store(self.path)
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    @staticmethod
    def blocker(owner: str = 'agent', reason: str = 'Waiting for the release', **extra) -> dict:
        return {'cause': 'custom', 'reason': reason, 'resolution': {'owner': owner, 'action': 'Check again'}, **extra}

    def blocked(self, **blocker) -> dict:
        return self.store.create_task(
            {'project_id': 'app', 'title': 'Work', 'status': 'blocked', 'blocker': self.blocker(**blocker)}, 'agent'
        )

    def kinds(self, key: str) -> list[str]:
        return [e['kind'] for e in self.store.detail(key)['events']]

    def test_bench_157_agent_block_without_a_date_gets_one_and_the_response_says_so(self) -> None:
        def via_update(blocker: dict) -> dict:
            task = self.store.create_task({'project_id': 'app', 'title': 'Work'}, 'agent')
            return self.store.update_task(task['id'], {'version': task['version'], 'status': 'blocked',
                                                       'blocker': blocker}, 'agent', '')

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
                user = route(self.blocker(owner='user'))
                self.assertIsNone(user['blocker']['check_after'])
                self.assertNotIn('warnings', user)
        dep = self.store.create_task({'project_id': 'app', 'title': 'Dependency'}, 'agent')
        waits = self.blocked(resolution={'owner': 'agent', 'action': 'Wait', 'task_id': dep['id']})
        self.assertIsNone(waits['blocker']['check_after'])
        self.assertNotIn('check_after was set', str(waits.get('warnings', '')))

    def test_bench_157_sweep_returns_an_overdue_agent_block_to_ready_once_and_leaves_user_blocks(self) -> None:
        agent = self.blocked()
        user = self.blocked(owner='user', check_after=time.time() - DAY)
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

    def test_bench_252_unchanged_wait_backs_off_and_changed_evidence_retries(self) -> None:
        task = self.blocked()
        now = time.time() + 2 * DAY
        first = self.store.expire_blocks(now)[0]
        self.assertEqual((first['result'], first['to']), ('retry_first', 'ready'))
        current = self.store.detail(task['id'])
        self.store.update_task(task['id'], {'version': current['version'], 'status': 'blocked',
                                            'blocker': self.blocker()}, 'agent', '')
        backed = self.store.expire_blocks(now + DAY)[0]
        self.assertEqual((backed['result'], backed['to']), ('backed_off', 'blocked'))
        self.assertAlmostEqual(self.store.detail(task['id'])['blocker']['check_after'], now + DAY + 2 * DAY, delta=60)
        current = self.store.detail(task['id'])
        changed = {'cause': 'custom', 'reason': 'Waiting for the release',
                   'resolution': {'owner': 'agent', 'action': 'Check the new build', 'url': 'https://example.test/build-2'}}
        self.store.update_task(task['id'], {'version': current['version'], 'status': 'blocked',
                                            'blocker': changed}, 'agent', '')
        retried = self.store.expire_blocks(now + 10 * DAY)[0]
        self.assertEqual((retried['result'], retried['to']), ('retry_changed_evidence', 'ready'))

    def test_bench_252_reworded_reason_for_the_same_wait_still_backs_off(self) -> None:
        task = self.blocked()
        now = time.time() + 2 * DAY
        self.store.expire_blocks(now)
        results = []
        for step, wording in enumerate(('Waiting for the release', 'Still waiting on the release build',
                                        'Release not yet live', 'Waiting for the next deploy'), start=1):
            current = self.store.detail(task['id'])
            self.store.update_task(task['id'], {'version': current['version'], 'status': 'blocked',
                                                'blocker': self.blocker(reason=wording)}, 'agent', '')
            results.append(self.store.expire_blocks(now + step * 10 * DAY)[0]['result'])
        self.assertEqual(results, ['backed_off', 'stale', 'stale', 'stale'])
        self.assertEqual(self.store.detail(task['id'])['status'], 'blocked')

    def test_bench_252_legacy_expiry_events_without_result_or_blocker_do_not_break_the_sweep(self) -> None:
        task = self.blocked()
        self.store.expire_blocks(time.time() + 2 * DAY)
        legacy = json.dumps({'reason': 'Waiting for the release', 'expiry': 1, 'to': 'ready'})
        with self.store.transaction() as db:
            self.store.event(db, task['id'], 'app', 'block_expired', 'sweep', legacy)
        current = self.store.detail(task['id'])
        self.store.update_task(task['id'], {'version': current['version'], 'status': 'blocked',
                                            'blocker': self.blocker()}, 'agent', '')
        swept = self.store.expire_blocks(time.time() + 4 * DAY)
        self.assertEqual([item['result'] for item in swept], ['retry_changed_evidence'])

    def test_bench_252_wait_on_a_commit_waits_for_its_check_then_goes_ready_when_the_commit_is_live(self) -> None:
        condition = {'kind': 'commit_live', 'project': 'app', 'commit': 'abc1234'}
        task = self.blocked(resolution={'owner': 'agent', 'action': 'Wait for the release', 'condition': condition})
        self.assertEqual(self.store.expire_blocks(time.time() + DAY)[0]['result'], 'waiting_condition')
        self.assertEqual(self.store.detail(task['id'])['status'], 'blocked')
        self.store.record_live_release('app', {'commit_sha': 'abc1234', 'release_id': 'rel-1',
                                               'covers': ['abc1234', 'def5678']}, 'release-writer', human=True)
        self.assertEqual(self.store.detail(task['id'])['status'], 'ready')
        self.assertEqual(self.store.expire_blocks(time.time() + 2 * DAY), [])

    def test_bench_252_recording_a_release_reassesses_a_commit_wait_at_once_not_at_its_day_check(self) -> None:
        condition = {'kind': 'commit_live', 'project': 'app', 'commit': 'abc1234'}
        task = self.blocked(resolution={'owner': 'agent', 'action': 'Wait for the release', 'condition': condition},
                            check_after=time.time() + DAY)
        other = self.blocked(resolution={'owner': 'agent', 'action': 'Wait', 'condition': {
            'kind': 'commit_live', 'project': 'app', 'commit': 'fff9999'}}, check_after=time.time() + DAY)
        self.store.record_live_release('app', {'commit_sha': 'abc1234', 'release_id': 'rel-2',
                                               'covers': ['abc1234']}, 'release-writer', human=True)
        self.assertEqual(self.store.detail(task['id'])['status'], 'ready')
        self.assertEqual(self.store.detail(other['id'])['status'], 'blocked')

    def test_bench_252_finishing_the_task_does_not_release_a_commit_wait_whose_commit_is_not_live(self) -> None:
        condition = {'kind': 'commit_live', 'project': 'app', 'commit': 'abc1234'}
        finishing = self.store.create_task({'project_id': 'app', 'title': 'Finishing', 'status': 'ready'}, 'human')
        waiting = self.blocked(resolution={'owner': 'agent', 'action': 'Wait', 'task_id': finishing['id'],
                                           'condition': condition})
        with self.store.transaction() as db:
            db.execute("UPDATE tasks SET status='done' WHERE id=?", (finishing['id'],))
            released = self.store.release_dependants(db, finishing['id'], 'agent')
        self.assertNotIn(waiting['id'], released)
        self.assertEqual(self.store.detail(waiting['id'])['status'], 'blocked')

    def test_bench_252_new_condition_restarts_the_stale_count(self) -> None:
        first = {'kind': 'commit_live', 'project': 'app', 'commit': 'abc1234'}
        second = {'kind': 'commit_live', 'project': 'app', 'commit': 'def5678'}
        task = self.blocked(resolution={'owner': 'agent', 'action': 'Wait', 'condition': first})
        for day in (1, 2):
            self.store.expire_blocks(time.time() + day * 2 * DAY)
        with self.store.transaction() as db:
            db.execute("UPDATE tasks SET blocker=json_set(blocker,'$.resolution.condition',json(?)) WHERE id=?",
                       (json.dumps(second), task['id']))
        results = [self.store.expire_blocks(time.time() + day * 2 * DAY)[0]['result'] for day in (5, 6)]
        self.assertEqual(results, ['waiting_condition', 'waiting_condition'])

    def test_bench_252_hold_cleared_wait_goes_ready_only_once_the_label_is_removed(self) -> None:
        condition = {'kind': 'hold_cleared', 'label': 'human-only'}
        blocker = self.blocker(resolution={'owner': 'agent', 'action': 'Wait', 'condition': condition})
        task = self.store.create_task({'project_id': 'app', 'title': 'Work', 'status': 'blocked',
                                       'labels': ['human-only'], 'blocker': blocker}, 'agent')
        self.assertEqual(self.store.expire_blocks(time.time() + DAY)[0]['result'], 'waiting_condition')
        with self.store.transaction() as db:
            db.execute("UPDATE tasks SET labels='[]' WHERE id=?", (task['id'],))
        met = self.store.expire_blocks(time.time() + 2 * DAY)
        self.assertEqual((met[0]['result'], met[0]['to']), ('retry_condition_met', 'ready'))

    def test_bench_252_only_listed_authenticated_writers_or_humans_record_and_void_releases(self) -> None:
        release = {'commit_sha': 'abc1234', 'release_id': 'rel-4', 'covers': ['abc1234']}
        with mock.patch('workbench.store.LIVE_RELEASE_WRITERS', frozenset({'release'})):
            for actor, verified in (('release', None), ('bullpen-leon', 'bullpen-leon'), ('claude-mac', 'bullpen')):
                with self.subTest(actor=actor, verified=verified), self.assertRaises(Problem):
                    self.store.record_live_release('app', release, actor, verified_agent=verified)
            self.store.record_live_release('app', release, 'release', verified_agent='release')
            written = self.store.record_live_release('app', {'commit_sha': 'def5678', 'release_id': 'rel-5',
                                                             'covers': ['def5678']}, 'release',
                                                             verified_agent='release')
            self.assertEqual(written['commit_sha'], 'def5678')
            with self.assertRaises(Problem):
                self.store.void_live_release(1, 'wrong commit', 'bullpen-leon', verified_agent='bullpen-leon')

    def test_bench_252_only_the_release_job_and_the_mac_agent_are_listed_writers(self) -> None:
        release = {'commit_sha': 'abc1234', 'release_id': 'rel-7', 'covers': ['abc1234']}
        self.assertEqual(sorted(LIVE_RELEASE_WRITERS), ['bullpen-release', 'claude-mac'])
        others = ('bullpen-leon', 'bullpen-supervisor', 'bullpen-audit', 'bullpen-x', 'bullpen', 'claude-mac:worker')
        for actor in others:
            with self.subTest(actor=actor), self.assertRaises(Problem):
                self.store.record_live_release('app', release, actor, verified_agent=actor)
        self.store.record_live_release('app', release, 'claude-mac', verified_agent='claude-mac')
        with self.assertRaises(Problem):
            self.store.record_live_release('app', release, 'bullpen-release', verified_agent='bullpen')

    def test_bench_252_a_prefix_token_speaks_for_no_agent_so_it_cannot_record_or_void(self) -> None:
        release = {'commit_sha': 'abc1234', 'release_id': 'rel-8', 'covers': ['abc1234']}
        with mock.patch('workbench.store.LIVE_RELEASE_WRITERS', frozenset({'claude-mac'})):
            self.assertIsNone(exact_token_agent({'agent': 'claude-mac', 'scope': 'prefix'}))
            self.assertEqual(exact_token_agent({'agent': 'claude-mac', 'scope': 'exact'}), 'claude-mac')
            with self.assertRaises(Problem):
                prefix_agent = exact_token_agent({'agent': 'claude-mac', 'scope': 'prefix'})
                self.store.record_live_release('app', release, 'claude-mac', verified_agent=prefix_agent)

    def test_bench_252_voided_release_no_longer_meets_a_wait_and_keeps_its_history(self) -> None:
        condition = {'kind': 'commit_live', 'project': 'app', 'commit': 'abc1234'}
        with mock.patch('workbench.store.LIVE_RELEASE_WRITERS', frozenset({'release'})):
            self.store.record_live_release('app', {'commit_sha': 'abc1234', 'release_id': 'rel-6',
                                                   'covers': ['abc1234']}, 'release', verified_agent='release')
            voided = self.store.void_live_release(self.store_release_id('rel-6'), 'recorded for the wrong ticket',
                                                  'release', verified_agent='release')
            self.assertTrue(voided['voided'])
            with self.assertRaises(Problem):
                self.store.void_live_release(self.store_release_id('rel-6'), 'again', 'release',
                                             verified_agent='release')
        task = self.blocked(resolution={'owner': 'agent', 'action': 'Wait', 'condition': condition})
        self.assertEqual(self.store.expire_blocks(time.time() + DAY)[0]['result'], 'waiting_condition')
        self.assertEqual(self.store.detail(task['id'])['status'], 'blocked')
        with self.store.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM live_releases WHERE release_id='rel-6'").fetchone()[0], 1)

    def store_release_id(self, release_id: str) -> int:
        with self.store.transaction() as db:
            return int(db.execute('SELECT id FROM live_releases WHERE release_id=?', (release_id,)).fetchone()[0])

    def test_bench_252_short_commit_in_a_wait_matches_the_full_sha_in_a_release(self) -> None:
        condition = {'kind': 'commit_live', 'project': 'app', 'commit': 'abc1234'}
        task = self.blocked(resolution={'owner': 'agent', 'action': 'Wait', 'condition': condition})
        self.store.record_live_release('app', {'commit_sha': 'abc1234def5678', 'release_id': 'rel-3',
                                               'covers': ['abc1234def5678']}, 'release-writer', human=True)
        self.assertEqual(self.store.detail(task['id'])['status'], 'ready')

    def test_bench_252_live_release_records_only_from_writers_and_with_the_commit_listed(self) -> None:
        valid = {'commit_sha': 'abc1234', 'release_id': 'rel-2', 'covers': ['abc1234']}
        with self.assertRaises(Problem):
            self.store.record_live_release('app', valid, 'stranger')
        for bad in ({'commit_sha': 'abc1234', 'release_id': 'rel-2', 'covers': ['def5678']},
                    {'commit_sha': 'ABC1234', 'release_id': 'rel-2', 'covers': ['ABC1234']}):
            with self.subTest(bad=bad), self.assertRaises(Problem):
                self.store.record_live_release('app', bad, 'stranger', human=True)

    def test_bench_252_condition_wait_becomes_stale_and_weekly_without_a_release_report(self) -> None:
        condition = {'kind': 'commit_live', 'project': 'app', 'commit': 'abc1234'}
        task = self.blocked(resolution={'owner': 'agent', 'action': 'Wait', 'condition': condition})
        results = []
        for day in range(1, 4):
            results.append(self.store.expire_blocks(time.time() + day * 2 * DAY)[0]['result'])
        self.assertEqual(results, ['waiting_condition', 'waiting_condition', 'stale'])
        self.assertEqual(self.store.expire_blocks(time.time() + 3 * DAY)[0:1], [])
        self.assertEqual([item['id'] for item in self.store.report_stale_waits(time.time() + DAY)], [task['id']])

    def test_bench_252_wait_on_a_malformed_commit_condition_is_refused(self) -> None:
        for condition in ({'kind': 'commit_live', 'project': 'app', 'commit': 'ZZZ'},
                          {'kind': 'commit_live', 'project': 'app'},
                          {'kind': 'deploy', 'project': 'app', 'commit': 'abc1234'},
                          {'kind': 'hold_cleared', 'label': 'human-only', 'commit': 'abc1234'},
                          {'kind': 'hold_cleared'},
                          {'kind': 'finished_live', 'project': 'app', 'commit': 'aaa1111', 'proof': 'Tests pass'},
                          {'kind': 'finished_live', 'project': 'app', 'commit': 'aaa1111', 'proof': '',
                           'open_check': False},
                          {'kind': 'finished_live', 'project': 'app', 'commit': 'aaa1111', 'proof': 'Tests pass',
                           'open_check': 'no'}):
            with self.subTest(condition=condition), self.assertRaises(Problem):
                self.blocked(resolution={'owner': 'agent', 'action': 'Wait', 'condition': condition})

    def test_bench_252_condition_on_a_user_owned_wait_is_refused(self) -> None:
        condition = {'kind': 'commit_live', 'project': 'app', 'commit': 'abc1234'}
        with self.assertRaises(Problem):
            self.blocked(owner='user', resolution={'owner': 'user', 'action': 'Decide', 'condition': condition})

    def test_bench_252_agent_wait_without_a_structured_condition_is_warned_not_refused(self) -> None:
        task = self.blocked()
        self.assertIn('resolution.condition', task['warnings'][-1])

    def test_bench_252_stale_waits_are_reported_once_a_day_in_the_task_history(self) -> None:
        task = self.blocked()
        for expiry in range(1, BLOCK_EXPIRY_LIMIT + 1):
            if expiry > 1:
                current = self.store.detail(task['id'])
                self.store.update_task(task['id'], {'version': current['version'], 'status': 'blocked',
                                                    'blocker': self.blocker()}, 'agent', '')
            self.store.expire_blocks(time.time() + 2 * DAY)
        now = time.time()
        self.assertEqual([item['id'] for item in self.store.report_stale_waits(now)], [task['id']])
        self.assertEqual(self.store.report_stale_waits(now + 60), [])
        self.assertEqual([item['id'] for item in self.store.report_stale_waits(now + DAY + 60)], [task['id']])
        self.assertIn('stale_wait_reported', self.kinds(task['id']))

    def test_bench_157_third_expiry_of_the_same_reason_stays_blocked_and_is_listed(self) -> None:
        task = self.blocked()
        for expiry in range(1, BLOCK_EXPIRY_LIMIT + 1):
            if expiry > 1:
                current = self.store.detail(task['id'])
                self.store.update_task(task['id'], {'version': current['version'], 'status': 'blocked',
                                                    'blocker': self.blocker()}, 'agent', '')
            swept = self.store.expire_blocks(time.time() + 2 * DAY)
            self.assertEqual([(item['expiry'], item['to']) for item in swept],
                             [(expiry, 'ready' if expiry == 1 else 'blocked')])
        stuck = self.store.detail(task['id'])
        self.assertEqual(stuck['status'], 'blocked')
        self.assertEqual(stuck['blocker']['keeps_coming_back'], True)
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
        self.assertEqual(
            sorted(self.store.detail(key)['blocker']['check_after'] - before for key in keys), dates)


class FinishedWaitBench427(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def finished_wait(self, commit: str, open_check: bool = False, labels: list[str] | None = None) -> dict:
        condition = {'kind': 'finished_live', 'project': 'app', 'commit': commit,
                     'proof': 'Tests pass; reviewed.', 'open_check': open_check}
        blocker = {'cause': 'dependency', 'reason': 'Waits for the release',
                   'resolution': {'owner': 'agent', 'action': 'Ships with the release', 'condition': condition}}
        return self.store.create_task(
            {'project_id': 'app', 'title': 'Work', 'status': 'blocked', 'labels': labels or [], 'blocker': blocker},
            'agent')

    def test_bench_427_finished_wait_closes_on_its_live_commit_or_goes_to_review(self) -> None:
        cases = [
            ('closes with its proof', 'aaa1111', {}, 'aaa1111', 'done'),
            ('open check goes to review', 'bbb2222', {'open_check': True}, 'bbb2222', 'review'),
            ('human hold goes to review', 'ccc3333', {'labels': ['needs-kevin']}, 'ccc3333', 'review'),
            ('commit not live stays blocked', 'ddd4444', {}, 'fff9999', 'blocked'),
        ]
        for name, commit, options, released, expected in cases:
            with self.subTest(name):
                task = self.finished_wait(commit, **options)
                self.store.record_live_release('app', {'commit_sha': released, 'release_id': 'rel-' + released,
                                                      'covers': [released]}, 'claude-mac', human=True)
                detail = self.store.detail(task['id'])
                self.assertEqual(detail['status'], expected)
                if expected == 'done':
                    self.assertIn('Tests pass; reviewed.', detail['result'])
                    self.assertEqual(detail['events'][-1]['actor'], 'lease-sweep')


if __name__ == '__main__':
    unittest.main()
