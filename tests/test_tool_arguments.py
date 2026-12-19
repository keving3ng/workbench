import base64
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import NoReturn
from unittest.mock import patch

from workbench import mcp
from workbench.mcp_tools import ROUTES, TOOLS
from workbench.schema_version import MCP_SCHEMA_VERSION
from workbench.store import Store
from workbench.tool_arguments import ServerSchemaProbe, ToolCatalog


def probe_reporting(version: int) -> ServerSchemaProbe:
    return ServerSchemaProbe(lambda: {'mcp_schema_version': version})


def failing_probe() -> ServerSchemaProbe:
    def unreachable() -> NoReturn:
        raise OSError('server down')
    return ServerSchemaProbe(unreachable)


class ToolArgumentsBench73(unittest.TestCase):
    def setUp(self) -> None:
        self.calls = []
        self.original_call = mcp.call
        mcp.call = lambda name, args, spec=None: self.calls.append((name, args)) or {'ok': True}

    def tearDown(self) -> None:
        mcp.call = self.original_call

    def error_text(self, params: dict, probe: ServerSchemaProbe) -> str:
        with self.assertRaises(ValueError) as raised:
            mcp.call_tool(params, probe)
        return str(raised.exception)

    def test_unknown_argument_is_named_with_accepted_set(self) -> None:
        text = self.error_text(
            {'name': 'heartbeat', 'arguments': {'id': 'A-1', 'task_id': 'A-1'}}, probe_reporting(MCP_SCHEMA_VERSION)
        )
        self.assertIn('unknown argument(s) task_id (use id)', text)
        self.assertIn('Accepted arguments: claim_token, id, lease_seconds', text)
        self.assertNotIn('reload', text)
        for name, given, expected in (
            ('tasks', {'q': 'a', 'query': 'b'}, 'query (use q)'),
            ('project_context', {'id': 'app', 'project': 'app'}, 'project (use id)'),
        ):
            with self.subTest(bench_191=name):
                text = self.error_text({'name': name, 'arguments': given}, probe_reporting(MCP_SCHEMA_VERSION))
                self.assertIn('unknown argument(s) ' + expected, text)

    def test_bench_191_alias_reaches_tool_under_its_canonical_name(self) -> None:
        cases = (
            ('tasks', {'query': 'cache'}, {'q': 'cache'}),
            ('search_content', {'query': 'cache'}, {'q': 'cache'}),
            ('project_context', {'project': 'app'}, {'id': 'app'}),
            ('project_context', {'project_id': 'app'}, {'id': 'app'}),
            ('tasks', {'project': 'app'}, {'project_id': 'app'}),
            ('claim', {'task_id': 'A-1'}, {'id': 'A-1'}),
            ('comment', {'task_id': 'A-1', 'body': 'hi'}, {'id': 'A-1', 'body': 'hi'}),
            ('heartbeat', {'task_id': 'A-1'}, {'id': 'A-1'}),
        )
        for name, given, forwarded in cases:
            with self.subTest(tool=name, given=given):
                result = mcp.call_tool({'name': name, 'arguments': given}, probe_reporting(MCP_SCHEMA_VERSION))
                self.assertFalse(result['isError'], result['content'])
                self.assertEqual(self.calls[-1], (name, forwarded))

    def test_missing_argument_is_named(self) -> None:
        text = self.error_text({'name': 'task', 'arguments': {}}, probe_reporting(MCP_SCHEMA_VERSION))
        self.assertIn('missing required argument(s) id', text)

    def test_stale_adapter_forwards_unknown_optional_argument(self) -> None:
        result = mcp.call_tool(
            {'name': 'tasks', 'arguments': {'project_id': 'app', 'sort_by': 'priority'}},
            probe_reporting(MCP_SCHEMA_VERSION + 1),
        )
        self.assertFalse(result['isError'])
        self.assertEqual(self.calls[-1], ('tasks', {'project_id': 'app', 'sort_by': 'priority'}))
        self.assertIn('reload the Workbench MCP server', result['content'][-1]['text'])

    def test_stale_adapter_still_rejects_missing_required(self) -> None:
        text = self.error_text({'name': 'task', 'arguments': {'x': 1}}, probe_reporting(MCP_SCHEMA_VERSION + 1))
        self.assertIn('missing required argument(s) id', text)
        self.assertIn('newer than this MCP adapter', text)

    def test_bench_133_adapter_two_or_more_behind_gets_a_structured_warning_on_every_response(self) -> None:
        params = {'name': 'tasks', 'arguments': {'project_id': 'app'}}
        for gap, warned in ((2, True), (1, False), (0, False)):
            with self.subTest(gap=gap):
                probe = probe_reporting(MCP_SCHEMA_VERSION + gap)
                texts = [item['text'] for item in mcp.call_tool(params, probe)['content']]
                self.assertEqual(any('adapter_outdated' in text for text in texts), warned)
        unreachable = mcp.call_tool(params, failing_probe())['content']
        self.assertFalse(any('adapter_outdated' in item['text'] for item in unreachable))

    def test_unknown_tool_on_stale_adapter_says_reload(self) -> None:
        text = self.error_text({'name': 'future_tool', 'arguments': {}}, probe_reporting(MCP_SCHEMA_VERSION + 1))
        self.assertIn('Unknown tool future_tool', text)
        self.assertIn('reload the Workbench MCP server', text)

    def test_unknown_tool_on_current_adapter_points_to_tools_list(self) -> None:
        text = self.error_text({'name': 'nope', 'arguments': {}}, probe_reporting(MCP_SCHEMA_VERSION))
        self.assertIn('tools/list', text)

    def test_unreachable_or_older_server_never_claims_staleness(self) -> None:
        for probe in (failing_probe(), probe_reporting(None), probe_reporting(MCP_SCHEMA_VERSION - 1)):
            text = self.error_text({'name': 'heartbeat', 'arguments': {'id': 'A-1', 'bogus': 1}}, probe)
            self.assertIn('unknown argument(s) bogus', text)
            self.assertNotIn('reload', text)

    def test_probe_caches_server_version(self) -> None:
        fetches = []
        probe = ServerSchemaProbe(lambda: fetches.append(1) or {'mcp_schema_version': 9}, clock=lambda: 100.0)
        probe.server_version()
        probe.server_version()
        self.assertEqual(len(fetches), 1)


class AdapterKeepsPaceBench73(unittest.TestCase):
    NEWER_TOOLS = ('save_artifact', 'validate_proof', 'record_delivery')

    def test_bench_138_adapter_five_versions_behind_adopts_server_tools_and_keeps_claim_cache(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        database = Path(directory.name) / 'workbench.db'
        store = Store(database)
        store.save_project({'id': 'app', 'name': 'App'}, 'human')
        ticket = store.create_task({'project_id': 'app', 'title': 'Ship', 'status': 'ready'}, 'human')
        old = ToolCatalog([t for t in TOOLS if t['name'] not in self.NEWER_TOOLS],
                          {k: v for k, v in ROUTES.items() if k not in self.NEWER_TOOLS}, mcp.fetch_tool_catalog)
        old.version = MCP_SCHEMA_VERSION - 5
        probe = ServerSchemaProbe(mcp.fetch_server_meta)
        probe.adapter_version = old.version
        content = base64.b64encode(b'log').decode()
        calls = [
            ('claim', {'task_id': ticket['id']}),
            ('save_artifact', {'project_id': 'app', 'task_id': ticket['id'], 'filename': 'a.txt',
                               'content_base64': content}),
            ('validate_proof', {'id': ticket['id'], 'result': 'no proof'}),
        ]
        requests = [{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {}},
                    {'jsonrpc': '2.0', 'method': 'notifications/initialized'}]
        requests += [{'jsonrpc': '2.0', 'id': n, 'method': 'tools/call', 'params': {'name': name, 'arguments': args}}
                     for n, (name, args) in enumerate(calls, 2)]
        requests.append({'jsonrpc': '2.0', 'id': 9, 'method': 'tools/list'})
        environment = {'WORKBENCH_DB': str(database), 'WORKBENCH_AGENT': 'agent-a',
                       'WORKBENCH_CLAIM_CACHE': str(Path(directory.name) / 'claims.json')}
        output = io.StringIO()
        stdin = io.StringIO('\n'.join(map(json.dumps, requests)))
        with (patch.dict(os.environ, environment), patch('sys.stdin', stdin),
              patch.object(mcp, 'CATALOG', old), patch.object(mcp, 'SCHEMA_PROBE', probe), redirect_stdout(output)):
            mcp.main()
        replies = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertIn('notifications/tools/list_changed', [r.get('method') for r in replies])
        results = {r['id']: r['result'] for r in replies if 'id' in r}
        for number, (name, _) in enumerate(calls, 2):
            with self.subTest(tool=name):
                self.assertFalse(results[number]['isError'], results[number]['content'])
                self.assertFalse(any('adapter_outdated' in c['text'] for c in results[number]['content']))
        self.assertIn('would_auto_done', json.loads(results[4]['content'][0]['text']))
        self.assertTrue(set(self.NEWER_TOOLS) <= {t['name'] for t in results[9]['tools']})
        self.assertEqual(len(store.list_artifacts({'task_id': ticket['id']})), 1)


class MetaReportsSchemaVersionBench73(unittest.TestCase):
    def test_meta_includes_mcp_schema_version(self) -> None:
        import test_http
        harness = test_http.HTTP('setUp')
        harness.setUp()
        try:
            status, _, meta = harness.call('GET', '/api/meta')
            self.assertEqual(status, 200)
            self.assertEqual(meta['mcp_schema_version'], MCP_SCHEMA_VERSION)
        finally:
            harness.tearDown()


if __name__ == '__main__':
    unittest.main()
