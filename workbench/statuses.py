from dataclasses import dataclass, field

NEEDS_SPEC = 'needs_spec'
STATES = (NEEDS_SPEC, 'ready', 'in_progress', 'waiting_for_results', 'blocked', 'review', 'done', 'cancelled')
NEW_TASK_STATES = (NEEDS_SPEC, 'ready', 'blocked', 'done', 'cancelled')
TERMINAL = ('done', 'cancelled')
DEFAULT_NEW_STATUS = 'ready'
HUMAN_ACTOR = 'human'
AGENT_CLOSED = 'agent_closed'
LEGACY_NEEDS_SPEC = 'backlog'

def canonical_status(status: str | None) -> str | None:
    return NEEDS_SPEC if status == LEGACY_NEEDS_SPEC else status

def status_input(data: dict) -> dict:
    return {**data, 'status': canonical_status(data['status'])} if 'status' in data else dict(data)

def default_new_status(source: object) -> str:
    is_external = isinstance(source, dict) and source.get('external') is True
    return NEEDS_SPEC if is_external else DEFAULT_NEW_STATUS

@dataclass
class StatusChange:
    status: str
    actor: str
    now: float
    columns: dict[str, object] = field(default_factory=dict)
    version_step: int = 1

def released_claim(status: str) -> tuple[str, ...]:
    if status == 'in_progress':
        return ()
    if status == 'done':
        return ('claim_token', 'claim_until')
    return ('claim_owner', 'claim_owner_authenticated', 'claim_token', 'claim_until')

def status_columns(old_status: str, old_completed_at: float | None, change: StatusChange) -> dict[str, object]:
    voided = list(released_claim(change.status))
    if change.status != 'blocked':
        voided.append('blocker')
    if change.status in TERMINAL:
        voided.append('waiting')
    completed_at = None
    if change.status == 'done':
        completed_at = old_completed_at if old_status == 'done' else change.now
    return {
        **change.columns,
        **dict.fromkeys(voided),
        'status': change.status,
        'completed_at': completed_at,
        'updated_at': change.now,
        'updated_by': change.actor,
    }
