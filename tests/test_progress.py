import sqlite3
import tempfile
import unittest
from pathlib import Path

from proof_fixture import finished_wait

from workbench.confirmed_close import MERGED_WAIT_PROOF, RELEASE_WAIT_ACTION
from workbench.errors import Problem
from workbench.store import Store

ONE, TWO, THREE = 'a1' * 20, 'b2' * 20, 'c3' * 20
RELEASER = 'bullpen-release'


class ProgressBench354(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'db'
        self.store = Store(self.path)
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')

    @staticmethod
    def blocker(**extra) -> dict:
        return {'cause': 'dependency', 'reason': 'Merged', **extra}

    def delivered(self, commit: str = ONE, holder: str = 'worker', **receipt) -> str:
        key = self.store.create_task({'project_id': 'app', 'title': 'Work', 'status': 'ready'}, 'agent')['id']
        token = self.store.claim({}, holder, key)['claim_token']
        self.store.record_delivery(key, {'commit_sha': commit, 'branch': 'main', 'health_status': 'healthy',
                                         'live_url': 'https://app.example', **receipt}, holder, token)
        return key

    def ship(self, commit: str, *more: str, actor: str = RELEASER, **extra) -> None:
        release = {'commit_sha': commit, 'release_id': 'rel-' + commit[:2], 'covers': [commit, *more], **extra}
        self.store.record_live_release('app', release, actor, verified_agent=actor)

    def stage(self, key: str) -> str:
        now = self.store.brief(key)['now']
        self.assertEqual(now, self.store.detail(key)['now'])
        return now['stage']

    def sources(self, key: str) -> list[tuple]:
        return [(fact['fact'], fact['by'], fact['trust']) for fact in self.store.brief(key)['now']['stage_from']]

    def test_bench_354_a_self_written_receipt_never_shows_as_live(self) -> None:
        bare = self.store.create_task({'project_id': 'app', 'title': 'Old'}, 'agent')['id']
        self.assertEqual(self.store.brief(bare)['now'], {'state': 'ready', 'stage': 'not recorded'})
        key, side = self.delivered(), self.delivered(branch='wip', non_default_branch_reason='trial')
        odd = self.delivered('see the pull request')
        self.ship(TWO)
        self.assertEqual([self.stage(item) for item in (key, side, odd)],
                         ['merged, reported', 'built, reported', 'merged, reported'])
        self.assertEqual(self.sources(key), [('merged', 'worker', 'reported')])
        self.store.record_delivery(key, {'commit_sha': ONE, 'branch': 'main', 'health_status': 'healthy'}, 'human',
                                   human=True)
        self.assertEqual((self.stage(key), self.sources(key)), ('merged', [('merged', 'human', 'recorded')]))

    def test_bench_354_live_follows_the_running_release_and_old_rows_migrate(self) -> None:
        key, short, mac = self.delivered(), self.delivered(ONE[:9]), self.delivered(holder='claude-mac')
        self.ship(ONE)
        with sqlite3.connect(self.path) as db:
            drop = 'ALTER TABLE live_releases DROP COLUMN '
            db.executescript(f'{drop}removed;{drop}landed')
        self.store = Store(self.path)
        self.assertEqual([self.stage(item) for item in (key, short)], ['live, not confirmed'] * 2)
        self.assertEqual(self.sources(key), [('merged', 'worker', 'reported'), ('live', RELEASER, 'recorded')])
        later = self.delivered(TWO)
        self.ship(TWO)
        self.assertEqual([self.stage(item) for item in (key, later)], ['live, not confirmed'] * 2)
        steps = (('rolled back', lambda: self.ship(ONE), 'live, not confirmed', 'merged, no longer live'),
            ('shipped again', lambda: self.ship(TWO), 'live, not confirmed', 'live, not confirmed'),
            ('removed', lambda: self.ship(THREE, ONE, removed=[ONE[:12]]), 'merged, no longer live',
             'live, not confirmed'),
            ('voided', lambda: self.store.void_live_release(5, 'wrong', RELEASER, verified_agent=RELEASER),
             'live, not confirmed', 'live, not confirmed'), )
        for name, act, first, second in steps:
            act()
            with self.subTest(step=name):
                self.assertEqual((self.stage(key), self.stage(later)), (first, second))
        self.ship('d4' * 20, ONE, actor='claude-mac')
        self.assertEqual(self.sources(mac)[1], ('live', 'claude-mac', 'reported'))
        for removed in ('x', ['XYZ'], [THREE]):
            with self.subTest(removed=removed), self.assertRaises(Problem):
                self.ship(THREE, removed=removed)
        bare = self.store.create_task({'project_id': 'app', 'title': 'Outside'}, 'agent')['id']
        unshipped, waiting = self.delivered('f6' * 20), finished_wait(self, 'e5' * 20, 'e5' * 20)['id']
        for state, shown in (('in_effect', 'live, not confirmed'), ('partly_removed', 'partly live'),
                             ('removed', 'merged, no longer live'), ('unknown', 'merged, live state unknown')):
            entry = {'state': state, 'commits': [ONE]}
            self.ship(THREE, landed={bare: entry, later: {**entry, 'commits': [TWO]}, unshipped: entry, waiting: entry})
            with self.subTest(landed=state):
                self.assertEqual([self.stage(item) for item in (bare, later, unshipped)],
                                 [shown, shown, 'merged, reported'])
        self.assertEqual([self.store.brief(item)['now']['state'] for item in (bare, waiting)], ['ready', 'blocked'])
        for bad, actor in (({bare: entry}, 'claude-mac'), ({'x': entry}, RELEASER), ([], RELEASER),
                           ({bare: {'state': 'live', 'commits': [ONE]}}, RELEASER)):
            with self.subTest(refused=bad), self.assertRaises(Problem):
                self.ship(THREE, actor=actor, landed=bad)
        self.ship(THREE)
        self.assertEqual(self.stage(bare), 'not recorded')

    def test_bench_354_only_the_confirmed_close_reads_as_confirmed_and_only_while_live(self) -> None:
        waits = [finished_wait(self, ONE, ONE), finished_wait(self, ONE, ONE, open_check=True)]
        self.assertEqual(self.stage(waits[0]['id']), 'merged, reported')
        self.assertEqual(self.sources(waits[0]['id']), [('merged', 'agent', 'reported')])
        self.ship(ONE)
        self.assertEqual([self.store.detail(task['id'])['status'] for task in waits], ['done', 'review'])
        self.assertEqual([self.stage(task['id']) for task in waits], ['live, not confirmed'] * 2)
        condition = {'kind': 'finished_live', 'project': 'app', 'commit': TWO, 'open_check': True,
                     'proof': MERGED_WAIT_PROOF.format(commit=TWO)}
        blocker = self.blocker(resolution={'owner': 'agent', 'action': RELEASE_WAIT_ACTION, 'condition': condition})
        key = self.store.create_task({'project_id': 'app', 'title': 'Work', 'status': 'blocked', 'blocker': blocker},
                                     'human', authenticated=True)['id']
        asked = {'title': 'Work', 'description': '', 'acceptance': '', 'work_type': 'planned', 'labels': []}
        with self.store.transaction() as db:
            db.execute("UPDATE tasks SET blocker=json_set(blocker,'$.resolution.condition.set_with_authority',"
                       "json('true')) WHERE id=?", (key,))
        self.ship(TWO, confirmed={key: {'commits': [TWO], 'asked': asked}})
        self.assertEqual((self.store.detail(key)['status'], self.stage(key)), ('done', 'confirmed'))
        self.assertEqual(self.sources(key)[-1], ('confirmed', RELEASER, 'recorded'))
        self.ship(THREE, removed=[TWO])
        self.assertEqual(self.stage(key), 'merged, no longer live')
