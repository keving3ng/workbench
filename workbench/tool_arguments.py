"""Validate MCP tool arguments with actionable, field-named errors and detect a stale adapter."""
import http.client
import sqlite3
import time
from collections.abc import Callable

from workbench.schema_version import MCP_SCHEMA_VERSION

SERVER_VERSION_TTL_SECONDS = 60
OUTDATED_GAP = 1
# What fetching /api/meta can raise: network (OSError), HTTP status (RuntimeError), bad JSON (ValueError),
# a broken HTTP exchange, or a local WORKBENCH_DB error.
META_FETCH_ERRORS = (OSError, RuntimeError, ValueError, http.client.HTTPException, sqlite3.Error)
RELOAD_HINT = ('Ask the user to reload the Workbench MCP server (restart the client or reconnect the MCP); '
               'do not route around it with curl, wb.py or the web UI.')


class ServerSchemaProbe:
    """Caches the server's reported MCP schema version for a short time."""

    def __init__(self, fetch_meta: Callable[[], object], clock: Callable[[], float] = time.monotonic) -> None:
        self.fetch_meta = fetch_meta
        self.clock = clock
        self.cached_version = None
        self.fetched_at = None

    def server_version(self) -> int | None:
        now = self.clock()
        if self.fetched_at is not None and now - self.fetched_at < SERVER_VERSION_TTL_SECONDS:
            return self.cached_version
        try:
            meta = self.fetch_meta()
            reported = meta.get('mcp_schema_version') if isinstance(meta, dict) else None
            self.cached_version = reported if isinstance(reported, int) else None
        except META_FETCH_ERRORS:  # an unreachable server must never mask the original argument error
            self.cached_version = None
        self.fetched_at = now
        return self.cached_version

    def adapter_is_stale(self) -> bool:
        reported = self.server_version()
        return reported is not None and reported > MCP_SCHEMA_VERSION

    def outdated_warning(self) -> dict[str, object] | None:
        """BENCH-133: a warning for every response once the server schema is over one version ahead."""
        reported = self.server_version()
        if reported is None or reported - MCP_SCHEMA_VERSION <= OUTDATED_GAP:
            return None
        return {
            'warning': 'adapter_outdated',
            'adapter_schema_version': MCP_SCHEMA_VERSION,
            'server_schema_version': reported,
            'action': RELOAD_HINT,
        }

    def stale_message(self) -> str:
        return (
            f'Workbench schema v{self.cached_version} is newer than this MCP adapter (v{MCP_SCHEMA_VERSION}). '
            + RELOAD_HINT
        )


ARGUMENT_ALIASES = {'task_id': 'id', 'expected_version': 'version'}
TOOL_ARGUMENT_ALIASES = {'project_context': {'project_id': 'id'}}


def apply_argument_aliases(tool_name: str, schema: dict, args: dict) -> dict:
    """Map common alternative names (task_id, expected_version; project_id for project_context) onto the tool's own
    argument names.

    An alias is applied only when the tool does not itself define the alias name and the target is missing.
    """
    properties = schema['properties']
    mapped = dict(args)
    aliases = {**ARGUMENT_ALIASES, **TOOL_ARGUMENT_ALIASES.get(tool_name, {})}
    for alias, target in aliases.items():
        if alias in mapped and alias not in properties and target in properties and target not in mapped:
            mapped[target] = mapped.pop(alias)
    return mapped


def argument_problems(schema: dict, args: dict) -> tuple[list[str], list[str]]:
    """Return (unknown, missing) argument names for a tool call."""
    properties = schema['properties']
    unknown = sorted(set(args) - set(properties))
    missing = [name for name in schema['required'] if name not in args]
    return unknown, missing


def describe_argument_problems(tool_name: str, schema: dict, unknown: list[str], missing: list[str]) -> str:
    parts = []
    if unknown:
        parts.append(f"unknown argument(s) {', '.join(unknown)}")
    if missing:
        parts.append(f"missing required argument(s) {', '.join(missing)}")
    accepted = ', '.join(sorted(schema['properties'])) or '(none)'
    return f"Tool {tool_name}: {'; '.join(parts)}. Accepted arguments: {accepted}."


def unknown_tool_message(tool_name: str, probe: ServerSchemaProbe) -> str:
    if probe.adapter_is_stale():
        return f'Unknown tool {tool_name}. ' + probe.stale_message()
    return f'Unknown tool {tool_name}. Call tools/list for the available tools.'
