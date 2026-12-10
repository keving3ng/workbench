"""BENCH-73: field-named argument errors, stale-adapter detection and pass-through."""
import unittest
from typing import NoReturn

from workbench import mcp
from workbench.schema_version import MCP_SCHEMA_VERSION
from workbench.tool_arguments import ServerSchemaProbe


def probe_reporting(version: int) -> ServerSchemaProbe:
    return ServerSchemaProbe(lambda: {'mcp_schema_version': version})


def failing_probe() -> ServerSchemaProbe:
    def unreachable() -> NoReturn:
        raise OSError('server down')
    return ServerSchemaProbe(unreachable)


class ToolArguments(unittest.TestCase):
    def setUp(self) -> None:
        self.calls = []
        self.original_call = mcp.call
        mcp.call = lambda name, args: self.calls.append((name, args)) or {'ok': True}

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
        self.assertIn('unknown argument(s) task_id', text)
        self.assertIn('Accepted arguments: claim_token, id, lease_seconds', text)
        self.assertNotIn('reload', text)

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


class MetaReportsSchemaVersion(unittest.TestCase):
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
