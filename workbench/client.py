"""Portable JSON CLI: python3 -m workbench.client [--as LANE] METHOD /api/path [JSON or @file].

Claim tokens are kept in the same per-agent cache as the MCP adapter (~/.config/keg/workbench-claims/<agent>.json)
and sent automatically on later calls for the ticket, so they are never printed or copied. --as acts under a named
lane's identity (for example to transfer that lane's claim back to this agent).
"""
import argparse
import http.client
import ipaddress
import json
import os
import re
import socket
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener, urlopen

from workbench.claim_cache import ClaimCache, cache_path_for, hand_over, is_stale_token_error
from workbench.local import LocalRequest, dispatch_request

DEFAULT_TIMEOUT_SECONDS=30
TOKEN_PREFIX='wbt_'
DEFAULT_TOKEN_DIRECTORY=Path('~/.config/workbench/tokens')
TASK_ROUTE=re.compile(r'^/api/tasks/([^/?#]+)(?:/([a-z-]+))?/?(?:[?#].*)?$')
# Routes whose claim token the cache supplies, as in the MCP catalog (workbench/mcp_tools.py).
FENCED_ACTIONS=('heartbeat','release','transfer','checkpoint','delivery')
TOKEN_ROUTES=('claim','heartbeat')
HIDDEN_TOKEN='(kept in the claim cache)'
CREATE_ROUTES=('/api/tasks','/api/tasks/batch')

MAC_AGENT='claude-mac'

def agent_name() -> str:
    """BENCH-206: an unnamed run on the Mac that has the stored claude-mac token files as claude-mac, not agent-<host>."""
    configured=os.getenv('WORKBENCH_AGENT')
    if configured:
        return configured
    if stored_token_exists(MAC_AGENT):
        return MAC_AGENT
    return 'agent-'+os.uname().nodename

def stored_token_exists(agent: str) -> bool:
    """True when ~/.config/workbench/tokens/<agent> holds a wbt_ token. Ignores WORKBENCH_TOKEN_FILE on purpose."""
    try:
        value=(DEFAULT_TOKEN_DIRECTORY.expanduser()/agent).read_text().strip()
    except OSError:
        return False
    return value.startswith(TOKEN_PREFIX)

SHARED_WORKER_TOKEN_NAME='claude-mac-workers'
MAC_WORKER_PREFIX='claude-mac-'

def token_file_candidates(agent: str) -> list[Path]:
    """WORKBENCH_TOKEN_FILE first, then ~/.config/workbench/tokens/<agent>.

    BENCH-206: a claude-mac-* worker with no file of its own falls back to the shared claude-mac-workers file.
    """
    candidates=[]
    if os.getenv('WORKBENCH_TOKEN_FILE'):
        candidates.append(Path(os.environ['WORKBENCH_TOKEN_FILE']).expanduser())
    candidates.append(DEFAULT_TOKEN_DIRECTORY.expanduser()/agent)
    if agent.startswith(MAC_WORKER_PREFIX):
        candidates.append(DEFAULT_TOKEN_DIRECTORY.expanduser()/SHARED_WORKER_TOKEN_NAME)
    return candidates

def read_agent_token(agent: str) -> str:
    """Return the first Workbench agent token (wbt_...) found, or ''.

    Files that hold something else, such as a legacy access key, are skipped. The file is read on every
    request, so a token issued while an adapter is running is picked up without a restart.
    """
    for path in token_file_candidates(agent):
        try:
            value=path.read_text().strip()
        except OSError:
            continue
        if value.startswith(TOKEN_PREFIX):
            return value
    return ''

def open_api(req: Request, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> http.client.HTTPResponse:
    connect_ip=os.getenv('WORKBENCH_CONNECT_IP')
    if not connect_ip:
        return urlopen(req,timeout=timeout)
    ipaddress.ip_address(connect_ip)
    if not req.full_url.startswith('https://'):
        raise ValueError('WORKBENCH_CONNECT_IP requires HTTPS')
    class Connection(http.client.HTTPSConnection):
        def __init__(self,*args,**kwargs):
            super().__init__(*args,**kwargs)
            self._create_connection = lambda address, timeout, source_address=None: socket.create_connection(
                (connect_ip, address[1]), timeout, source_address
            )

    class Handler(HTTPSHandler):
        def https_open(self, request: Request) -> http.client.HTTPResponse:
            return self.do_open(Connection,request,context=self._context)
    return build_opener(ProxyHandler({}),Handler()).open(req,timeout=timeout)

def request(
        method: str, path: str, data: dict | None = None, claim_token: str | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS
) -> object:
    url = os.getenv('WORKBENCH_URL','http://127.0.0.1:8402').rstrip('/')
    if not path.startswith('/api/') or '\n' in path or '\r' in path:
        raise ValueError('Path must start with /api/')
    if os.getenv('WORKBENCH_DB'):
        return dispatch_request(
            Path(os.environ['WORKBENCH_DB']).expanduser(),
            LocalRequest(method, path, data),
            agent_name(),
            claim_token or os.getenv('WORKBENCH_CLAIM_TOKEN', ''),
        )
    agent = agent_name()
    headers = {'X-Agent':agent,'Content-Type':'application/json'}
    agent_token = read_agent_token(agent)
    if agent_token:
        headers['Authorization'] = 'Bearer '+agent_token
    claim_token = claim_token or os.getenv('WORKBENCH_CLAIM_TOKEN','')
    if claim_token:
        headers['X-Claim-Token'] = claim_token
    req = Request(url+path,data=json.dumps(data).encode() if data is not None else None,headers=headers,method=method)
    try:
        with open_api(req,timeout) as response:
            return json.load(response)
    except HTTPError as error:
        raise RuntimeError(f'HTTP {error.code}: {error.read().decode()}') from None

def fenced_task(method: str, path: str, data: dict | None) -> str:
    """Return the ticket id whose claim token this call needs, or ''."""
    match = TASK_ROUTE.match(path)
    if match and method == 'PATCH' and not match[2]:
        return match[1]
    if match and method == 'POST' and match[2] in FENCED_ACTIONS:
        return match[1]
    if method == 'POST' and path.split('?')[0].rstrip('/') == '/api/artifacts' and isinstance(data, dict):
        return str(data.get('task_id') or '')
    return ''


def remember_tokens(cache: ClaimCache, method: str, path: str, data: dict | None, result: object) -> None:
    """Keep the shared cache in step with the claims this identity holds (same rules as the MCP adapter)."""
    if not isinstance(result, dict) or method not in ('POST', 'PATCH'):
        return
    clean = path.split('?')[0].rstrip('/')
    match = TASK_ROUTE.match(clean)
    action = match[2] if match else None
    body = data if isinstance(data, dict) else {}
    if clean == '/api/tasks/next':
        completed = result.get('completed_task') or {}
        if completed.get('id'):
            cache.forget(completed['id'])
        upcoming = result.get('next_task') or {}
        if upcoming.get('claim_token') and upcoming.get('id'):
            cache.remember(upcoming['id'], upcoming['claim_token'])
    elif (action in TOKEN_ROUTES or clean == '/api/claim-next') and result.get('claim_token') and result.get('id'):
        cache.remember(result['id'], result['claim_token'])
    elif match and action in ('release', 'transfer'):
        cache.forget(match[1])
        if action == 'transfer':
            hand_over(cache.path, str(body.get('to_owner') or ''), match[1].upper(), result.get('claim_token'))
    elif match and not action and method == 'PATCH' and result.get('status') != 'in_progress':
        cache.forget(match[1])


def cached_request(method: str, path: str, data: dict | None) -> object:
    """request() with the shared claim-token cache: sends the cached token and stores new ones (BENCH-139)."""
    cache = ClaimCache(cache_path_for(agent_name()))
    body = data
    if path == '/api/tasks/next' and isinstance(data, dict) and isinstance(data.get('complete_current'), dict):
        current = data['complete_current']
        cached = cache.get(current.get('id', '')) if current.get('id') and not current.get('claim_token') else None
        if cached:
            body = {**data, 'complete_current': {**current, 'claim_token': cached}}
    task_id = fenced_task(method, path, data)
    explicit = os.getenv('WORKBENCH_CLAIM_TOKEN', '')
    cached = None if explicit or not task_id else cache.get(task_id)
    try:
        result = request(method, path, body, cached)
    except RuntimeError as error:
        if not (cached and is_stale_token_error(error)):
            raise
        # The cached token outlived its claim; drop it and retry as the caller sent it.
        cache.forget(task_id)
        result = request(method, path, body)
    remember_tokens(cache, method, path, data, result)
    return result


def act_as_lane(lane: str) -> None:
    """Switch this process to a named lane's identity and claim cache, keeping this agent's token if the lane has none.

    The server still decides whether the token's scope admits the lane name (prefix-scoped tokens admit <agent>-<lane>).
    """
    own = agent_name()
    if not read_agent_token(lane) and read_agent_token(own) and not os.getenv('WORKBENCH_TOKEN_FILE'):
        os.environ['WORKBENCH_TOKEN_FILE'] = str(DEFAULT_TOKEN_DIRECTORY.expanduser()/own)
    os.environ['WORKBENCH_AGENT'] = lane


def hide_tokens(value: object) -> object:
    """Replace every claim_token in a response so wb.py never prints one by default."""
    if isinstance(value, dict):
        return {k: (HIDDEN_TOKEN if k == 'claim_token' and v else hide_tokens(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [hide_tokens(item) for item in value]
    return value


def unauthenticated_filing_warning(method: str, path: str, result: object) -> str:
    """BENCH-161: one stderr line when a ticket this call created was filed under an unauthenticated name, else ''.

    Bullpen will not start such tickets without Kevin's approval, and nothing else tells the filer.
    """
    if method != 'POST' or path.split('?')[0].rstrip('/') not in CREATE_ROUTES or not isinstance(result, dict):
        return ''
    tasks = result.get('items') if isinstance(result.get('items'), list) else [result]
    unauthenticated = [t for t in tasks if isinstance(t, dict) and t.get('created_by_authenticated') is False]
    if not unauthenticated:
        return ''
    ids = ', '.join(str(t.get('id')) for t in unauthenticated)
    name = unauthenticated[0].get('created_by') or agent_name()
    return (
        f'warning: {ids} filed under the unauthenticated name {name!r}; automated runs will not pick it up '
        f'without Kevin\'s approval. To file under a known identity, set WORKBENCH_AGENT and put that agent\'s '
        f'wbt_ token in ~/.config/workbench/tokens/<agent> or WORKBENCH_TOKEN_FILE (see docs/agents.md, Clients).'
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--as', dest='lane', help='act as this named lane of WORKBENCH_AGENT, using its claim cache')
    parser.add_argument('--show-claim-token', action='store_true', help='print claim tokens instead of hiding them')
    parser.add_argument('method',choices=['GET','POST','PATCH','DELETE'])
    parser.add_argument('path')
    parser.add_argument('json',nargs='?')
    args = parser.parse_args()
    try:
        if args.lane:
            act_as_lane(args.lane)
        raw = Path(args.json[1:]).read_text() if args.json and args.json.startswith('@') else args.json
        result = cached_request(args.method,args.path,json.loads(raw) if raw else None)
        print(json.dumps(result if args.show_claim_token else hide_tokens(result),indent=2))
        warning = unauthenticated_filing_warning(args.method, args.path, result)
        if warning:
            print(warning, file=sys.stderr)
    except (OSError,ValueError,RuntimeError,URLError) as error:
        print(str(error),file=sys.stderr)
        sys.exit(1)

if __name__=='__main__':
    main()
