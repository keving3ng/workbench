import json
import math
import re
import time
from datetime import UTC, datetime
from urllib.parse import urlsplit

from workbench.errors import require, require_choice, string

CAUSES = ('dependency', 'external_system', 'access_environment', 'user_input',
          'verification', 'missing_information', 'resource', 'release', 'custom')
PREREQUISITE_CAUSES = ('dependency', 'release')
USER_OWNERS = ('user', 'shared')
OWNERS = ('agent', 'user', 'dependency_owner', 'external_party', 'shared')
QUESTION_KINDS = ('money_or_player_data', 'access_or_login', 'destructive_or_first_publish', 'hands_on',
                  'product_direction')
QUESTION_OPTIONS_LIMIT = 4
QUESTION_EFFECTS = ('proceed', 'refuse')
QUESTION_OPTION_CHARS = 200
CONDITION_KINDS = ('commit_live', 'finished_live', 'hold_cleared')
DEFAULT_CHECK_AFTER_SECONDS = 24 * 3600
DEFAULTED = 'check_after_default'
LEON_REVIEW_ACTION = 'Leon reviews'
RELEASE_WAIT_ACTION = 'ships with next self-deploy'
LIVE_CONDITION_KINDS = ('commit_live', 'finished_live')
BLOCKER_SHAPE = (
    'A JSON object, not text: {"cause": one of ' + ', '.join(CAUSES) + '; "reason": text; '
    '"resolution": {"owner": one of ' + ', '.join(OWNERS) + '; "action": text; optional "user_action", '
    '"task_id", "url", "kind" (one of ' + ', '.join(QUESTION_KINDS) + '), "recommendation", "options" (list), '
    '"condition"}; optional "check_after"}. A blocker needs check_after or one of resolution.task_id, '
    'resolution.condition, resolution.user_action, resolution.options or resolution.url. Send null to clear it.'
)

FIRST_SHOWN = -62135510400
LAST_SHOWN = 253402300799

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

def shown_seconds(seconds: float) -> float:
    return max(FIRST_SHOWN, min(seconds, LAST_SHOWN))


def iso_time(seconds: float) -> str:
    return datetime.fromtimestamp(shown_seconds(seconds), UTC).isoformat(timespec='seconds').replace('+00:00', 'Z')

def check_after_warning(raw: object, blocker: dict | None) -> str:
    if not blocker or blocker.get('check_after') is None or not isinstance(raw, dict) or raw.get('check_after'):
        return ''
    return (
        'An agent-owned block needs check_after or resolution.task_id; check_after was set to '
        f"{iso_time(blocker['check_after'])} (24 hours from now). The wait is reassessed then."
    )


def condition_warning(raw: object, blocker: dict | None) -> str:
    if not blocker or not isinstance(raw, dict):
        return ''
    resolution = blocker.get('resolution') or {}
    named = resolution.get('condition') or resolution.get('task_id') or resolution.get('url')
    if resolution.get('owner') != 'agent' or named:
        return ''
    return (
        'An agent-owned wait should name what ends it: resolution.condition with kind commit_live, project and commit, '
        'resolution.task_id, or resolution.url. Without one it is only rechecked on the weekly schedule.'
    )


def wait_warnings(raw: object, blocker: dict | None) -> str:
    return ' '.join(part for part in (check_after_warning(raw, blocker), condition_warning(raw, blocker)) if part)

def validate_blocker(value: object) -> dict | None:
    if value is None:
        return None
    require(isinstance(value, dict), 'blocker must be an object or null. ' + BLOCKER_SHAPE)
    require(not set(value) - {'cause', 'reason', 'resolution', 'check_after', DEFAULTED}, 'Unknown blocker field')
    cause = string(value, 'cause', required=True)
    require_choice(cause, CAUSES, 'blocker cause')
    reason = string(value, 'reason', required=True)
    resolution = value.get('resolution')
    require(isinstance(resolution, dict), 'blocker resolution must be an object')
    require(
        not set(resolution) - {'owner', 'action', 'user_action', 'task_id', 'url', 'condition',
                               'kind', 'recommendation', 'options'},
        'Unknown blocker resolution field',
    )
    owner = string(resolution, 'owner', required=True)
    require_choice(owner, OWNERS, 'blocker resolution owner')
    action = string(resolution, 'action', required=True)
    user_action = string(resolution, 'user_action', required=owner == 'shared')
    require(owner in USER_OWNERS or not user_action,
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
    question = validate_question(owner, resolution)
    condition = validate_condition(resolution.get('condition'))
    require(condition is None or owner == 'agent', 'blocker resolution condition applies only to agent-owned waits')
    check_after = check_after_time(value.get('check_after'))
    defaulted = False
    if owner == 'agent' and (not task_id or condition is not None) and check_after is None:
        check_after = time.time() + DEFAULT_CHECK_AFTER_SECONDS
        defaulted = True
    shaped = {'owner': owner, 'action': action, 'user_action': user_action, 'task_id': task_id, 'url': url}
    if condition is not None:
        shaped['condition'] = condition
    stored = {'cause': cause, 'reason': reason, 'check_after': check_after, 'resolution': {**shaped, **question}}
    return {**stored, DEFAULTED: True} if defaulted else stored


def only_time_would_retry(blocker: dict) -> bool:
    resolution = blocker.get('resolution') or {}
    if resolution.get('task_id'):
        return False
    if resolution.get('action') == LEON_REVIEW_ACTION:
        return True
    return blocker.get('cause') in PREREQUISITE_CAUSES and blocker.get(DEFAULTED) is True


def stored_blocker(raw: str | None) -> dict | None:
    try:
        value = json.loads(raw) if raw else None
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def is_release_wait(blocker: dict | None) -> bool:
    resolution = (blocker or {}).get('resolution')
    if not isinstance(resolution, dict):
        return False
    if resolution.get('owner') in USER_OWNERS or blocker.get('keeps_coming_back'):
        return False
    condition = resolution.get('condition')
    return (
        blocker.get('cause') == 'release'
        or resolution.get('action') == RELEASE_WAIT_ACTION
        or (isinstance(condition, dict) and condition.get('kind') in LIVE_CONDITION_KINDS)
    )


def waits_only_for_release(status: str, blocker: dict | None, kevin_hold: object) -> bool:
    return status == 'blocked' and not kevin_hold and is_release_wait(blocker)


def is_routine_check_back(blocker: dict) -> bool:
    resolution = blocker.get('resolution') or {}
    set_by_a_rule = (
        blocker.get(DEFAULTED) or blocker.get('keeps_coming_back') or resolution.get('condition')
        or resolution.get('action') == LEON_REVIEW_ACTION
    )
    return resolution.get('owner') == 'agent' and bool(set_by_a_rule)


COMMIT_PATTERN = re.compile(r'[0-9a-f]{7,40}\Z')


def validate_condition(value: object) -> dict | None:
    if value is None:
        return None
    require(isinstance(value, dict), 'blocker resolution condition must be an object. ' + CONDITION_SHAPE)
    if 'kind' in value:
        require_choice(value['kind'], CONDITION_KINDS, 'blocker resolution condition kind')
    if value.get('kind') == 'hold_cleared':
        return validate_hold_cleared(value)
    if value.get('kind') == 'finished_live':
        return validate_finished_live(value)
    require(set(value) == {'kind', 'project', 'commit'},
            'blocker resolution condition needs kind, project and commit. ' + CONDITION_SHAPE)
    project = string(value, 'project', required=True, limit=100)
    commit = string(value, 'commit', required=True, limit=40)
    require(COMMIT_PATTERN.match(commit) is not None,
            'blocker resolution condition commit must be 7 to 40 lowercase hex characters')
    return {'kind': 'commit_live', 'project': project, 'commit': commit}


def validate_hold_cleared(value: dict) -> dict:
    require(set(value) == {'kind', 'label'},
            'blocker resolution condition hold_cleared needs kind and label. ' + CONDITION_SHAPE)
    return {'kind': 'hold_cleared', 'label': string(value, 'label', required=True, limit=100)}


def validate_finished_live(value: dict) -> dict:
    require(set(value) - set(WAIT_AUTHOR_FIELDS) == {'kind', 'project', 'commit', 'proof', 'open_check'},
            'blocker resolution condition finished_live needs kind, project, commit, proof and open_check. '
            + CONDITION_SHAPE)
    project = string(value, 'project', required=True, limit=100)
    commit = string(value, 'commit', required=True, limit=40)
    require(COMMIT_PATTERN.match(commit) is not None,
            'blocker resolution condition commit must be 7 to 40 lowercase hex characters')
    proof = string(value, 'proof', required=True, limit=4000)
    require(isinstance(value['open_check'], bool), 'finished_live open_check must be true or false')
    return {'kind': 'finished_live', 'project': project, 'commit': commit, 'proof': proof,
            'open_check': value['open_check']}


WAIT_AUTHOR_FIELDS = ('set_by', 'set_with_authority')


def wait_condition(blocker: dict | None) -> dict:
    return ((blocker or {}).get('resolution') or {}).get('condition') or {}


def without_author(condition: dict) -> dict:
    return {key: value for key, value in condition.items() if key not in WAIT_AUTHOR_FIELDS}


def with_wait_author(blocker: dict | None, actor: str, authority: bool, stored: dict | None = None) -> dict | None:
    condition, before = wait_condition(blocker), wait_condition(stored)
    if condition.get('kind') != 'finished_live':
        return blocker
    if authority and without_author(condition) == without_author(before):
        condition.update({key: before[key] for key in WAIT_AUTHOR_FIELDS if key in before})
    else:
        condition.update(set_by=actor, set_with_authority=authority)
    return blocker


CONDITION_SHAPE = ('Shape: {"kind": "commit_live", "project": "<project id>", "commit": "<sha>"}, '
                   '{"kind": "finished_live", "project": "<project id>", "commit": "<sha>", "proof": "<text>", '
                   '"open_check": true or false} or {"kind": "hold_cleared", "label": "<ticket label>"}.')


def validate_question(owner: str, resolution: dict) -> dict:
    kind = string(resolution, 'kind', limit=100)
    recommendation = string(resolution, 'recommendation', limit=2000)
    options = resolution.get('options')
    if owner not in USER_OWNERS:
        require(not kind and not recommendation and not options,
                'kind, recommendation and options apply only when the user owns or shares the resolution')
        return {}
    if kind:
        require(kind in QUESTION_KINDS, 'Kevin question kind must be one of ' + ', '.join(QUESTION_KINDS))
    if options is None:
        options = []
    require(
        isinstance(options, list) and len(options) <= QUESTION_OPTIONS_LIMIT
        and all(isinstance(option, str) and 0 < len(option.strip()) <= QUESTION_OPTION_CHARS for option in options),
        f'Kevin question options must be up to {QUESTION_OPTIONS_LIMIT} entries of {QUESTION_OPTION_CHARS} characters',
    )
    stated = {'kind': kind, 'recommendation': recommendation, 'options': [option.strip() for option in options]}
    return {key: value for key, value in stated.items() if value}
