import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workbench import mcp, routes
from workbench.errors import Problem
from workbench.store import Store
from workbench.tool_arguments import ServerSchemaProbe

CURRENT = ServerSchemaProbe(lambda: {})
HUGE = 10 ** 30
DOCUMENT = {'project_id': 'app', 'title': 'T', 'content': 'c'}


class SchemaInvalidArgumentsBench299(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        database = Path(directory.name) / 'workbench.db'
        environment = patch.dict(os.environ, {'WORKBENCH_DB': str(database), 'WORKBENCH_AGENT': 'agent-a'})
        environment.start()
        self.addCleanup(environment.stop)
        self.store = Store(database)
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.schedule = self.store.create_schedule({**DOCUMENT, 'interval_hours': 24}, 'human')['id']

    def answer(self, name: str, arguments: dict) -> tuple[bool, str]:
        try:
            result = mcp.call_tool({'name': name, 'arguments': arguments}, CURRENT)
        except ValueError as refusal:
            return True, str(refusal)
        return result['isError'], result['content'][0]['text']

    def test_bench_299_schema_invalid_arguments_are_refused_by_name(self) -> None:
        current = {'id': 'APP-1', 'version': 1, 'result': 'r'}
        for name, arguments, named in (
            ('save_document', {**DOCUMENT, 'id': None}, 'id must not be null'),
            ('claim', {'id': None, 'project_id': 'app'}, 'id must not be null'),
            ('schedules', {'id': None}, 'id must not be null'),
            ('save_project', {'id': None, 'name': 'N'}, 'id must not be null'),
            ('tasks', {'q': None}, 'q must not be null'),
            ('documents', {'kind': None}, 'kind must not be null'),
            ('wait_for_work', {'timeout_s': None}, 'timeout_s must not be null'),
            ('wait_for_work', {'timeout_s': 'abc'}, 'timeout_s must be a whole number'),
            ('update_schedule', {'id': self.schedule, 'trigger': 'true'}, 'trigger must be true or false'),
            ('tasks', {'compact': 'false'}, 'compact must be true or false'),
            ('projects', {'detail': 'false'}, 'detail must be true or false'),
            ('project_context', {'id': 'app', 'sections': 'tasks'}, 'sections must be a list'),
            ('project_context', {'id': 'app', 'sections': [None]}, 'sections[0] must be text'),
            ('batch_create_tasks', {'project_id': 'app', 'tasks': [{'title': 'a', 'blocked_by': []}]},
             'tasks[0] has unknown field(s) blocked_by'),
            ('task', {'id': ''}, 'id must not be empty'),
            ('document', {'id': ' '}, 'id must not be empty'),
            ('milestone', {'id': ''}, 'id must not be empty'),
            ('next_task', {'complete_current': current}, 'complete_current.claim_token is required'),
            ('update_schedule', {'id': self.schedule, 'cron': 5}, 'HTTP 400: cron must be text'),
            ('tasks', {'offset': HUGE}, 'HTTP 400: offset is too large'),
        ):
            with self.subTest(tool=name, arguments=arguments):
                refused, text = self.answer(name, arguments)
                self.assertTrue(refused, text)
                self.assertIn(named, text)
        self.assertEqual([project['id'] for project in self.store.projects()], ['app'])
        for path, field in (('tasks', 'offset'), ('audit', 'before'), ('events', 'after')):
            with self.subTest(path=path), self.assertRaises(Problem) as refusal:
                routes.handle('GET', ['api', path], routes.RouteContext(
                    self.store, 'agent-a', {field: str(HUGE)}, dict, bool))
            self.assertEqual(refusal.exception.status, 400)
        for name, arguments in (('tasks', {'limit': '5', 'compact': False}), ('save_document', {**DOCUMENT, 'id': ''}),
                                ('update_schedule', {'id': self.schedule, 'status': None, 'trigger': False})):
            with self.subTest(accepted=name):
                refused, text = self.answer(name, arguments)
                self.assertFalse(refused, text)


if __name__ == '__main__':
    unittest.main()
