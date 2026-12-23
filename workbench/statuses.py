NEEDS_SPEC = 'needs_spec'
STATES = (NEEDS_SPEC, 'ready', 'in_progress', 'waiting_for_results', 'blocked', 'review', 'done', 'cancelled')
NEW_TASK_STATES = (NEEDS_SPEC, 'ready', 'blocked', 'done', 'cancelled')
TERMINAL = ('done', 'cancelled')
DEFAULT_NEW_STATUS = 'ready'
LEGACY_NEEDS_SPEC = 'backlog'

def canonical_status(status: str | None) -> str | None:
    return NEEDS_SPEC if status == LEGACY_NEEDS_SPEC else status

def status_input(data: dict) -> dict:
    return {**data, 'status': canonical_status(data['status'])} if 'status' in data else dict(data)

def default_new_status(source: object) -> str:
    is_external = isinstance(source, dict) and source.get('external') is True
    return NEEDS_SPEC if is_external else DEFAULT_NEW_STATUS
