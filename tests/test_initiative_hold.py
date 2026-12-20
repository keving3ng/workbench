import json
import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from workbench import mcp
from workbench.claim_cache import ClaimCache
from workbench.store import Problem, Store

DISPATCH = {'machine': 'mac', 'coordinator': 'bullpen', 'model': 'm', 'effort': 'medium'}


class InitiativeHoldBench234(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'hold.db'
        self.store = Store(self.path)
        self.store.save_project({'id': 'jem', 'name': 'Jem'}, 'human')
        self.held = self.store.save_milestone({'title': 'Factory', 'dispatch_hold': True}, 'human')
        self.other = self.store.save_milestone({'title': 'Unrelated planned'}, 'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def make(self, title: str, **extra) -> dict:
        return self.store.create_task({'project_id': 'jem', 'title': title, 'status': 'ready', **extra}, 'human')

    def ready_ids(self) -> list[str]:
        return [t['id'] for t in self.store.ready_queue({'claimable': True})['items']]

    def refused(self, call: object, *args: object) -> Problem:
        with self.assertRaises(Problem) as raised:
            call(*args)
        return raised.exception

    def lift(self, actor: str = 'human', human: bool = True) -> dict:
        current = self.store.milestone_detail(self.held['id'])
        return self.store.save_milestone(
            {'version': current['version'], 'status': 'active'}, actor, self.held['id'], human
        )

    def test_bench_234_effective_and_inherited_holds_close_every_start_path(self) -> None:
        direct = self.make('Direct', milestone_id=self.held['id'], priority=1)
        parent = self.make('Parent', milestone_id=self.held['id'])
        child = self.make('Child', parent_id=parent['id'], priority=1)
        free = self.make('Unrelated', milestone_id=self.other['id'], priority=3)
        self.assertEqual(self.ready_ids(), [free['id']])
        self.assertEqual(self.store.next_task({'project_id': 'jem'}, 'a')['next_task']['id'], free['id'])
        self.assertEqual(self.refused(self.store.claim, {'project_id': 'jem'}, 'a').message, 'No ready tasks available')
        for task, inherited in ((direct, False), (child, True)):
            with self.subTest(task=task['title']):
                hold = self.store.detail(task['id'])['dispatch_hold']
                self.assertEqual((hold['code'], hold['initiative_id'], hold['inherited']),
                                 ('initiative_hold', self.held['id'], inherited))
                self.assertIn('Kevin', hold['remedy'])
                problem = self.refused(self.store.claim, {}, 'a', task['id'])
                self.assertEqual((problem.status, problem.code, problem.details['initiative_id']),
                                 (409, 'initiative_hold', self.held['id']))
                self.assertEqual(self.refused(self.store.record_dispatch, task['id'], DISPATCH, 'b').code,
                                 'initiative_hold')
        self.assertIsNone(self.store.detail(free['id'])['dispatch_hold'])
        listed = {t['id'] for t in self.store.listing({'project_id': 'jem', 'status': 'ready'})}
        self.assertTrue({direct['id'], child['id']} <= listed)
        planned = {t['id'] for t in self.store.milestone_detail(self.held['id'])['tasks']}
        self.assertEqual(planned, {direct['id'], parent['id'], child['id']})

    def test_bench_234_stale_queue_and_concurrent_hold_are_rechecked_inside_the_claim(self) -> None:
        tickets = [self.make(f'Work {n}', priority=1) for n in range(4)]
        stale = self.ready_ids()
        self.assertEqual(stale, [t['id'] for t in tickets])
        self.store.update_task(tickets[0]['id'], {'version': 1, 'milestone_id': self.held['id']}, 'human', '')
        self.assertEqual(self.refused(self.store.claim, {}, 'a', stale[0]).code, 'initiative_hold')
        racing = self.store.save_milestone({'title': 'Racing'}, 'human')
        for ticket in tickets[1:]:
            self.store.update_task(ticket['id'], {'version': 1, 'milestone_id': racing['id']}, 'human', '')
        outcomes = []
        barrier = threading.Barrier(2)

        def claim(key: str) -> None:
            barrier.wait()
            try:
                outcomes.append(('claimed', self.store.claim({}, 'a', key)['id']))
            except Problem as problem:
                outcomes.append((problem.code, key))

        def hold() -> None:
            barrier.wait()
            self.store.save_milestone({'version': 1, 'dispatch_hold': True}, 'human', racing['id'])

        workers = [threading.Thread(target=claim, args=(tickets[1]['id'],)), threading.Thread(target=hold)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        db = sqlite3.connect(self.path)
        claim_at = db.execute("SELECT max(id) FROM events WHERE kind='claim'").fetchone()[0]
        hold_at = db.execute("SELECT max(id) FROM events WHERE kind='milestone_updated'").fetchone()[0]
        db.close()
        self.assertIn(outcomes[0][0], ('claimed', 'initiative_hold'))
        self.assertEqual(outcomes[0][0] == 'claimed', bool(claim_at) and claim_at < hold_at)
        self.assertEqual(self.store.next_task({'project_id': 'jem'}, 'b')['next_task'], None)

    def test_bench_234_in_flight_work_finishes_and_released_dependants_wait_for_resumption(self) -> None:
        first = self.make('First', priority=1)
        second = self.make('Second', priority=1, milestone_id=self.held['id'], depends_on=[first['id']])
        running = self.store.claim({}, 'a', first['id'])
        self.store.update_task(first['id'], {'version': 2, 'milestone_id': self.held['id']}, 'a',
                               running['claim_token'])
        token = self.store.claim({}, 'a', first['id'], running['claim_token'], 'heartbeat')['claim_token']
        current = self.store.detail(first['id'])
        self.store.update_task(first['id'], {'version': current['version'], 'status': 'done',
                                             'result': 'Shipped with evidence'}, 'a', token)
        self.assertEqual(self.store.detail(second['id'])['blocked_by'], [])
        self.assertEqual(self.ready_ids(), [])
        problem = self.refused(self.lift, 'agent', False)
        self.assertEqual(problem.status, 403)
        self.lift()
        self.assertEqual(self.ready_ids(), [second['id']])
        self.assertEqual(self.store.detail(second['id'])['depends_on'], [first['id']])

    def test_bench_234_p0_is_expedited_but_still_waits_on_dependencies_and_project_pause(self) -> None:
        first = self.make('First', priority=2)
        urgent = self.make('Urgent', priority=0, milestone_id=self.held['id'])
        waiting = self.make('Waiting P0', priority=0, milestone_id=self.held['id'], depends_on=[first['id']])
        self.assertEqual(self.ready_ids(), [urgent['id'], first['id']])
        self.assertIsNone(self.store.detail(urgent['id'])['dispatch_hold'])
        self.assertEqual(self.refused(self.store.claim, {}, 'a', waiting['id']).code, 'unfinished_dependencies')
        self.store.save_project({'status': 'paused', 'status_reason': 'hiatus'}, 'human', 'jem')
        self.assertEqual(self.ready_ids(), [])
        self.assertEqual(self.refused(self.store.claim, {}, 'a', urgent['id']).code, 'project_paused')

    def test_bench_234_mcp_claim_names_the_hold_and_agents_cannot_lift_it(self) -> None:
        task = self.make('Held', milestone_id=self.held['id'])
        cache = ClaimCache(Path(self.directory.name) / 'claims.json')
        env = {'WORKBENCH_DB': str(self.path), 'WORKBENCH_AGENT': 'agent-a'}
        with patch.dict(os.environ, env), patch.object(mcp, 'CLAIM_CACHE', cache):
            for name, arguments, status, code in (
                ('claim', {'id': task['id']}, 409, 'initiative_hold'),
                ('save_milestone', {'id': self.held['id'], 'version': 1, 'dispatch_hold': False}, 403, None),
            ):
                with self.subTest(tool=name), self.assertRaises(RuntimeError) as raised:
                    mcp.call(name, arguments)
                text = str(raised.exception)
                self.assertTrue(text.startswith(f'HTTP {status}'), text)
                if code:
                    details = json.loads(text[text.index(' {"') + 1:])
                    self.assertEqual((details['code'], details['initiative_id']), (code, self.held['id']))
            shown = mcp.call('task', {'id': task['id']})
        self.assertEqual(shown['dispatch_hold']['initiative_id'], self.held['id'])

    def test_bench_234_migration_adds_an_off_hold_to_existing_milestones(self) -> None:
        db = sqlite3.connect(self.path)
        db.execute('PRAGMA foreign_keys=OFF')
        db.execute('ALTER TABLE milestones DROP COLUMN dispatch_hold')
        db.commit()
        db.close()
        reopened = Store(self.path)
        self.assertEqual([m['dispatch_hold'] for m in reopened.milestones({})], [False, False])
        task = self.make('Planned work', milestone_id=self.other['id'])
        self.assertEqual([t['id'] for t in reopened.ready_queue({})['items']], [task['id']])
