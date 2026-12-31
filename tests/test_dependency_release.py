import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from workbench.store import BLOCK_EDGE_BACKFILL_ENV, Problem, Store


def reopen_with_backfill(path: Path, enabled: str = '1') -> Store:
    with mock.patch.dict(os.environ, {BLOCK_EDGE_BACKFILL_ENV: enabled}):
        return Store(path)


def blocker(cause: str, task_id: str = '') -> dict:
    owner = 'dependency_owner' if cause in ('dependency', 'release') else 'user'
    return {'cause': cause, 'reason': 'Waiting', 'resolution': {'owner': owner, 'action': 'Wait', 'task_id': task_id}}


class DependencyReleaseBench118(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = Store(Path(self.directory.name) / 'deps.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.first = self.make('First')
        self.second = self.make('Second')

    def make(self, title: str, **extra) -> dict:
        return self.store.create_task({'project_id': 'app', 'title': title, 'status': 'ready', **extra}, 'human')

    def waiting(self, cause: str, depends_on: list[str]) -> dict:
        return self.make('Waiting', status='blocked', blocker=blocker(cause), depends_on=depends_on)

    def finish(self, task: dict, status: str = 'done') -> dict:
        version = self.store.detail(task['id'])['version']
        data = {'version': version, 'status': status, 'result': 'Finished with evidence', 'retroactive_reason': 'test'}
        return self.store.update_task(task['id'], data, 'human', '')

    def test_last_dependency_done_moves_dependency_blocked_task_to_ready(self) -> None:
        both = [self.first['id'], self.second['id']]
        waits = [self.waiting(cause, both)['id'] for cause in ('dependency', 'release')]
        self.finish(self.first)
        self.assertEqual([self.store.detail(key)['status'] for key in waits], ['blocked'] * 2)
        self.finish(self.second)
        for released in map(self.store.detail, waits):
            self.assertEqual((released['status'], released['blocker']), ('ready', None), 'BENCH-441: release waits too')
            trigger = [e for e in released['events'] if e['kind'] == 'dependencies_released'][-1]
            self.assertIn(self.second['id'], trigger['body'])

    def refuse_claim(self, task: dict, cause: str, task_id: str) -> dict:
        claim = self.store.claim({}, 'agent', task['id'])
        return self.store.claim(
            {'to_status': 'blocked', 'blocker': blocker(cause, task_id)}, 'agent', task['id'], claim['claim_token'],
            'release')

    def test_bench_156_refused_claim_records_dependency_once_and_finishing_it_readies(self) -> None:
        self.refuse_claim(self.second, 'dependency', self.first['id'])
        current = self.store.detail(self.second['id'])
        self.store.update_task(
            self.second['id'], {'version': current['version'], 'blocker': blocker('dependency', self.first['id'])},
            'agent', '')
        blocked = self.store.detail(self.second['id'])
        self.assertEqual(blocked['depends_on'], [self.first['id']])
        self.assertEqual(len([e for e in blocked['events'] if e['kind'] == 'dependency_added']), 1)
        self.assertNotIn(self.second['id'], [t['id'] for t in self.store.ready_queue({})['items']])
        self.finish(self.first)
        released = self.store.detail(self.second['id'])
        self.assertEqual(released['status'], 'ready')
        trigger = [e for e in released['events'] if e['kind'] == 'dependencies_released'][-1]
        self.assertIn('last ticket', trigger['body'])

    def test_bench_156_dependency_block_that_would_cycle_is_refused(self) -> None:
        child = self.make('Child', parent_id=self.first['id'])
        self.store.update_task(
            self.first['id'], {'version': self.first['version'], 'depends_on': [self.second['id']]}, 'human', '')
        for task, on, expected in ((self.second, self.first, 'dependency cycle'),
                                   (child, self.first, 'completion cycle')):
            with self.subTest(expected), self.assertRaises(Problem) as raised:
                self.refuse_claim(task, 'dependency', on['id'])
            self.assertEqual(raised.exception.status, 409)
            self.assertIn(expected, raised.exception.message)
            after = self.store.detail(task['id'])
            self.assertEqual((after['status'], after['depends_on']), ('in_progress', []))

    def test_bench_252_bench_254_reopening_backfills_a_missing_block_edge_only_when_enabled(self) -> None:
        for enabled in ('1', ''):
            with self.subTest(enabled=enabled), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'db'
                store = Store(path)
                store.save_project({'id': 'app', 'name': 'App'}, 'human')
                first = store.create_task({'project_id': 'app', 'title': 'First'}, 'agent')
                waiting = self.wait_on(first['id'], store)
                with sqlite3.connect(path) as db:
                    db.execute('DELETE FROM dependencies WHERE task_id=?', (waiting['id'],))
                detail = reopen_with_backfill(path, enabled).detail(waiting['id'])
                self.assertEqual(detail['depends_on'], [first['id']] if enabled else [])
                self.assertIn('dependency_added', [e['kind'] for e in detail['events']])

    def test_bench_252_bench_261_backfill_skips_an_edge_that_would_complete_a_cycle(self) -> None:
        for parented in (False, True):
            with self.subTest(parented=parented), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'db'
                store = Store(path)
                store.save_project({'id': 'app', 'name': 'App'}, 'human')
                named = store.create_task({'project_id': 'app', 'title': 'Named'}, 'agent')
                waiting = store.create_task({'project_id': 'app', 'title': 'Waiting',
                                             'parent_id': named['id'] if parented else None}, 'agent')
                with sqlite3.connect(path) as db:
                    db.execute("UPDATE tasks SET status='blocked', blocker=? WHERE id=?",
                               (json.dumps(blocker('dependency', named['id'])), waiting['id']))
                    db.executemany('INSERT INTO dependencies VALUES(?,?)',
                                   [] if parented else [(named['id'], waiting['id'])])
                detail = reopen_with_backfill(path).detail(waiting['id'])
                self.assertEqual(detail['depends_on'], [])
                self.assertIn('dependency_backfill_skipped', [e['kind'] for e in detail['events']])

    def wait_on(self, task_id: str, store: Store | None = None) -> dict:
        return (store or self.store).create_task({'project_id': 'app', 'title': 'Waiting', 'status': 'blocked',
            'blocker': {'cause': 'external_system', 'reason': 'Waiting', 'resolution': {
                'owner': 'agent', 'action': 'Wait', 'task_id': task_id}}}, 'agent')

    def cancel_as(self, task: dict, resolution: str, reason: str) -> None:
        version = self.store.detail(task['id'])['version']
        self.store.update_task(task['id'], {'version': version, 'status': 'cancelled',
                                            'cancellation': {'resolution': resolution, 'reason': reason}}, 'human', '')

    def test_bench_252_cancelled_prerequisite_repoints_to_a_named_successor_or_holds_the_dependant(self) -> None:
        for resolution, reason, kind in (('duplicate', f"Duplicate of {self.second['id']}", 'prerequisite_repointed'),
                                         ('superseded', 'Replaced by a plan we have not written', 'prerequisite_held')):
            with self.subTest(resolution):
                prerequisite = self.make('Prerequisite')
                expected = self.second['id'] if resolution == 'duplicate' else prerequisite['id']
                waiting = self.wait_on(prerequisite['id'])
                self.cancel_as(prerequisite, resolution, reason)
                current = self.store.detail(waiting['id'])
                self.assertEqual((current['status'], current['depends_on']), ('blocked', [expected]))
                self.assertEqual(current['blocker']['resolution']['task_id'], expected)
                self.assertIn(kind, [e['kind'] for e in current['events']])
                self.assertNotIn(waiting['id'], [t['id'] for t in self.store.ready_queue({})['items']])

    def test_bench_272_ready_dependant_of_a_replaced_prerequisite_waits_for_the_replacement(self) -> None:
        for resolution in ('duplicate', 'superseded'):
            with self.subTest(resolution=resolution):
                prerequisite, replacement = self.make('Prerequisite'), self.make('Replacement')
                dependant = self.make('Dependant', depends_on=[prerequisite['id']])
                self.cancel_as(prerequisite, resolution, f"Replaced by {replacement['id']}")
                self.assertEqual(self.store.detail(dependant['id'])['depends_on'], [replacement['id']])
                self.assertNotIn(dependant['id'], [t['id'] for t in self.store.ready_queue({})['items']])
                with self.assertRaises(Problem):
                    self.store.claim({}, 'worker', dependant['id'])
                self.finish(replacement)
                self.assertIn(dependant['id'], [t['id'] for t in self.store.ready_queue({})['items']])
                unnamed = self.make('Prerequisite')
                held = self.make('Held', depends_on=[unnamed['id']])['id']
                self.cancel_as(unnamed, resolution, 'Covered by other work')
                self.assertNotIn(held, [t['id'] for t in self.store.ready_queue({})['items']])
                with self.assertRaises(Problem):
                    self.store.claim({}, 'worker', held)

    def test_bench_252_vivi_111_block_on_a_named_task_records_its_edge_and_waits_for_it_whatever_the_cause(
            self) -> None:
        waiting = self.wait_on(self.first['id'])
        self.assertEqual(self.store.detail(waiting['id'])['depends_on'], [self.first['id']])
        self.assertEqual(self.store.expire_blocks(2**33), [])
        self.assertNotIn(waiting['id'], [t['id'] for t in self.store.ready_queue({})['items']])
        with self.assertRaises(Problem):
            self.store.claim({}, 'worker', waiting['id'])
        self.finish(self.first)
        self.assertEqual(self.store.detail(waiting['id'])['status'], 'ready')
        self.assertIn(waiting['id'], [t['id'] for t in self.store.ready_queue({})['items']])
        kinds = [e['kind'] for e in self.store.detail(waiting['id'])['events']]
        self.assertLess(kinds.index('dependency_added'), kinds.index('dependencies_released'))
        running, ended = self.make('Running')['id'], blocker('dependency', self.first['id'])
        claim = self.store.claim({}, 'agent', running)
        release = {'to_status': 'blocked', 'reason': 'Needs it', 'blocker': ended}
        change = {'version': claim['version'], 'status': 'blocked', 'blocker': ended}
        for route in (lambda: self.make('Late', status='blocked', blocker=ended),
                      lambda: self.store.claim(release, 'agent', running, claim['claim_token'], 'release'),
                      lambda: self.store.update_task(running, change, 'agent', claim['claim_token'])):
            with self.assertRaisesRegex(Problem, 'already done'):
                route()
        self.cancel_as(self.second, 'wont_do', 'Dropped')
        for cause in ('dependency', 'release'):
            with self.subTest(bench_441=cause), self.assertRaisesRegex(Problem, 'already cancelled'):
                self.make('Late', status='blocked', blocker=blocker(cause, self.second['id']))

    def test_user_input_block_stays_blocked_but_is_flagged(self) -> None:
        self.enterContext(mock.patch('workbench.store.refuse_agent_kevin_blocker'))
        kevins = [('user_input', 'user', ''), ('dependency', 'user', ''), ('dependency', 'shared', 'Go'),
                  ('release', 'user', ''), ('release', 'shared', 'Go')]
        waits = [self.make('Wait', status='blocked', depends_on=[self.first['id']], blocker={**blocker(cause),
                 'resolution': {'owner': who, 'action': 'Act', 'user_action': go}})['id'] for cause, who, go in kevins]
        self.refuse_claim(self.second, 'user_input', self.first['id'])
        self.assertEqual(self.store.detail(self.second['id'])['depends_on'], [])
        self.assertFalse(self.store.detail(waits[0])['dependencies_resolved'])
        self.finish(self.first)
        now = [(t['status'], t['dependencies_resolved']) for t in map(self.store.detail, [self.second['id'], *waits])]
        self.assertEqual(now, [('blocked', False), *[('blocked', True)] * len(waits)])
        self.assertEqual([t['id'] for t in self.store.ready_queue({})['dependencies_resolved']], waits)

    def test_bench_190_refused_claim_names_blocking_tasks_and_claimable_queue_leaves_them_out(self) -> None:
        busy = self.make('Busy')
        self.store.claim({}, 'agent', busy['id'])
        dependant = self.make('Dependant', depends_on=[self.first['id'], busy['id']])
        with self.assertRaises(Problem) as raised:
            self.store.claim({}, 'agent', dependant['id'])
        self.assertEqual((raised.exception.status, raised.exception.code), (409, 'unfinished_dependencies'))
        self.assertEqual(raised.exception.details['blocking'], [
            {'id': self.first['id'], 'status': 'ready'}, {'id': busy['id'], 'status': 'in_progress'}])
        waiting = self.waiting('user_input', [self.second['id']])
        self.finish(self.second)
        with self.assertRaises(Problem) as raised:
            self.store.claim({}, 'agent', waiting['id'])
        self.assertEqual((raised.exception.status, raised.exception.code), (409, 'task_not_ready'))
        everything = self.store.ready_queue({})
        claimable = self.store.ready_queue({'claimable': 'true', 'include_paused': 'true'})
        self.assertEqual([t['id'] for t in everything['dependencies_resolved']], [waiting['id']])
        self.assertEqual(claimable['dependencies_resolved'], [])
        self.assertEqual([t['id'] for t in claimable['items']], [self.first['id']])

    def test_cancelled_dependency_counts_as_satisfied(self) -> None:
        dependant = self.make('Dependant', depends_on=[self.first['id']])
        self.assertEqual(self.store.detail(dependant['id'])['blocked_by'], [self.first['id']])
        cancelled = self.finish(self.first, 'cancelled')
        self.assertEqual(self.store.detail(dependant['id'])['blocked_by'], [])
        self.assertIn(dependant['id'], [t['id'] for t in self.store.ready_queue({})['items']])
        self.assertIn('warnings', cancelled)

    def test_blocked_without_blocker_is_refused(self) -> None:
        with self.assertRaises(Problem) as raised:
            self.make('Stuck', status='blocked')
        self.assertIn('blocker', raised.exception.message)
        with self.assertRaises(Problem):
            self.store.update_task(
                self.first['id'], {'version': self.first['version'], 'status': 'blocked'}, 'human', '')
