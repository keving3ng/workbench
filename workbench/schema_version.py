"""Version of the agent-facing tool/argument schema.

Bump MCP_SCHEMA_VERSION whenever an MCP tool or tool argument is added, removed or renamed,
or when an argument's accepted values are renamed.
The server reports it in /api/meta; a running MCP adapter compares it with its own copy to
tell agents to reload a stale adapter instead of routing around it.
"""
MCP_SCHEMA_VERSION = 10
