import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from workbench.store import BLOCK_EDGE_BACKFILL_ENV, Problem, Store


def reopen_with_backfill(path: Path) -> Store:
    with mock.patch.dict(os.environ, {BLOCK_EDGE_BACKFILL_ENV: '1'}):
        return Store(path)


def blocker(cause: str, task_id: str = '') -> dict:
    return {
        'cause': cause,
        'reason': 'Waiting',
        'resolution': {
            'owner': 'dependency_owner' if cause == 'dependency' else 'user',
            'action': 'Wait',
            'task_id': task_id,
        },
    }


class DependencyReleaseBench118(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'deps.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.first = self.make('First')
        self.second = self.make('Second')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def make(self, title: str, **extra) -> dict:
        return self.store.create_task({'project_id': 'app', 'title': title, 'status': 'ready', **extra}, 'human')

    def waiting(self, cause: str, depends_on: list[str]) -> dict:
        return self.make('Waiting', status='blocked', blocker=blocker(cause), depends_on=depends_on)

    def finish(self, task: dict, status: str = 'done') -> dict:
        current = self.store.detail(task['id'])
        return self.store.update_task(
            task['id'],
            {
                'version': current['version'],
                'status': status,
                'result': 'Finished with evidence',
                'retroactive_reason': 'test',
            },
            'human',
            '',
        )

    def test_last_dependency_done_moves_dependency_blocked_task_to_ready(self) -> None:
        waiting = self.waiting('dependency', [self.first['id'], self.second['id']])
        self.finish(self.first)
        self.assertEqual(self.store.detail(waiting['id'])['status'], 'blocked')
        self.finish(self.second)
        released = self.store.detail(waiting['id'])
        self.assertEqual((released['status'], released['blocker']), ('ready', None))
        trigger = [e for e in released['events'] if e['kind'] == 'dependencies_released'][-1]
        self.assertIn(self.second['id'], trigger['body'])

    def refuse_claim(self, task: dict, cause: str, task_id: str) -> dict:
        claim = self.store.claim({}, 'agent', task['id'])
        return self.store.claim(
            {'to_status': 'blocked', 'blocker': blocker(cause, task_id)}, 'agent', task['id'], claim['claim_token'],
            'release',
        )

    def test_bench_156_refused_claim_records_dependency_once_and_finishing_it_readies(self) -> None:
        self.refuse_claim(self.second, 'dependency', self.first['id'])
        current = self.store.detail(self.second['id'])
        self.store.update_task(
            self.second['id'], {'version': current['version'], 'blocker': blocker('dependency', self.first['id'])},
            'agent', '',
        )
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
            self.first['id'], {'version': self.first['version'], 'depends_on': [self.second['id']]}, 'human', ''
        )
        for task, on, expected in ((self.second, self.first, 'dependency cycle'),
                                   (child, self.first, 'completion cycle')):
            with self.subTest(expected), self.assertRaises(Problem) as raised:
                self.refuse_claim(task, 'dependency', on['id'])
            self.assertEqual(raised.exception.status, 409)
            self.assertIn(expected, raised.exception.message)
            after = self.store.detail(task['id'])
            self.assertEqual((after['status'], after['depends_on']), ('in_progress', []))

    def test_bench_252_block_on_a_named_task_records_its_edge_whatever_the_cause(self) -> None:
        waiting = self.store.create_task({
            'project_id': self.first['project_id'], 'title': 'Waiting on a Manta failure', 'status': 'blocked',
            'blocker': {**blocker('external_system', self.first['id']),
                        'resolution': {'owner': 'agent', 'action': 'Wait', 'task_id': self.first['id']}},
        }, 'agent')
        self.assertEqual(self.store.detail(waiting['id'])['depends_on'], [self.first['id']])
        self.assertEqual(self.store.expire_blocks(2**33), [])
        self.assertNotIn(waiting['id'], [t['id'] for t in self.store.ready_queue({})['items']])
        self.finish(self.first)
        self.assertEqual(self.store.detail(waiting['id'])['status'], 'ready')

    def test_bench_252_reopening_the_store_backfills_a_missing_block_edge(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'db'
            store = Store(path)
            store.save_project({'id': 'app', 'name': 'App'}, 'human')
            first = store.create_task({'project_id': 'app', 'title': 'First'}, 'agent')
            waiting = store.create_task({
                'project_id': 'app', 'title': 'Waiting', 'status': 'blocked',
                'blocker': {**blocker('external_system', first['id']),
                            'resolution': {'owner': 'agent', 'action': 'Wait', 'task_id': first['id']}},
            }, 'agent')
            with sqlite3.connect(path) as db:
                db.execute('DELETE FROM dependencies WHERE task_id=?', (waiting['id'],))
            reopened = reopen_with_backfill(path)
            self.assertEqual(reopened.detail(waiting['id'])['depends_on'], [first['id']])
            kinds = [e['kind'] for e in reopened.detail(waiting['id'])['events']]
            self.assertIn('dependency_added', kinds)

    def test_bench_254_backfill_is_off_by_default_and_changes_no_existing_rows(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'db'
            store = Store(path)
            store.save_project({'id': 'app', 'name': 'App'}, 'human')
            first = store.create_task({'project_id': 'app', 'title': 'First'}, 'agent')
            waiting = store.create_task({
                'project_id': 'app', 'title': 'Waiting', 'status': 'blocked',
                'blocker': {**blocker('external_system', first['id']),
                            'resolution': {'owner': 'agent', 'action': 'Wait', 'task_id': first['id']}},
            }, 'agent')
            with sqlite3.connect(path) as db:
                db.execute('DELETE FROM dependencies WHERE task_id=?', (waiting['id'],))
            with mock.patch.dict(os.environ, {BLOCK_EDGE_BACKFILL_ENV: ''}):
                reopened = Store(path)
            self.assertEqual(reopened.detail(waiting['id'])['depends_on'], [])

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

    def wait_on(self, task_id: str) -> dict:
        return self.store.create_task({
            'project_id': 'app', 'title': 'Waiting', 'status': 'blocked',
            'blocker': {'cause': 'external_system', 'reason': 'Waiting', 'resolution': {
                'owner': 'agent', 'action': 'Wait', 'task_id': task_id}},
        }, 'agent')

    def cancel_as(self, task: dict, resolution: str, reason: str) -> None:
        current = self.store.detail(task['id'])
        self.store.update_task(task['id'], {
            'version': current['version'], 'status': 'cancelled',
            'cancellation': {'resolution': resolution, 'reason': reason},
        }, 'human', '')

    def test_bench_252_prerequisite_cancelled_as_duplicate_repoints_to_the_named_successor(self) -> None:
        waiting = self.wait_on(self.first['id'])
        self.cancel_as(self.first, 'duplicate', f"Duplicate of {self.second['id']}")
        current = self.store.detail(waiting['id'])
        self.assertEqual((current['status'], current['depends_on']), ('blocked', [self.second['id']]))
        self.assertEqual(current['blocker']['resolution']['task_id'], self.second['id'])
        self.assertIn('prerequisite_repointed', [e['kind'] for e in current['events']])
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

    def test_bench_252_prerequisite_cancelled_as_superseded_without_successor_holds_the_dependant(self) -> None:
        waiting = self.wait_on(self.first['id'])
        self.cancel_as(self.first, 'superseded', 'Replaced by a plan we have not written')
        current = self.store.detail(waiting['id'])
        self.assertEqual((current['status'], current['depends_on']), ('blocked', [self.first['id']]))
        self.assertIn('prerequisite_held', [e['kind'] for e in current['events']])

    def test_bench_252_vivi_111_shaped_wait_is_not_redispatched_or_claimed_before_its_prerequisite_finishes(
            self) -> None:
        waiting = self.wait_on(self.first['id'])
        self.assertEqual(self.store.expire_blocks(2**33), [])
        with self.assertRaises(Problem):
            self.store.claim({}, 'worker', waiting['id'])
        self.finish(self.first)
        self.assertEqual(self.store.detail(waiting['id'])['status'], 'ready')
        self.assertIn(waiting['id'], [t['id'] for t in self.store.ready_queue({})['items']])
        kinds = [e['kind'] for e in self.store.detail(waiting['id'])['events']]
        self.assertLess(kinds.index('dependency_added'), kinds.index('dependencies_released'))

    def test_user_input_block_stays_blocked_but_is_flagged(self) -> None:
        waiting = self.waiting('user_input', [self.first['id']])
        self.refuse_claim(self.second, 'user_input', self.first['id'])
        self.assertEqual(self.store.detail(self.second['id'])['depends_on'], [])
        self.assertFalse(self.store.detail(waiting['id'])['dependencies_resolved'])
        self.finish(self.first)
        self.assertEqual(self.store.detail(self.second['id'])['status'], 'blocked')
        after = self.store.detail(waiting['id'])
        self.assertEqual(after['status'], 'blocked')
        self.assertTrue(after['dependencies_resolved'])
        self.assertEqual([t['id'] for t in self.store.ready_queue({})['dependencies_resolved']], [waiting['id']])

    def test_bench_190_refused_claim_names_blocking_tasks_and_claimable_queue_leaves_them_out(self) -> None:
        busy = self.make('Busy')
        self.store.claim({}, 'agent', busy['id'])
        dependant = self.make('Dependant', depends_on=[self.first['id'], busy['id']])
        with self.assertRaises(Problem) as raised:
            self.store.claim({}, 'agent', dependant['id'])
        self.assertEqual((raised.exception.status, raised.exception.code), (409, 'unfinished_dependencies'))
        self.assertEqual(raised.exception.details['blocking'], [
            {'id': self.first['id'], 'status': 'ready'}, {'id': busy['id'], 'status': 'in_progress'},
        ])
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
                self.first['id'], {'version': self.first['version'], 'status': 'blocked'}, 'human', ''
            )


if __name__ == '__main__':
    unittest.main()

