import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workbench import mcp
from workbench.store import Store
from workbench.tool_arguments import ServerSchemaProbe


class SaveProjectBench296(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        database = Path(directory.name) / 'workbench.db'
        environment = patch.dict(os.environ, {'WORKBENCH_DB': str(database), 'WORKBENCH_AGENT': 'agent-a'})
        environment.start()
        self.addCleanup(environment.stop)
        self.store = Store(database)
        self.store.save_project({'id': 'app', 'name': 'App', 'description': 'Original'}, 'human')

    def test_bench_296_save_project_refuses_create_over_existing_and_update_of_unknown(self) -> None:
        for arguments, status in (
            ({'id': 'app', 'name': 'Renamed'}, 'HTTP 409'),
            ({'id': 'ghost', 'name': 'Ghost', 'update': True}, 'HTTP 404'),
        ):
            with self.subTest(arguments=arguments):
                result = mcp.call_tool({'name': 'save_project', 'arguments': arguments}, ServerSchemaProbe(dict))
                self.assertTrue(result['isError'])
                self.assertIn(status, result['content'][0]['text'])
        self.assertEqual([(p['id'], p['name']) for p in self.store.projects()], [('app', 'App')])


if __name__ == '__main__':
    unittest.main()
