"""BENCH-104: the HTTP server and local WORKBENCH_DB mode serve the same route table."""
import unittest
from unittest.mock import patch
from urllib.parse import unquote, urlsplit

from workbench import mcp, routes

NOT_ROUTED_TOOLS = {
    'agent_loop',
    'process_intake',
}  # agent_loop reads a file; process_intake calls GitHub and reuses tool routes
SAMPLE_VALUES = {'string': 'X-1', 'integer': 1, 'number': 1, 'boolean': True, 'array': ['X-1'], 'object': {}}


def sample(schema: dict) -> object:
    kind = schema.get('type', 'string')
    if isinstance(kind, list):
        kind = next(k for k in kind if k != 'null')
    return SAMPLE_VALUES[kind]


def argument_sets(tool: dict) -> list[dict]:
    schema = tool['inputSchema']
    required = {name: sample(schema['properties'][name]) for name in schema['required']}
    every = {name: sample(prop) for name, prop in schema['properties'].items()}
    return [required, every]


def requested_routes() -> list[tuple[str, str]]:
    calls = []
    def capture(method: str, path: str, *args, **kwargs) -> dict:
        calls.append((method, path))
        return {'items': []}
    with patch('workbench.mcp.request', side_effect=capture):
        for tool in mcp.TOOLS:
            if tool['name'] in NOT_ROUTED_TOOLS:
                continue
            for arguments in argument_sets(tool):
                mcp.dispatch_tool(tool['name'], arguments)
        mcp.fetch_server_meta()
        mcp.fetch_tool_catalog()
    return sorted(set(calls))


class RouteParity(unittest.TestCase):
    def test_every_mcp_request_resolves_in_server_and_local_mode(self) -> None:
        calls = requested_routes()
        self.assertIn(('GET', '/api/schedules'), calls)
        self.assertIn(('GET', '/api/meta'), calls)
        self.assertIn(('GET', '/api/mcp/tools'), calls)
        for method, path in calls:
            parts = [unquote(part) for part in urlsplit(path).path.strip('/').split('/')]
            for local in (False, True):
                with self.subTest(method=method, path=path, local=local):
                    self.assertIsNotNone(
                        routes.resolve(method, parts, local), f'{method} {path} has no route (local={local})'
                    )


if __name__ == '__main__':
    unittest.main()
