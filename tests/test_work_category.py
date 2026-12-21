import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workbench import mcp
from workbench.claim_cache import ClaimCache
from workbench.store import Problem, Store

DISPATCH = {'machine': 'mac', 'coordinator': 'bullpen', 'model': 'm', 'effort': 'medium'}


class WorkCategoryBench236(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'category.db'
        self.store = Store(self.path)
        self.store.save_project({'id': 'overpour', 'name': 'Overpour', 'work_category': 'product'}, 'human')
        self.store.save_project({'id': 'cafe', 'name': 'Cafe', 'work_category': 'product'}, 'human')
        self.store.save_project({'id': 'loose', 'name': 'Loose'}, 'human')
        self.store.save_milestone({'title': 'Other'}, 'human')
        self.store.save_milestone({'title': 'Other two'}, 'human')
        factory = {'title': 'Model factory', 'work_category': 'factory'}
        self.factory = self.store.save_milestone(factory, 'human', human=True)

    def tearDown(self) -> None:
        self.directory.cleanup()

    def make(self, project: str, title: str, **extra) -> dict:
        return self.store.create_task({'project_id': project, 'title': title, 'status': 'ready', **extra}, 'human')

    def category(self, task: dict) -> dict:
        return self.store.detail(task['id'])['effective_category']

    def events(self, kind: str) -> list[dict]:
        db = sqlite3.connect(self.path)
        rows = db.execute('SELECT body FROM events WHERE kind=? ORDER BY id', (kind,)).fetchall()
        db.close()
        return [json.loads(r[0]) for r in rows]

    def test_bench_236_intent_beats_milestone_beats_project_and_p0_never_decides(self) -> None:
        self.assertEqual(self.factory['id'], 'I-M3')
        parent = self.make('overpour', 'Model factory pipeline', milestone_id='I-M3')
        cases = (
            (parent, 'factory', 'milestone', 'I-M3', []),
            (self.make('overpour', 'Factory step', parent_id=parent['id']), 'factory', 'milestone', 'I-M3', []),
            (self.make('cafe', 'Fix the cafe app deploy config', labels=['infra']), 'product', 'project', 'cafe', []),
            (self.make('overpour', 'Review the factory run', milestone_id='I-M3', work_category='evaluation'),
             'evaluation', 'ticket', None, []),
            (self.make('cafe', 'Checkout is down', priority=0, work_category='emergency'),
             'emergency', 'ticket', None, []),
            (self.make('overpour', 'Urgent factory fix', priority=0, milestone_id='I-M3'),
             'factory', 'milestone', 'I-M3', []),
            (self.make('loose', 'Unsorted'), 'product', 'fallback', None, ['category_missing']),
            (self.make('cafe', 'Labelled', labels=['Emergency']), 'product', 'project', 'cafe',
             ['category_ambiguous']),
        )
        for task, category, source, source_id, issues in cases:
            with self.subTest(task=task['title']):
                found = self.category(task)
                expected_id = source_id or (task['id'] if source == 'ticket' else None)
                self.assertEqual((found['category'], found['source'], found['source_id']),
                                 (category, source, expected_id))
                self.assertEqual([i['code'] for i in found['issues']], issues)
        with self.assertRaises(Problem):
            self.make('cafe', 'Bad', work_category='urgent')

    def test_bench_236_changes_are_audited_and_runs_keep_their_start_snapshot(self) -> None:
        task = self.make('overpour', 'Factory job', milestone_id='I-M3')
        claimed = self.store.claim({}, 'agent', task['id'])
        dispatch = json.loads(self.store.record_dispatch(task['id'], DISPATCH, 'bullpen')['body'])
        self.assertEqual(dispatch['work_category'], {'category': 'factory', 'source': 'milestone', 'source_id': 'I-M3'})
        self.store.update_task(task['id'], {'version': 2, 'work_category': 'evaluation'}, 'agent',
                               claimed['claim_token'])
        self.assertEqual(self.events('updated')[-1], {'work_category': 'evaluation'})
        self.store.save_milestone({'version': 1, 'work_category': 'product'}, 'human', 'I-M3', True)
        self.assertEqual(self.events('milestone_updated')[-1]['work_category_from'], 'factory')
        self.store.save_project({'work_category': 'factory'}, 'human', 'loose')
        self.assertEqual(self.events('project_category_changed')[-1], {'from': None, 'to': 'factory'})
        self.assertEqual(self.events('dispatch')[0]['work_category']['category'], 'factory')
        self.assertEqual(self.category(task)['category'], 'evaluation')
        for call, args in (
            (self.store.save_milestone, ({'version': 2, 'work_category': 'emergency'}, 'agent', 'I-M3', False)),
            (self.store.save_project, ({'work_category': 'product'}, 'agent', 'loose')),
            (self.store.save_milestone, ({'title': 'Agent initiative', 'work_category': 'factory'}, 'agent')),
        ):
            with self.subTest(call=call.__name__), self.assertRaises(Problem) as raised:
                call(*args)
            self.assertEqual(raised.exception.status, 403)

    def test_bench_236_mcp_editor_fields_and_queue_show_category_and_provenance(self) -> None:
        task = self.make('overpour', 'Factory job', milestone_id='I-M3')
        cache = ClaimCache(Path(self.directory.name) / 'claims.json')
        env = {'WORKBENCH_DB': str(self.path), 'WORKBENCH_AGENT': 'agent-a'}
        with patch.dict(os.environ, env), patch.object(mcp, 'CLAIM_CACHE', cache):
            queued = mcp.call('ready_queue', {})['items'][0]
            self.assertEqual((queued['work_category'], queued['effective_category']['source']), (None, 'milestone'))
            mcp.call('update_task', {'id': task['id'], 'version': 1, 'work_category': 'emergency'})
            shown = mcp.call('task', {'id': task['id']})
        self.assertEqual((shown['work_category'], shown['effective_category']['category']), ('emergency', 'emergency'))

    def test_bench_236_migration_adds_empty_categories_and_keeps_history(self) -> None:
        task = self.make('cafe', 'Old ticket')
        db = sqlite3.connect(self.path)
        db.execute('PRAGMA foreign_keys=OFF')
        for table in ('tasks', 'milestones', 'projects'):
            db.execute(f'ALTER TABLE {table} DROP COLUMN work_category')
        before = db.execute('SELECT id,kind,body FROM events ORDER BY id').fetchall()
        db.commit()
        db.close()
        reopened = Store(self.path)
        found = reopened.detail(task['id'])
        self.assertEqual((found['work_category'], found['effective_category']['source']), (None, 'fallback'))
        db = sqlite3.connect(self.path)
        self.assertEqual(db.execute('SELECT id,kind,body FROM events ORDER BY id').fetchall(), before)
        db.close()
