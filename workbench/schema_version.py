"""Version of the agent-facing tool/argument schema.

Bump MCP_SCHEMA_VERSION whenever an MCP tool or tool argument is added, removed or renamed,
or when an argument's accepted values are renamed. tests/test_mcp.py compares the tool surface
with tests/mcp_schema_snapshot.json and fails until the version is bumped and the snapshot
regenerated (python3 scripts/mcp_schema_snapshot.py --write).
The server reports it in /api/meta; a running MCP adapter that is older fetches the server's tool
catalog (GET /api/mcp/tools, BENCH-138) and adopts it. Give a new tool a ROUTES entry in
workbench/mcp_tools.py when its call is plain REST, so running adapters can call it without a reload;
otherwise they tell the agent to reload.
"""
MCP_SCHEMA_VERSION = 16
