import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workbench import mcp
from workbench.local import dispatch
from workbench.store import Problem, Store
from workbench.tool_arguments import ServerSchemaProbe

CURRENT = ServerSchemaProbe(lambda: {})


class ArgumentAliasesBench77(unittest.TestCase):
    def run_tool(self, name: str, arguments: dict) -> object:
        with patch('workbench.mcp.request', return_value={'id': 'APP-1', 'status': 'in_progress'}) as request:
            result = mcp.call_tool({'name': name, 'arguments': arguments}, CURRENT)
        self.assertFalse(result['isError'])
        return request.call_args

    def test_task_id_is_accepted_for_id(self) -> None:
        call = self.run_tool('heartbeat', {'task_id': 'APP-1', 'claim_token': 't'})
        self.assertEqual(call.args[1], '/api/tasks/APP-1/heartbeat')

    def test_expected_version_maps_to_version(self) -> None:
        call = self.run_tool('update_task', {'id': 'APP-1', 'expected_version': 3, 'title': 'x', 'claim_token': 't'})
        self.assertEqual(call.args[2]['version'], 3)

    def test_project_id_maps_to_id_only_for_project_context(self) -> None:
        call = self.run_tool('project_context', {'project_id': 'app'})
        self.assertEqual(call.args[1], '/api/projects/app/context')
        with self.assertRaises(ValueError):
            mcp.call_tool({'name': 'heartbeat', 'arguments': {'project_id': 'app'}}, CURRENT)


class ErrorTextsBench77(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'names.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.ticket = self.store.create_task({'project_id': 'app', 'title': 'Ship', 'status': 'ready'}, 'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_stale_version_names_both_versions(self) -> None:
        with self.assertRaises(Problem) as raised:
            self.store.update_task(self.ticket['id'], {'version': 99, 'title': 'x'}, 'human', '')
        self.assertEqual(raised.exception.code, 'stale_version')
        self.assertIn('version 99 is stale; the current version is 1', raised.exception.message)

    def test_bench_189_bench_297_tool_errors_name_the_fix(self) -> None:
        scope = {'project_id': 'app', 'title': 'x'}
        task = {'id': self.ticket['id'], 'title': 'x'}
        document = {'id': self.store.save_document({**scope, 'content': 'c'}, 'agent')['id']}
        milestone = {'id': self.store.save_milestone(scope, 'human')['id'], 'title': 'x'}
        schedule = {'id': self.store.create_schedule({**scope, 'interval_hours': 24}, 'human')['id'], 'title': 'x'}
        version_required = '"code": "version_required", "field": "version", "current_version": 1'
        revision_required = '"code": "revision_required", "field": "revision", "current_revision": 1'
        stale = '"code": "stale_version", "field": "version", "sent_version": 9, "current_version": 1'
        cases = (
            ('update_task', task, version_required),
            ('update_task', {**task, 'version': 9}, stale),
            ('update_task', {**task, 'version': 1, 'status': 'blocked', 'blocker': 'waiting'},
             '"resolution": {"owner"'),
            ('save_document', {**document, 'title': 'x', 'content': 'c'}, version_required),
            ('save_document', {**document, 'title': 'x', 'content': 'c', 'version': 9}, stale),
            ('save_milestone', milestone, version_required),
            ('save_milestone', {**milestone, 'version': 9}, stale),
            ('publish_document', {**document, 'version': '1', 'revision': 1}, version_required),
            ('submit_document', {**document, 'version': 1, 'revision': '1'}, revision_required),
            ('update_schedule', {**schedule, 'version': '1'}, version_required),
        )
        database = Path(self.directory.name) / 'names.db'

        def relay(method: str, path: str, data: dict | None = None, *rest: object, **options: object) -> object:
            return dispatch(database, method, path, data or {}, 'agent')

        for tool, arguments, expected in cases:
            with (
                self.subTest(tool=tool, arguments=arguments),
                patch('workbench.mcp.request', side_effect=relay),
            ):
                result = mcp.call_tool({'name': tool, 'arguments': arguments}, CURRENT)
                self.assertTrue(result['isError'])
                self.assertIn(expected, result['content'][0]['text'])

    def test_idless_claim_explains_choices(self) -> None:
        with self.assertRaises(Problem) as raised:
            self.store.claim({}, 'agent')
        self.assertIn('task id', raised.exception.message)
        self.assertIn('project_id', raised.exception.message)

    def test_invalid_milestone_status_lists_allowed(self) -> None:
        milestone = self.store.save_milestone({'project_id': 'app', 'title': 'M1'}, 'human')
        with self.assertRaises(Problem) as raised:
            self.store.save_milestone(
                {'version': milestone['version'], 'status': 'completed'}, 'human', milestone['id']
            )
        self.assertIn('use one of', raised.exception.message)
        self.assertIn('done', raised.exception.message)


if __name__ == '__main__':
    unittest.main()
