"""Version of the agent-facing tool/argument schema.

Bump MCP_SCHEMA_VERSION whenever an MCP tool or tool argument is added, removed or renamed,
or when an argument's accepted values are renamed. tests/test_mcp.py compares the tool surface
with tests/mcp_schema_snapshot.json and fails until the version is bumped and the snapshot
regenerated (python3 scripts/mcp_schema_snapshot.py --write).
The server reports it in /api/meta; a running MCP adapter compares it with its own copy to
tell agents to reload a stale adapter instead of routing around it.
"""
MCP_SCHEMA_VERSION = 14
