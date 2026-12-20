import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

from workbench import mcp
from workbench.local import dispatch
from workbench.store import Problem, Store
from workbench.waiting import wait_for_work


class UnknownProjectBench92(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'unknown.db'
        self.store = Store(self.path)
        self.store.save_project(
            {'id': 'bench', 'name': 'Workbench', 'description': 'd' * 2000, 'instructions': 'i' * 2000}, 'human'
        )
        self.store.save_project({'id': 'map', 'name': 'Mapper'}, 'human')
        self.store.create_task({'project_id': 'bench', 'title': 'Replace backlog'}, 'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def assert_unknown(
            self, call: Callable[[], object], suggestion: str | None = 'bench', name: str = 'Workbench',
            key: str = 'workbench'
    ) -> Problem:
        with self.assertRaises(Problem) as caught:
            call()
        error = caught.exception
        self.assertEqual(error.status, 404)
        self.assertEqual(error.code, 'project_not_found')
        self.assertEqual(error.details['project_id'], key)
        self.assertEqual(error.details['suggestion'], suggestion)
        if suggestion:
            self.assertEqual(error.message, f'Project "{key}" not found; did you mean "{suggestion}" ({name})?')
        return error

    def test_every_project_filtered_read_rejects_unknown_id(self) -> None:
        bad = {'project_id': 'workbench', 'q': 'backlog'}
        calls = {
            'tasks': lambda: self.store.listing(bad),
            'task_counts': lambda: self.store.status_counts(bad),
            'documents': lambda: self.store.list_documents(bad),
            'reviews': lambda: self.store.review_queue(bad),
            'milestones': lambda: self.store.milestones(bad),
            'artifacts': lambda: self.store.list_artifacts(bad),
            'search_content': lambda: self.store.search_content(bad),
            'ready_queue': lambda: self.store.ready_queue(bad),
            'interrupted_tasks': lambda: self.store.interrupted_tasks(bad),
            'stats': lambda: self.store.stats(bad),
            'schedules': lambda: self.store.list_schedules(bad),
            'audit': lambda: self.store.audit(bad),
            'events': lambda: self.store.events(0, 'workbench'),
            'project_context': lambda: self.store.project_context('workbnch'),
            'wait_for_work': lambda: wait_for_work(self.store, {'project_id': 'workbench', 'timeout_s': 0}),
            'claim_next': lambda: self.store.next_task({'project_id': 'workbench'}, 'agent'),
        }
        for name, call in calls.items():
            with self.subTest(name):
                self.assert_unknown(call, key='workbnch' if name == 'project_context' else 'workbench')

    def test_known_project_still_filters(self) -> None:
        self.assertEqual(len(self.store.listing({'project_id': 'bench', 'q': 'backlog'})), 1)
        self.assertEqual(self.store.listing({'project_id': 'map'}), [])
        self.assertEqual(self.store.list_documents({'project_id': 'map'}), [])

    def test_create_task_404_names_closest_match(self) -> None:
        self.assert_unknown(
            lambda: self.store.create_task({'project_id': 'workbnch', 'title': 'Dup'}, 'agent'), key='workbnch'
        )

    def test_bench_194_context_and_create_task_resolve_name_or_repository(self) -> None:
        kit = {'id': 'kit', 'name': 'Toolkit', 'repo_url': 'git@github.com:acme/slop-kit.git'}
        self.store.save_project(kit, 'human')
        for key, project in (('workbench', 'bench'), (' Workbench ', 'bench'), ('slop-kit', 'kit'), ('map', 'map')):
            with self.subTest(key):
                self.assertEqual(self.store.project_context(key, ['project'])['project']['id'], project)
                task = self.store.create_task({'project_id': key, 'title': 'Resolved', 'idempotency_key': key}, 'a')
                self.assertEqual((task['project_id'], task['id'].split('-')[0]), (project, project.upper()))
        context = dispatch(self.path, 'GET', '/api/projects/workbench/context?sections=project', None, 'agent')
        self.assertEqual(context['project']['id'], 'bench')
        self.store.save_project({'id': 'atlas', 'name': 'Mapper'}, 'human')
        with self.assertRaises(Problem) as caught:
            self.store.create_task({'project_id': 'mapper', 'title': 'Ambiguous'}, 'agent')
        self.assertEqual((caught.exception.status, caught.exception.details['candidates']), (404, ['atlas', 'map']))

    def test_suggestion_by_id_typo_and_no_match(self) -> None:
        self.assert_unknown(lambda: self.store.listing({'project_id': 'benhc'}), key='benhc')
        self.assert_unknown(
            lambda: self.store.listing({'project_id': 'mappr'}), suggestion='map', name='Mapper', key='mappr'
        )
        error = self.assert_unknown(lambda: self.store.listing({'project_id': 'zzzzqq'}), suggestion=None, key='zzzzqq')
        self.assertEqual(error.message, 'Project "zzzzqq" not found; call projects to list valid IDs')

    def test_http_error_body_carries_hint(self) -> None:
        with self.assertRaisesRegex(RuntimeError, 'HTTP 404: Project "workbench" not found; did you mean "bench"'):
            dispatch(self.path, 'GET', '/api/tasks?project_id=workbench&q=backlog', None, 'agent')

    def test_compact_projects_listing(self) -> None:
        full = self.store.projects()
        self.assertIn('instructions', full[0])
        compact = self.store.projects(compact=True)
        self.assertEqual(
            compact,
            [
                {'id': 'map', 'name': 'Mapper', 'active_tasks': 0, 'status': 'active'},
                {'id': 'bench', 'name': 'Workbench', 'active_tasks': 1, 'status': 'active'},
            ],
        )
        self.assertIn('instructions', dispatch(self.path, 'GET', '/api/projects', None, 'agent')['items'][0])
        self.assertEqual(dispatch(self.path, 'GET', '/api/projects?compact=true', None, 'agent')['items'], compact)

    def test_mcp_projects_defaults_to_compact(self) -> None:
        with patch.object(mcp, 'request', return_value={'items': []}) as request:
            mcp.call('projects', {})
            request.assert_called_with('GET', '/api/projects?compact=true')
            mcp.call('projects', {'detail': True})
            request.assert_called_with('GET', '/api/projects')


if __name__ == '__main__':
    unittest.main()
