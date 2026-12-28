import tempfile
import unittest
from pathlib import Path

import test_http

from workbench.routes import RouteContext, export, list_tasks, milestone_detail, ready_queue, review_queue
from workbench.store import Store

ACTIVE_COUNT = 120
PAGE = 100


class TaskListTotalsBench117(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = Store(Path(self.directory.name) / 'list.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        for number in range(ACTIVE_COUNT):
            self.store.create_task(
                {'project_id': 'app', 'title': f'Ready {number}', 'status': 'ready', 'priority': 1}, 'human'
            )
        newest = self.store.create_task(
            {'project_id': 'app', 'title': 'Running', 'status': 'ready', 'priority': 1}, 'human'
        )
        claim = self.store.claim({}, 'agent', newest['id'])
        self.running = claim['id']

    def test_default_list_puts_in_progress_first_and_counts_are_exact(self) -> None:
        items = self.store.listing({'status': 'active'})
        self.assertEqual(len(items), PAGE)
        self.assertEqual(items[0]['id'], self.running)
        counts = self.store.status_counts({})
        self.assertEqual((counts['ready'], counts['in_progress']), (ACTIVE_COUNT, 1))

    def test_list_response_reports_total_and_next_offset(self) -> None:
        for offset, expected_next in ((0, PAGE), (PAGE, None)):
            with self.subTest(offset=offset):
                context = RouteContext(
                    store=self.store,
                    actor='agent',
                    query={'status': 'active', 'offset': str(offset)},
                    read_body=dict,
                    has_body=lambda: False,
                )
                body = list_tasks(context).data
                self.assertEqual(body['total'], ACTIVE_COUNT + 1)
                self.assertEqual(body['next_offset'], expected_next)
        wanted = self.store.create_task(
            {'project_id': 'app', 'title': 'Later', 'status': 'ready', 'priority': 3, 'labels': ['Rare']}, 'human')
        for filters in ({'priority': '3'}, {'label': 'rare'}):
            self.assertEqual([task['id'] for task in self.store.listing(filters)], [wanted['id']], 'BENCH-379')


class StatementCountBench306(unittest.TestCase):
    def add_rows(self, store: Store, milestone: str, copies: int) -> None:
        proposal = {'project_id': 'app', 'title': 'Plan', 'content': 'Text', 'kind': 'proposal'}
        blocker = {'cause': 'verification', 'reason': 'Paused', 'resolution': {'owner': 'agent', 'action': 'Look'}}
        shared = {'project_id': 'app', 'milestone_id': milestone}
        for _ in range(copies):
            parent, prerequisite, waiting, review = (
                store.create_task({**shared, 'title': title, **extra}, 'human')['id']
                for title, extra in (
                    ('Parent', {'status': 'ready'}), ('First', {'status': 'done', 'result': 'Shipped'}),
                    ('Waiting', {'status': 'blocked', 'blocker': blocker}), ('Review', {'status': 'ready'}),
                )
            )
            child = {'project_id': 'app', 'title': 'Child', 'parent_id': parent, 'depends_on': [prerequisite]}
            store.create_task(child, 'human')
            store.update_task(waiting, {'version': 1, 'depends_on': [prerequisite]}, 'human', '')
            submission = {'version': 1, 'status': 'review', 'result': 'Ready', **test_http.DECIDE}
            store.update_task(review, submission, 'human', '')
            for task in ({'task_id': review}, {}):
                doc = store.save_document({**proposal, **task}, 'human')
                store.review_document(doc['id'], {'version': 1, 'revision': 1, 'action': 'submit'}, 'human')
            store.save_milestone({'project_id': 'app', 'title': 'Later'}, 'human')
            store.create_schedule({'project_id': 'app', 'title': 'Daily', 'interval_hours': 24}, 'human')
            store.save_artifact({'project_id': 'app', 'filename': 'a.txt', 'content_base64': 'YQ=='}, 'human')

    def test_bench_306_statement_count_does_not_grow_with_rows(self) -> None:
        routes = {'tasks': (list_tasks, {'limit': '500'}), 'list': (list_tasks, {'limit': '500', 'view': 'list'}),
                  'compact': (list_tasks, {'limit': '500', 'compact': 'true'}), 'reviews': (review_queue, {}),
                  'milestone': (milestone_detail, {}), 'export': (export, {}), 'ready': (ready_queue, {'limit': '1'})}
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / 'count.db')
            store.save_project({'id': 'app', 'name': 'App'}, 'human')
            milestone = store.save_milestone({'project_id': 'app', 'title': 'Now'}, 'human')['id']
            counts = []
            for copies in (1, 3):
                self.add_rows(store, milestone, copies)
                counts.append({name: len(test_http.traced(store, handler, RouteContext(
                    store=store, actor='agent', query=query, read_body=dict, has_body=lambda: False,
                    params={'id': milestone},
                ))) for name, (handler, query) in routes.items()})
        for name in routes:
            with self.subTest(route=name):
                self.assertEqual(counts[0][name], counts[1][name])
