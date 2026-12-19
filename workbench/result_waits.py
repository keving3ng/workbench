import time

from workbench.blockers import check_after_time, validate_blocker
from workbench.errors import require, string

WAITING_STATUS = 'waiting_for_results'
RESULTS_DUE = 'results_due'
HUMAN_OWNER = 'human'
WAITING_SHAPE = (
    'A JSON object: {"check_after": epoch seconds or ISO 8601 time in the future; "reason": what is running and why; '
    '"metric": the metric or condition to read at check_after; optional "closes_when": the result that closes it}.'
)


def validate_waiting(value: object, actor: str, now: float | None = None) -> dict:
    require(isinstance(value, dict), f'{WAITING_STATUS} needs waiting. ' + WAITING_SHAPE)
    require(
        not set(value) - {'check_after', 'reason', 'metric', 'closes_when'}, 'Unknown waiting field. ' + WAITING_SHAPE
    )
    check_after = check_after_time(value.get('check_after'))
    require(
        check_after is not None and check_after > (time.time() if now is None else now),
        'waiting.check_after must be a future time. ' + WAITING_SHAPE,
    )
    return {
        'check_after': check_after,
        'reason': string(value, 'reason', required=True, limit=2000),
        'metric': string(value, 'metric', required=True, limit=2000),
        'closes_when': string(value, 'closes_when', limit=2000),
        'owner': actor,
    }


def waiting_for_update(old: dict, data: dict, status: str, actor: str) -> dict | None:
    if status != WAITING_STATUS:
        require(data.get('waiting') is None, f'waiting applies only when status is {WAITING_STATUS}')
        return None if 'waiting' in data or status in ('done', 'cancelled') else old.get('waiting')
    if 'waiting' not in data and old['status'] == WAITING_STATUS:
        return old['waiting']
    return validate_waiting(data.get('waiting'), actor)


def due_handoff(waiting: dict) -> tuple[str, dict | None]:
    if waiting['owner'] != HUMAN_OWNER:
        return 'ready', None
    action = f"Read {waiting['metric']} and decide" + (
        f" (closes when: {waiting['closes_when']})" if waiting['closes_when'] else ''
    )
    return 'blocked', validate_blocker({
        'cause': 'verification',
        'reason': f"Results are due: {waiting['reason']}",
        'resolution': {'owner': 'user', 'action': action[:2000]},
    })
