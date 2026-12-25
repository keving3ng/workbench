from collections.abc import Iterable

SQLITE_MIN_INTEGER = -(2**63)
SQLITE_MAX_INTEGER = 2**63 - 1


class Problem(Exception):
    def __init__(self, status: int, message: str, code: str | None = None, details: dict | None = None) -> None:
        self.status, self.message = status, message
        self.code, self.details = code, details or {}


def require(ok: object, message: str, status: int = 400, next_action: str = '') -> None:
    if not ok:
        raise Problem(status, message, None, {'next_action': next_action} if next_action else None)


def require_sqlite_integer(value: int, name: str) -> None:
    require(SQLITE_MIN_INTEGER <= value <= SQLITE_MAX_INTEGER, f'{name} is outside the 64-bit integer range')


def is_encodable(text: str) -> bool:
    try:
        text.encode()
    except UnicodeEncodeError:
        return False
    return True


def unencodable_text(value: object, label: str) -> str:
    if isinstance(value, str):
        return '' if is_encodable(value) else label
    children = ()
    if isinstance(value, dict):
        if not all(is_encodable(key) for key in value if isinstance(key, str)):
            return f'{label} field name'.strip()
        children = ((f'{label}.{key}' if label else str(key), item) for key, item in value.items())
    elif isinstance(value, list):
        children = ((f'{label}[{index}]', item) for index, item in enumerate(value))
    return next((found for name, item in children if (found := unencodable_text(item, name))), '')


def string(data: dict, key: str, default: str = '', required: bool = False, limit: int = 50000) -> str:
    value = data.get(key, default)
    require(isinstance(value, str) and len(value) <= limit, f'{key} must be text (maximum {limit} characters)')
    require(not required or bool(value.strip()), f'{key} is required')
    return value.strip()


def page_numbers(query: dict, default: int, maximum: int) -> tuple[int, int]:
    try:
        limit, offset = int(query.get('limit', default)), int(query.get('offset', 0))
    except (TypeError, ValueError) as parse_error:
        raise Problem(400, 'limit and offset must be integers') from parse_error
    require(limit >= 1, 'limit must be at least 1')
    require(offset >= 0, 'offset must be at least 0')
    require(offset <= SQLITE_MAX_INTEGER, f'offset must be at most {SQLITE_MAX_INTEGER}')
    return min(maximum, limit), offset


def require_current_version(sent: object, current: int, item: str = 'task', field: str = 'version') -> None:
    if type(sent) is not int:
        raise Problem(
            409,
            f'{field} is required (integer); the current {field} is {current}. Read the {item} and send its {field}.',
            f'{field}_required',
            {'field': field, f'current_{field}': current},
        )
    if sent != current:
        raise Problem(
            409,
            f'{field} {sent} is stale; the current {field} is {current}. Re-read '
            f'the {item}, reapply your change, and retry.',
            f'stale_{field}',
            {'field': field, f'sent_{field}': sent, f'current_{field}': current},
        )


def require_choice(value: object, choices: Iterable[str], label: str) -> None:
    allowed = tuple(choices)
    require(value in allowed, f"Invalid {label} '{value}'; use one of: {', '.join(allowed)}")


def require_optional_choice(value: object, choices: Iterable[str], label: str) -> None:
    if value is not None:
        require_choice(value, choices, label)


def require_nullable_choice(value: object, choices: Iterable[str], label: str) -> None:
    allowed = tuple(choices)
    require(value is None or value in allowed, f"Invalid {label} '{value}'; use one of: {', '.join(allowed)} or null")


class ReopenRefused(Problem):
    def __init__(self, message: str, task_id: str) -> None:
        super().__init__(409, message)
        self.task_id = task_id
