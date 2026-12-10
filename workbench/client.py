"""Portable JSON CLI: python3 -m workbench.client METHOD /api/path [JSON or @file]."""
import argparse
import http.client
import ipaddress
import json
import os
import socket
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener, urlopen

from workbench.local import dispatch

DEFAULT_TIMEOUT_SECONDS=30
TOKEN_PREFIX='wbt_'
DEFAULT_TOKEN_DIRECTORY=Path('~/.config/workbench/tokens')

def agent_name() -> str:
    return os.getenv('WORKBENCH_AGENT','agent-'+os.uname().nodename)

def token_file_candidates(agent: str) -> list[Path]:
    """WORKBENCH_TOKEN_FILE first, then ~/.config/workbench/tokens/<agent>."""
    candidates=[]
    if os.getenv('WORKBENCH_TOKEN_FILE'):
        candidates.append(Path(os.environ['WORKBENCH_TOKEN_FILE']).expanduser())
    candidates.append(DEFAULT_TOKEN_DIRECTORY.expanduser()/agent)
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
        return dispatch(
            Path(os.environ['WORKBENCH_DB']).expanduser(),
            method,
            path,
            data,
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

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('method',choices=['GET','POST','PATCH','DELETE'])
    parser.add_argument('path')
    parser.add_argument('json',nargs='?')
    args = parser.parse_args()
    try:
        raw = Path(args.json[1:]).read_text() if args.json and args.json.startswith('@') else args.json
        result = request(args.method,args.path,json.loads(raw) if raw else None)
        print(json.dumps(result,indent=2))
    except (OSError,ValueError,RuntimeError,URLError) as error:
        print(str(error),file=sys.stderr)
        sys.exit(1)

if __name__=='__main__':
    main()
