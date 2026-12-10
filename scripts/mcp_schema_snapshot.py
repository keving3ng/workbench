#!/usr/bin/env python3
"""Snapshot of the MCP tool surface, checked by tests/test_mcp.py.

The surface is every tool's input schema without descriptions: argument names, types, accepted
values, required arguments and size limits. Running adapters compare MCP_SCHEMA_VERSION with the server to tell agents
to reload,
so any surface change needs a version bump.

    python3 scripts/mcp_schema_snapshot.py --write

regenerates tests/mcp_schema_snapshot.json. It refuses to write a changed surface while
MCP_SCHEMA_VERSION still equals the version recorded in the snapshot.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from workbench.mcp import TOOLS
from workbench.schema_version import MCP_SCHEMA_VERSION

SNAPSHOT = ROOT / 'tests' / 'mcp_schema_snapshot.json'
REGENERATE_COMMAND = 'python3 scripts/mcp_schema_snapshot.py --write'
KEPT_KEYS = ('type', 'enum', 'required', 'additionalProperties', 'minItems', 'maxItems')


def argument_shape(schema: dict) -> dict:
    shape = {key: schema[key] for key in KEPT_KEYS if key in schema}
    if 'properties' in schema:
        shape['properties'] = {name: argument_shape(value) for name, value in sorted(schema['properties'].items())}
    if 'items' in schema:
        shape['items'] = argument_shape(schema['items'])
    return shape


def live_surface() -> dict:
    surface = {}
    for definition in TOOLS:
        surface[definition['name']] = argument_shape(definition['inputSchema'])
    return dict(sorted(surface.items()))


def load_snapshot() -> dict:
    return json.loads(SNAPSHOT.read_text(encoding='utf-8'))


def surface_problem(snapshot: dict, surface: dict, version: int) -> str | None:
    """Return the failure message for a stale snapshot, or None when it is current."""
    if snapshot['tools'] == surface and snapshot['mcp_schema_version'] == version:
        return None
    if snapshot['tools'] != surface and snapshot['mcp_schema_version'] == version:
        return ('MCP tool surface changed: bump MCP_SCHEMA_VERSION in workbench/schema_version.py '
                f'and regenerate the snapshot with {REGENERATE_COMMAND}')
    return (f'MCP_SCHEMA_VERSION is {version} but the snapshot records {snapshot["mcp_schema_version"]}: '
            f'regenerate the snapshot with {REGENERATE_COMMAND}')


def write_snapshot() -> int:
    surface = live_surface()
    if SNAPSHOT.exists():
        snapshot = load_snapshot()
        if snapshot['tools'] != surface and snapshot['mcp_schema_version'] == MCP_SCHEMA_VERSION:
            print(
                'mcp_schema_snapshot: the tool surface changed; bump MCP_SCHEMA_VERSION in '
                'workbench/schema_version.py first',
                file=sys.stderr,
            )
            return 1
    payload = {'mcp_schema_version': MCP_SCHEMA_VERSION, 'tools': surface}
    SNAPSHOT.write_text(json.dumps(payload, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    print(f'mcp_schema_snapshot: wrote {SNAPSHOT.relative_to(ROOT)} for MCP_SCHEMA_VERSION {MCP_SCHEMA_VERSION}')
    return 0


def main(argv: list[str]) -> int:
    if '--write' in argv:
        return write_snapshot()
    problem = surface_problem(load_snapshot(), live_surface(), MCP_SCHEMA_VERSION)
    if problem:
        print(problem, file=sys.stderr)
        return 1
    print('mcp_schema_snapshot: snapshot is current')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
