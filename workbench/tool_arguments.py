import http.client
import sqlite3
import time
from collections.abc import Callable

from workbench.schema_version import MCP_SCHEMA_VERSION

SERVER_VERSION_TTL_SECONDS = 60
OUTDATED_GAP = 1
META_FETCH_ERRORS = (OSError, RuntimeError, ValueError, http.client.HTTPException, sqlite3.Error)
RELOAD_HINT = ('Ask the user to reload the Workbench MCP server (restart the client or reconnect the MCP); '
               'do not route around it with curl, wb.py or the web UI.')


class ServerSchemaProbe:
    def __init__(self, fetch_meta: Callable[[], object], clock: Callable[[], float] = time.monotonic) -> None:
        self.fetch_meta = fetch_meta
        self.clock = clock
        self.cached_version = None
        self.fetched_at = None
        self.adapter_version = MCP_SCHEMA_VERSION

    def server_version(self) -> int | None:
        now = self.clock()
        if self.fetched_at is not None and now - self.fetched_at < SERVER_VERSION_TTL_SECONDS:
            return self.cached_version
        try:
            meta = self.fetch_meta()
            reported = meta.get('mcp_schema_version') if isinstance(meta, dict) else None
            self.cached_version = reported if isinstance(reported, int) else None
        except META_FETCH_ERRORS:
            self.cached_version = None
        self.fetched_at = now
        return self.cached_version

    def adapter_is_stale(self) -> bool:
        reported = self.server_version()
        return reported is not None and reported > self.adapter_version

    def outdated_warning(self) -> dict[str, object] | None:
        reported = self.server_version()
        if reported is None or reported - self.adapter_version <= OUTDATED_GAP:
            return None
        return {
            'warning': 'adapter_outdated',
            'adapter_schema_version': self.adapter_version,
            'server_schema_version': reported,
            'action': RELOAD_HINT,
        }

    def stale_message(self) -> str:
        return (
            f'Workbench schema v{self.cached_version} is newer than this MCP adapter (v{self.adapter_version}). '
            + RELOAD_HINT
        )


ROUTE_METHODS = frozenset({'GET', 'POST', 'PATCH'})


def valid_route(spec: object) -> bool:
    return (
        isinstance(spec, dict)
        and spec.get('method') in ROUTE_METHODS
        and isinstance(spec.get('path'), str)
        and spec['path'].startswith('/api/')
        and isinstance(spec.get('claim_token', ''), str)
    )


class ToolCatalog:
    def __init__(self, tools: list[dict], routes: dict[str, dict], fetch: Callable[[], object] | None = None) -> None:
        self.tools = tools
        self.routes = routes
        self.version = MCP_SCHEMA_VERSION
        self.fetch = fetch

    def definition(self, name: object) -> dict | None:
        return next((t for t in self.tools if t['name'] == name), None)

    def sync(self, probe: ServerSchemaProbe) -> bool:
        reported = probe.server_version()
        if self.fetch is None or reported is None or reported <= self.version:
            return False
        try:
            fetched = self.fetch()
        except META_FETCH_ERRORS:
            return False
        if not isinstance(fetched, dict):
            return False
        version, tools, routes = fetched.get('mcp_schema_version'), fetched.get('tools'), fetched.get('routes')
        if not (isinstance(version, int) and version > self.version and isinstance(tools, list)
                and isinstance(routes, dict)):
            return False
        self.tools = [t for t in tools if isinstance(t, dict) and isinstance(t.get('name'), str)
                      and isinstance(t.get('inputSchema'), dict)]
        self.routes = {name: spec for name, spec in routes.items() if valid_route(spec)}
        self.version = version
        probe.adapter_version = version
        return True


ARGUMENT_ALIASES = {'task_id': 'id', 'expected_version': 'version', 'query': 'q', 'project': 'project_id'}
TOOL_ARGUMENT_ALIASES = {'project_context': {'project_id': 'id', 'project': 'id'}}


def argument_aliases(tool_name: str) -> dict[str, str]:
    return {**ARGUMENT_ALIASES, **TOOL_ARGUMENT_ALIASES.get(tool_name, {})}


def apply_argument_aliases(tool_name: str, schema: dict, args: dict) -> dict:
    properties = schema['properties']
    mapped = dict(args)
    for alias, target in argument_aliases(tool_name).items():
        if alias in mapped and alias not in properties and target in properties and target not in mapped:
            mapped[target] = mapped.pop(alias)
    return mapped


def argument_problems(schema: dict, args: dict) -> tuple[list[str], list[str]]:
    properties = schema['properties']
    unknown = sorted(set(args) - set(properties))
    missing = [name for name in schema['required'] if name not in args]
    return unknown, missing


def describe_argument_problems(tool_name: str, schema: dict, unknown: list[str], missing: list[str]) -> str:
    properties = schema['properties']
    aliases = argument_aliases(tool_name)
    named = [f'{name} (use {aliases[name]})' if aliases.get(name) in properties else name for name in unknown]
    parts = []
    if unknown:
        parts.append(f"unknown argument(s) {', '.join(named)}")
    if missing:
        parts.append(f"missing required argument(s) {', '.join(missing)}")
    accepted = ', '.join(sorted(properties)) or '(none)'
    return f"Tool {tool_name}: {'; '.join(parts)}. Accepted arguments: {accepted}."


def unknown_tool_message(tool_name: str, probe: ServerSchemaProbe) -> str:
    if probe.adapter_is_stale():
        return f'Unknown tool {tool_name}. ' + probe.stale_message()
    return f'Unknown tool {tool_name}. Call tools/list for the available tools.'
