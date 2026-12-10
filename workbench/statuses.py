"""Task statuses, the default for new tasks, and the transitional `backlog` input alias.

BENCH-91 renamed `backlog` to `needs_spec`. Inputs (create, batch create, update and list
filters) still accept `backlog` so older MCP adapters and Bullpen keep working; responses
only ever contain `needs_spec`. Remove the alias once no client sends `backlog`.
"""
NEEDS_SPEC = 'needs_spec'
STATES = (NEEDS_SPEC, 'ready', 'in_progress', 'blocked', 'review', 'done', 'cancelled')
TERMINAL = ('done', 'cancelled')
DEFAULT_NEW_STATUS = 'ready'
LEGACY_NEEDS_SPEC = 'backlog'

def canonical_status(status: str | None) -> str | None:
    """Translate the retired status name; every other value passes through to validation."""
    return NEEDS_SPEC if status == LEGACY_NEEDS_SPEC else status

def status_input(data: dict) -> dict:
    """Copy of a request body with a canonical status, when it has one."""
    return {**data, 'status': canonical_status(data['status'])} if 'status' in data else dict(data)

def default_new_status(source: object) -> str:
    """New tasks start ready. Text marked as coming from outside waits for review instead of being dispatched."""
    is_external = isinstance(source, dict) and source.get('external') is True
    return NEEDS_SPEC if is_external else DEFAULT_NEW_STATUS
