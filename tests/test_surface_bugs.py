import http.client
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from workbench import client, mcp
from workbench.claim_cache import ClaimCache, cache_path_for
from workbench.server import Handler
from workbench.store import Store

HTTP_ERROR_FLOOR = 400


class Socket:
    def __init__(self, request: bytes) -> None:
        self.input = io.BytesIO(request)
        self.output = bytearray()

    def makefile(self, *args: object) -> io.BytesIO:
        return self.input

    def sendall(self, payload: bytes) -> None:
        self.output.extend(payload)


class QuietHandler(Handler):
    def log_message(self, *args: object) -> None:
        pass


class SurfaceBugs(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.database = Path(self.directory.name) / 'workbench.db'
        self.store = Store(self.database)
        self.store.save_project({'id': 'app', 'name': 'Web App'}, 'human')
        self.ticket = self.store.create_task({'project_id': 'app', 'title': 'Ship', 'status': 'ready'}, 'human')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def over_http(
            self, method: str, path: str, body: dict | None = None, claim_token: str | None = None,
            extra_headers: dict | None = None,
    ) -> object:
        headers = {'Host': 'localhost', 'Connection': 'close', 'X-Agent': 'agent-a', **(extra_headers or {})}
        raw = json.dumps(body).encode() if body is not None else b''
        if raw:
            headers['Content-Length'] = str(len(raw))
        head_lines = ''.join(k + ': ' + v + '\r\n' for k, v in headers.items())
        request = (method + ' ' + path + ' HTTP/1.0\r\n' + head_lines + '\r\n').encode() + raw
        socket = Socket(request)
        QuietHandler(socket, ('127.0.0.1', 1234), SimpleNamespace(store=self.store))
        head, content = bytes(socket.output).split(b'\r\n\r\n', 1)
        status = int(head.split()[1])
        if status >= HTTP_ERROR_FLOOR:
            raise RuntimeError(f'HTTP {status}: {content.decode()}')
        return json.loads(content)

    def test_project_context_name_with_space_over_http(self) -> None:
        with mock.patch.object(mcp, 'request', self.over_http):
            context = mcp.dispatch_tool('project_context', {'id': 'Web App', 'sections': ['project']})
        self.assertEqual(context['project']['id'], 'app')

    def test_local_mode_stale_cached_token_not_retried(self) -> None:
        environment = {
            'WORKBENCH_DB': str(self.database),
            'WORKBENCH_AGENT': 'agent-a',
            'WORKBENCH_CLAIM_CACHE': str(Path(self.directory.name) / 'claims.json'),
        }
        with mock.patch.dict(os.environ, environment):
            os.environ.pop('WORKBENCH_CLAIM_TOKEN', None)
            cache = ClaimCache(cache_path_for('agent-a'))
            cache.remember(self.ticket['id'], 'lapsed')
            result = client.cached_request(
                'PATCH', '/api/tasks/' + self.ticket['id'], {'version': self.ticket['version'], 'title': 'Renamed'}
            )
            self.assertEqual(result['title'], 'Renamed')
            self.assertIsNone(ClaimCache(cache_path_for('agent-a')).get(self.ticket['id']))

    def test_bughunt_cli_sends_cached_claim_token_for_task_documents(self) -> None:
        environment = {
            'WORKBENCH_DB': str(self.database),
            'WORKBENCH_AGENT': 'agent-a',
            'WORKBENCH_CLAIM_CACHE': str(Path(self.directory.name) / 'claims.json'),
        }
        with mock.patch.dict(os.environ, environment):
            os.environ.pop('WORKBENCH_CLAIM_TOKEN', None)
            client.cached_request('POST', '/api/tasks/' + self.ticket['id'] + '/claim', {})
            created = client.cached_request('POST', '/api/documents', {
                'project_id': 'app', 'task_id': self.ticket['id'], 'title': 'Plan', 'content': 'First',
                'kind': 'proposal',
            })
            revised = client.cached_request(
                'PATCH', '/api/documents/' + created['id'], {'version': created['version'], 'content': 'Second'}
            )
            submitted = client.cached_request('POST', '/api/documents/' + created['id'] + '/reviews', {
                'action': 'submit', 'version': revised['version'], 'revision': revised['revision'],
            })
        self.assertEqual(submitted['status'], 'in_review')

    def test_bench_suspect_mcp_sends_cached_claim_token_for_task_documents(self) -> None:
        environment = {'WORKBENCH_DB': str(self.database), 'WORKBENCH_AGENT': 'agent-a'}
        cache = ClaimCache(Path(self.directory.name) / 'mcp-claims.json')
        with mock.patch.dict(os.environ, environment), mock.patch.object(mcp, 'CLAIM_CACHE', cache):
            os.environ.pop('WORKBENCH_CLAIM_TOKEN', None)
            mcp.call('claim', {'id': self.ticket['id']})
            created = mcp.call('save_document', {
                'project_id': 'app', 'task_id': self.ticket['id'], 'title': 'Plan', 'content': 'First',
                'kind': 'proposal',
            })
            revised = mcp.call('save_document', {'id': created['id'], 'version': created['version'],
                                                  'title': 'Plan', 'content': 'Second'})
            submitted = mcp.call('submit_document', {
                'id': created['id'], 'version': revised['version'], 'revision': revised['revision'],
            })
        self.assertEqual(submitted['status'], 'in_review')

    def test_truncated_response_kills_mcp_session(self) -> None:
        session = mcp.Session()
        session.initialized = True
        session.ready = True

        def truncated(*args: object, **kwargs: object) -> object:
            raise http.client.IncompleteRead(b'{"id"', 40)

        line = json.dumps({'jsonrpc': '2.0', 'id': 7, 'method': 'tools/call',
                           'params': {'name': 'task', 'arguments': {'id': 'APP-1'}}})
        output = io.StringIO()
        with mock.patch.object(mcp, 'request', truncated), mock.patch.object(
                mcp.SCHEMA_PROBE, 'server_version', return_value=None), redirect_stdout(output):
            session.handle_line(line)
        reply = json.loads(output.getvalue().splitlines()[0])
        self.assertEqual(reply['id'], 7)
        self.assertIn('may already have been saved', reply['result']['content'][0]['text'])

    def test_remote_disconnect_gets_the_cut_off_note(self) -> None:
        session = mcp.Session()
        session.initialized = True
        session.ready = True

        def disconnected(*args: object, **kwargs: object) -> object:
            raise http.client.RemoteDisconnected('Remote end closed connection without response')

        line = json.dumps({'jsonrpc': '2.0', 'id': 8, 'method': 'tools/call',
                           'params': {'name': 'task', 'arguments': {'id': 'APP-1'}}})
        output = io.StringIO()
        with mock.patch.object(mcp, 'request', disconnected), mock.patch.object(
                mcp.SCHEMA_PROBE, 'server_version', return_value=None), redirect_stdout(output):
            session.handle_line(line)
        reply = json.loads(output.getvalue().splitlines()[0])
        self.assertIn('may already have been saved', reply['result']['content'][0]['text'])

    def test_encoded_traversal_segment_is_refused(self) -> None:
        with self.assertRaises(RuntimeError) as refused:
            self.over_http('GET', '/api/%2e%2e/projects')
        self.assertIn('400', str(refused.exception))

    def test_bughunt_non_numeric_content_length_is_a_client_error(self) -> None:
        schedule = self.store.create_schedule({'project_id': 'app', 'title': 'Nightly', 'interval_hours': 24})
        with self.assertRaises(RuntimeError) as refused:
            self.over_http('POST', f"/api/schedules/{schedule['id']}/trigger", extra_headers={'Content-Length': 'abc'})
        self.assertIn('HTTP 400', str(refused.exception))

    def test_encoded_api_prefix_is_not_routed_as_an_api_call(self) -> None:
        with self.assertRaises(RuntimeError) as refused:
            self.over_http('GET', '/%61pi/projects')
        self.assertIn('404', str(refused.exception))


if __name__ == '__main__':
    unittest.main()
