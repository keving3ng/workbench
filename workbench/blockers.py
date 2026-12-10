"""Validation for optional structured task blockers; legacy callers may omit them."""
from urllib.parse import urlsplit

from workbench.errors import require, string

CAUSES = ('dependency', 'external_system', 'access_environment', 'user_input',
          'verification', 'missing_information', 'resource', 'custom')
OWNERS = ('agent', 'user', 'dependency_owner', 'external_party', 'shared')

def validate_blocker(value: object) -> dict | None:
    if value is None:
        return None
    require(isinstance(value, dict), 'blocker must be an object or null')
    require(not set(value) - {'cause', 'reason', 'resolution'}, 'Unknown blocker field')
    cause = string(value, 'cause', required=True)
    require(cause in CAUSES, 'Invalid blocker cause')
    reason = string(value, 'reason', required=True)
    resolution = value.get('resolution')
    require(isinstance(resolution, dict), 'blocker resolution must be an object')
    require(
        not set(resolution) - {'owner', 'action', 'user_action', 'task_id', 'url'}, 'Unknown blocker resolution field'
    )
    owner = string(resolution, 'owner', required=True)
    require(owner in OWNERS, 'Invalid blocker resolution owner')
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
    return {'cause': cause, 'reason': reason, 'resolution': {
        'owner': owner, 'action': action, 'user_action': user_action,
        'task_id': task_id, 'url': url}}
