"""BENCH-71: agents cannot be attributed to the human web UI actor."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from workbench.local import dispatch
from workbench.store import Problem, Store
import test_http

BROWSER = test_http.BROWSER

CROSS_SITE = {'X-Workbench-Request': '1', 'Sec-Fetch-Site': 'cross-site'}
CURL_ANONYMOUS = {'X-Workbench-Request': '1'}


class ActorAttribution(unittest.TestCase):
    setUp = test_http.HTTP.setUp
    tearDown = test_http.HTTP.tearDown
    call = test_http.HTTP.call

    def create_project(self):
        status, _, _ = self.call('POST', '/api/projects', {'id': 'tst', 'name': 'Test'})
        self.assertEqual(status, 201)

    def test_reserved_human_agent_name_is_rejected(self):
        self.create_project()
        for name in ('human', 'Human', ' HUMAN '):
            status, _, body = self.call('POST', '/api/tasks', {'project_id': 'tst', 'title': 'spoof'}, auth=False, extra={'X-Agent': name})
            self.assertEqual(status, 400, name)
            self.assertIn('reserved', body['error'])

    def test_anonymous_write_without_browser_fetch_metadata_is_rejected(self):
        self.create_project()
        for headers in (CURL_ANONYMOUS, CROSS_SITE):
            status, _, body = self.call('POST', '/api/tasks', {'project_id': 'tst', 'title': 'anon'}, auth=False, extra=headers)
            self.assertEqual(status, 403)
            self.assertIn('X-Agent', body['error'])

    def test_same_origin_browser_write_is_attributed_to_human(self):
        self.create_project()
        status, _, task = self.call('POST', '/api/tasks', {'project_id': 'tst', 'title': 'from ui'}, auth=False, extra=BROWSER)
        self.assertEqual(status, 201)
        self.assertEqual(task['created_by'], 'human')

    def test_agent_write_is_attributed_to_agent(self):
        self.create_project()
        status, _, task = self.call('POST', '/api/tasks', {'project_id': 'tst', 'title': 'from agent'})
        self.assertEqual(status, 201)
        self.assertEqual(task['created_by'], 'agent-one')

    def test_review_decision_requires_same_origin_browser(self):
        self.create_project()
        _, _, task = self.call('POST', '/api/tasks', {'project_id': 'tst', 'title': 'needs review', 'status': 'ready'})
        _, _, task = self.call('PATCH', '/api/tasks/' + task['id'], {'version': task['version'], 'status': 'review'})
        decision = {'action': 'approve', 'version': task['version']}
        self.assertEqual(self.call('POST', '/api/tasks/' + task['id'] + '/review', decision, auth=False, extra=CURL_ANONYMOUS)[0], 403)
        self.assertEqual(self.call('POST', '/api/tasks/' + task['id'] + '/review', decision, auth=False, extra={'X-Agent': 'human'})[0], 400)
        status, _, approved = self.call('POST', '/api/tasks/' + task['id'] + '/review', decision, auth=False, extra=BROWSER)
        self.assertEqual(status, 200)
        self.assertEqual(approved['status'], 'done')


class LocalDispatchAttribution(unittest.TestCase):
    def test_local_cli_refuses_human_agent_name(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / 'db.sqlite'
            Store(database)
            with self.assertRaises(Problem):
                dispatch(database, 'GET', '/api/projects', None, 'human')


if __name__ == '__main__':
    unittest.main()
