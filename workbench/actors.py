"""Actor attribution rules shared by the HTTP server and the local CLI dispatcher."""
from .store import Problem

HUMAN_ACTOR = 'human'
RESERVED_AGENT_NAMES = frozenset({HUMAN_ACTOR})
BROWSER_FETCH_SITES = frozenset({'same-origin'})


def agent_actor(raw_name):
    """Return the agent name from X-Agent/WORKBENCH_AGENT, refusing names reserved for the web UI."""
    name = (raw_name or '').strip()
    if name.lower() in RESERVED_AGENT_NAMES:
        raise Problem(400, f"X-Agent '{name}' is reserved for the Workbench web UI; send a unique agent name")
    return name


def require_browser_origin(headers):
    """Browser (human) writes must carry the same-origin fetch metadata that browsers set and page scripts cannot."""
    if headers.get('X-Workbench-Request') != '1':
        raise Problem(403, 'X-Workbench-Request header required for browser writes')
    if headers.get('Sec-Fetch-Site', '').strip().lower() not in BROWSER_FETCH_SITES:
        raise Problem(403, 'Writes without X-Agent must come from the Workbench web UI (same-origin browser request); agents must send a unique X-Agent')
