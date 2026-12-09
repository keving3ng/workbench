"""HTTP-shaped errors and the request validators that raise them.

Every module may import this one; it imports nothing from workbench, so it cannot form a cycle.
"""


class Problem(Exception):
    def __init__(self, status, message, code=None, details=None):
        self.status, self.message = status, message
        self.code, self.details = code, details or {}


def require(ok, message, status=400):
    if not ok:
        raise Problem(status, message)


def string(data, key, default='', required=False, limit=50000):
    value = data.get(key, default)
    require(isinstance(value, str) and len(value) <= limit, f'{key} must be text (maximum {limit} characters)')
    require(not required or bool(value.strip()), f'{key} is required')
    return value.strip()
