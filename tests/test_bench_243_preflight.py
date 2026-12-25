import json
import sqlite3
import tempfile
import time
import unittest
from itertools import product
from pathlib import Path
from types import SimpleNamespace

from test_http import QuietHandler, Socket

from workbench.store import Store

HOUR = 3600.0
LEAKED = 'token=wbt_' + 'abcdefabcdefabcdef'


class PreflightEvidenceBench243(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'db.sqlite')
        self.server = SimpleNamespace(store=self.store)
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.milestone = self.store.save_milestone({'title': 'Initiative'}, 'human')['id']
        self.held = self.store.save_milestone({'title': 'Held', 'dispatch_hold': True}, 'human')['id']

    def tearDown(self) -> None:
        self.directory.cleanup()

    def post(self, path: str, body: dict) -> tuple[int, dict]:
        raw = json.dumps(body).encode()
        head = f'POST {path} HTTP/1.0\r\nHost: localhost\r\nX-Agent: bullpen\r\nContent-Length: {len(raw)}\r\n\r\n'
        socket = Socket(head.encode() + raw)
        QuietHandler(socket, ('127.0.0.1', 1234), self.server)
        status, content = bytes(socket.output).split(b'\r\n\r\n', 1)
        return int(status.split()[1]), json.loads(content)

    def make(self, title: str, milestone: str | None = None) -> dict:
        return self.store.create_task({'project_id': 'app', 'title': title, 'status': 'ready',
                                       'milestone_id': milestone or self.milestone}, 'human')

    def result(self, task: dict, outcome: str = 'executable', *reasons: dict) -> dict:
        return {'task_id': task['id'], 'task_version': task['version'], 'outcome': outcome, 'reasons': list(reasons)}

    def views(self, key: str) -> list[dict]:
        listed = next(m for m in self.store.milestones({}) if m['id'] == key)['summary']
        return [self.store.milestone_detail(key)['summary'], listed]

    def states(self, task: dict) -> list[str]:
        return [view['member_states'][task['id']]['state'] for view in self.views(self.milestone)]

    def test_bench_243_counts_need_current_positive_evidence_in_list_and_detail(self) -> None:
        ok, changed, unsupported, missing, unchecked = (self.make(n) for n in ('Ok', 'Edit', 'Odd', 'Gone', 'New'))
        held = self.make('Held', self.held)
        checked_at = time.time() - 60
        status, body = self.post('/api/preflight', {'checked_at': checked_at, 'results': [
            self.result(ok), self.result(changed), self.result(unsupported, 'unsupported'), self.result(held),
            self.result(missing, 'refused', {'code': 'missing_project', 'message': f'no checkout, {LEAKED}'})]})
        self.assertEqual((status, [r['recorded'] for r in body['results']]), (200, [True] * 5))
        before = self.store.change_marker()
        for summary in self.views(self.milestone):
            self.assertEqual({k: v for k, v in summary['states'].items() if v},
                             {'executable': 2, 'omitted': 1, 'unsupported': 1, 'blocked': 1})
            evidence = summary['evidence']['preflight']
            self.assertEqual(evidence['runner']['status'], 'online')
            gone = next(i for i in evidence['items'] if i['id'] == missing['id'])
            self.assertEqual((gone['verdict'], gone['cause'], gone['owner']), ('refused', 'missing_project', 'kevin'))
            self.assertNotIn('abcdef', json.dumps(summary))
            self.assertEqual(next(i for i in evidence['items'] if i['id'] == unchecked['id'])['cause'], 'not_checked')
            self.assertIn(('clear_preflight', 'kevin'), {(a['action'], a['owner']) for a in summary['next_actions']})
        for view in self.views(self.held):
            self.assertEqual((view['states']['blocked'], view['next_action']['action']), (1, 'lift_hold'))
        self.assertEqual(self.store.change_marker(), before)

        self.store.update_task(changed['id'], {'version': changed['version'], 'title': 'Edited'}, 'human', '')
        status, body = self.post('/api/preflight', {'checked_at': checked_at + 1, 'results': [self.result(changed)]})
        self.assertEqual(body['results'][0], {'task_id': changed['id'], 'recorded': True, 'current': False})
        _status, body = self.post('/api/preflight', {'checked_at': checked_at - 1, 'results': [self.result(changed)]})
        self.assertEqual(body['results'][0]['reason'], 'newer_result_stored')
        check = self.views(self.milestone)[1]['member_states'][changed['id']]
        self.assertEqual((check['state'], check['evidence']['cause']), ('stale_evidence', 'scope'))

        status, body = self.post('/api/preflight/invalidate', {'cause': 'permission', 'project_id': 'app'})
        self.assertEqual((status, body['invalidated']), (200, 5))
        for summary in self.views(self.milestone):
            self.assertEqual((summary['states']['executable'], summary['states']['stale_evidence']), (0, 4))
            self.assertEqual(summary['member_states'][ok['id']]['evidence']['cause'], 'permission')
        self.post('/api/preflight', {'results': [self.result(ok, 'refused', {'code': 'permission'})]})
        refused = self.views(self.milestone)[1]['member_states'][ok['id']]
        self.assertEqual((refused['state'], refused['evidence']['owner']), ('blocked', 'kevin'))

        for change in ('heartbeats SET next_due_at=?', 'preflight_results SET expires_at=?'):
            before = self.store.change_marker()
            with sqlite3.connect(self.store.path) as db:
                db.execute(f'UPDATE {change}', (time.time() - HOUR,))
            self.assertNotEqual(self.store.change_marker(), before)
        for view in self.views(self.milestone):
            self.assertEqual(view['evidence']['preflight']['runner']['status'], 'offline')
            causes = [view['member_states'][t['id']]['evidence']['cause'] for t in (unchecked, ok)]
            self.assertEqual(causes, ['runner_offline', 'expired'])

    def test_bench_243_result_checked_before_an_invalidation_stays_stale_however_late_it_arrives(self) -> None:
        with sqlite3.connect(self.store.path) as db:
            db.execute('DROP TABLE preflight_invalidations')
        self.store = self.server.store = Store(self.store.path)
        for scope, stored in product(('project_id', 'task_ids', 'all'), (True, False)):
            with self.subTest(scope=scope, stored=stored):
                task = self.make('Late')
                if stored:
                    self.post('/api/preflight', {'checked_at': time.time() + 100, 'results': [self.result(task)]})
                before = time.time()
                target = {'project_id': 'app', 'task_ids': [task['id']], 'all': True}[scope]
                self.post('/api/preflight/invalidate', {'cause': 'permission', scope: target})
                self.post('/api/preflight', {'checked_at': before, 'results': [self.result(task)]})
                self.assertEqual(self.states(task), ['stale_evidence'] * 2)
                self.post('/api/preflight', {'results': [self.result(task)]})
                self.assertEqual(self.states(task), ['executable'] * 2)

    def test_bench_243_rejects_unknown_outcomes_and_refusals_without_reasons(self) -> None:
        task = self.make('Ticket')
        for results in ([self.result(task, 'approved')], [self.result(task, 'refused')]):
            with self.subTest(results=results):
                status, _body = self.post('/api/preflight', {'results': results})
                self.assertEqual(status, 400)
        status, _body = self.post('/api/preflight/invalidate', {'cause': 'permission'})
        self.assertEqual(status, 400)
