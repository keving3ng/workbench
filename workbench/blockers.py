import math
import time
from datetime import UTC, datetime
from urllib.parse import urlsplit

from workbench.errors import require, require_choice, string

CAUSES = ('dependency', 'external_system', 'access_environment', 'user_input',
          'verification', 'missing_information', 'resource', 'custom')
OWNERS = ('agent', 'user', 'dependency_owner', 'external_party', 'shared')
DEFAULT_CHECK_AFTER_SECONDS = 24 * 3600
BLOCKER_SHAPE = (
    'A JSON object, not text: {"cause": one of ' + ', '.join(CAUSES) + '; "reason": text; '
    '"resolution": {"owner": one of ' + ', '.join(OWNERS) + '; "action": text; optional "user_action", '
    '"task_id", "url"}; optional "check_after"}. Send null to clear it.'
)

def check_after_time(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
        except ValueError:
            parsed = None
        require(parsed is not None, 'blocker check_after must be epoch seconds or an ISO 8601 time')
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).timestamp()
    require(
        isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value) and value > 0,
        'blocker check_after must be epoch seconds or an ISO 8601 time',
    )
    return float(value)

def iso_time(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, UTC).isoformat(timespec='seconds').replace('+00:00', 'Z')

def check_after_warning(raw: object, blocker: dict | None) -> str:
    if not blocker or blocker.get('check_after') is None or not isinstance(raw, dict) or raw.get('check_after'):
        return ''
    return (
        'An agent-owned block needs check_after or resolution.task_id; check_after was set to '
        f"{iso_time(blocker['check_after'])} (24 hours from now). The wait is reassessed then."
    )

def validate_blocker(value: object) -> dict | None:
    if value is None:
        return None
    require(isinstance(value, dict), 'blocker must be an object or null. ' + BLOCKER_SHAPE)
    require(not set(value) - {'cause', 'reason', 'resolution', 'check_after'}, 'Unknown blocker field')
    cause = string(value, 'cause', required=True)
    require_choice(cause, CAUSES, 'blocker cause')
    reason = string(value, 'reason', required=True)
    resolution = value.get('resolution')
    require(isinstance(resolution, dict), 'blocker resolution must be an object')
    require(
        not set(resolution) - {'owner', 'action', 'user_action', 'task_id', 'url'}, 'Unknown blocker resolution field'
    )
    owner = string(resolution, 'owner', required=True)
    require_choice(owner, OWNERS, 'blocker resolution owner')
    action = string(resolution, 'action', required=True)
    user_action = string(resolution, 'user_action', required=owner == 'shared')
    require(owner in ('user', 'shared') or not user_action,
            'user_action applies only when the user owns or shares the resolution')
    task_id = string(resolution, 'task_id', limit=100).upper()
    url = string(resolution, 'url', limit=2000)
    if url:
        try:
            parsed = urlsplit(url)
            safe = (
                parsed.scheme in ('http', 'https')
                and bool(parsed.hostname)
                and not parsed.username
                and not parsed.password
            )
        except ValueError:
            safe = False
        require(safe, 'blocker resolution url must be an HTTP(S) URL without credentials')
    check_after = check_after_time(value.get('check_after'))
    if owner == 'agent' and not task_id and check_after is None:
        check_after = time.time() + DEFAULT_CHECK_AFTER_SECONDS
    return {'cause': cause, 'reason': reason, 'check_after': check_after, 'resolution': {
        'owner': owner, 'action': action, 'user_action': user_action,
        'task_id': task_id, 'url': url}}
