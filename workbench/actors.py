from typing import Protocol
from urllib.parse import urlsplit

from workbench.errors import Problem
from workbench.store import RESERVED_AGENT_NAMES

HUMAN_ACTOR = 'human'
SIGNED_OUT_ACTOR = 'signed-out'
BROWSER_FETCH_SITES = frozenset({'same-origin'})
SAFE_METHODS = frozenset({'GET', 'HEAD', 'OPTIONS'})
DEFAULT_PORTS = {'http': 80, 'https': 443}


class Headers(Protocol):
    def get(self, name: str, default: str | None = None) -> str | None: ...


def agent_actor(raw_name: str | None) -> str:
    name = (raw_name or '').strip()
    if name.lower() in RESERVED_AGENT_NAMES:
        raise Problem(400, f"X-Agent '{name}' is reserved for the Workbench web UI; send a unique agent name")
    return name


def require_browser_origin(headers: Headers) -> None:
    if headers.get('X-Workbench-Request') != '1':
        raise Problem(403, 'X-Workbench-Request header required for browser writes')
    if headers.get('Sec-Fetch-Site', '').strip().lower() not in BROWSER_FETCH_SITES:
        raise Problem(
            403,
            'Writes without X-Agent must come from the Workbench web UI (same-origin browser request); agents must '
            'send a unique X-Agent',
        )


def require_own_origin(headers: Headers, method: str) -> None:
    origin = headers.get('Origin')
    if origin is None:
        return
    if method in SAFE_METHODS and headers.get('Upgrade') is None:
        return
    if not _is_own_origin(origin, headers.get('Host', '')):
        raise Problem(403, 'Cross-origin requests are not allowed', 'cross_origin')


def _is_own_origin(origin: str, host: str) -> bool:
    try:
        source = urlsplit(origin.strip())
        default_port = DEFAULT_PORTS.get(source.scheme)
        target = urlsplit('//' + host.strip())
        if default_port is None or not source.hostname or not target.hostname:
            return False
        return (source.hostname, source.port or default_port) == (target.hostname, target.port or default_port)
    except ValueError:
        return False
