"""Small stdio MCP adapter (2025-11-25 protocol); REST remains the source of truth."""
import json
import os
import socket
import sys
from pathlib import Path
from urllib.parse import quote, urlencode

from workbench.claim_cache import ClaimCache, cache_path_for
from workbench.client import request
from workbench.intake import GitHubCLI, process_intake
from workbench.mcp_tools import ROUTES, TOOLS
from workbench.tool_arguments import (
    RELOAD_HINT,
    ServerSchemaProbe,
    ToolCatalog,
    apply_argument_aliases,
    argument_problems,
    describe_argument_problems,
    unknown_tool_message,
)

AGENT_LOOP_PATH = Path(__file__).resolve().parent.parent / 'docs' / 'agent-loop.md'
AGENT_LOOP_MAX_BYTES = 64 * 1024


def route_request(spec: dict, data: dict) -> object:
    """Call a tool through its catalog route (see workbench/mcp_tools.py)."""
    args = dict(data)
    token = args.pop('claim_token',None)
    path = spec['path']
    if '{id}' in path:
        path = path.replace('{id}',quote(str(args.pop('id','')),safe=''))
    if spec['method']=='GET':
        return request('GET',path+(('?'+urlencode(args)) if args else ''))
    if token or 'claim_token' in spec:
        return request(spec['method'],path,args,token)
    return request(spec['method'],path,args)


def dispatch_tool(name: str, data: dict, spec: dict | None = None) -> object:
    spec = spec or ROUTES.get(name)
    if spec:
        return route_request(spec, data)
    args = dict(data)
    token = args.pop('claim_token',None)
    key = quote(str(args.pop('id','')),safe='')
    if name=='agent_loop':
        with AGENT_LOOP_PATH.open('rb') as source:
            content = source.read(AGENT_LOOP_MAX_BYTES + 1)
        if len(content) > AGENT_LOOP_MAX_BYTES:
            raise ValueError('Agent loop guidance exceeds the size limit')
        return content.decode('utf-8')
    if name=='process_intake':
        return process_intake(args,request,GitHubCLI())
    if name=='projects':
        return request('GET','/api/projects'+('' if args.get('detail') else '?compact=true'))
    if name=='save_project':
        update = args.pop('update',False)
        if not update:
            args['id']=key
        return request('PATCH' if update else 'POST','/api/projects'+('/'+key if update else ''),args)
    if name=='tasks':
        args['compact']='false' if args.get('compact') is False else 'true'
        return request('GET','/api/tasks?'+urlencode(args))
    if name=='search_content':
        if 'query' in args and 'q' not in args:
            args['q'] = args.pop('query')
        else:
            args.pop('query', None)
        if 'kind' in args and isinstance(args['kind'], list):
            args['kind'] = ','.join(str(k) for k in args['kind'])
        return request('GET','/api/search?'+urlencode(args))
    if name=='ready_queue':
        return request('GET','/api/tasks/ready-queue'+(('?'+urlencode(args)) if args else ''))
    if name=='project_context':
        sections=args.get('sections')
        return request(
            'GET',
            '/api/projects/'
            + key
            + '/context'
            + (('?' + urlencode({'sections': ','.join(sections)})) if sections is not None else ''),
        )
    if name=='publish_document':
        return request('POST','/api/documents/'+key+'/reviews',{**args,'action':'publish'},token)
    if name=='save_milestone':
        return request('PATCH' if key else 'POST','/api/milestones'+('/'+key if key else ''),args)
    if name=='diff_document':
        return request('GET','/api/documents/'+key+'/diff'+(('?'+urlencode(args)) if args else ''))
    if name=='save_document':
        return request('PATCH' if key else 'POST','/api/documents'+('/'+key if key else ''),args,token)
    if name=='submit_document':
        return request('POST','/api/documents/'+key+'/reviews',{**args,'action':'submit'},token)
    if name=='schedules':
        if key:
            return request('GET','/api/schedules/'+key)
        if 'enabled' in args and isinstance(args['enabled'],bool):
            args['enabled']='true' if args['enabled'] else 'false'
        return request('GET','/api/schedules'+(('?'+urlencode(args)) if args else ''))
    if name=='update_schedule':
        trigger = args.pop('trigger',False)
        if trigger:
            return request('POST','/api/schedules/'+key+'/trigger',args)
        return request('PATCH','/api/schedules/'+key,args)
    if name=='claim':
        return request('POST','/api/tasks/'+key+'/claim' if key else '/api/claim-next',args)
    if name=='next_task':
        return request('POST','/api/tasks/next',dict(data))
    if name=='wait_for_work':
        wait=int(args.get('timeout_s',60))
        return request('GET','/api/tasks/wait?'+urlencode(args),timeout=wait+15)
    raise ValueError(f'Tool {name} needs adapter code this MCP adapter does not have. ' + RELOAD_HINT)

CLAIM_CACHE = None


def inject_cached_token(data: dict, spec: dict | None) -> dict:
    """Fill claim_token from the adapter cache when the agent did not pass one and the route names its task."""
    key = (spec or {}).get('claim_token')
    if CLAIM_CACHE is None or not key or data.get('claim_token') or not data.get(key):
        return data
    token = CLAIM_CACHE.get(data[key])
    return {**data, 'claim_token': token} if token else data


def remember_claim_tokens(name: str, data: dict, result: object) -> None:
    """Keep the cache in step with claims this agent holds."""
    if CLAIM_CACHE is None or not isinstance(result, dict):
        return
    if name in ('claim','heartbeat') and result.get('claim_token') and result.get('id'):
        CLAIM_CACHE.remember(result['id'], result['claim_token'])
    elif name in ('release','transfer_claim') and data.get('id'):
        CLAIM_CACHE.forget(data['id'])
    elif name=='update_task' and result.get('id') and result.get('status')!='in_progress':
        CLAIM_CACHE.forget(result['id'])
    elif name=='next_task':
        completed = result.get('completed_task') or {}
        if completed.get('id'):
            CLAIM_CACHE.forget(completed['id'])
        upcoming = result.get('next_task') or {}
        if upcoming.get('claim_token') and upcoming.get('id'):
            CLAIM_CACHE.remember(upcoming['id'], upcoming['claim_token'])


STALE_TOKEN_CODES = frozenset({'not_claimed', 'token_mismatch'})
HTTP_CONFLICT_PREFIX = 'HTTP 409: '


def is_stale_token_error(error: Exception) -> bool:
    """True when the server says the claim token we sent belongs to no current claim."""
    message = str(error)
    if not message.startswith(HTTP_CONFLICT_PREFIX):
        return False
    try:
        body = json.loads(message[len(HTTP_CONFLICT_PREFIX):])
    except ValueError:
        return False
    return isinstance(body, dict) and body.get('code') in STALE_TOKEN_CODES


def call(name: str, data: dict, spec: dict | None = None) -> object:
    """Run a tool; spec is its catalog route (defaults to this adapter's own ROUTES)."""
    spec = spec or ROUTES.get(name)
    prepared = inject_cached_token(data, spec)
    token_was_injected = prepared is not data
    try:
        result = dispatch_tool(name, prepared, spec)
    except RuntimeError as error:
        if not (token_was_injected and is_stale_token_error(error)):
            raise
        # The cached token outlived its claim (lapsed or replaced). Drop it and retry
        # once exactly as the agent sent it, so unclaimed edits are not fenced by it.
        CLAIM_CACHE.forget(data[spec['claim_token']])
        prepared = data
        result = dispatch_tool(name, prepared, spec)
    remember_claim_tokens(name, prepared, result)
    return result


def default_agent_name() -> str:
    """Stable per-host identity; set WORKBENCH_AGENT per client (codex-<host>, antigravity-<host>) to keep clients
    distinct."""
    return f'mcp-{socket.gethostname()}'


def fetch_server_meta() -> object:
    return request('GET','/api/meta')


def fetch_tool_catalog() -> object:
    return request('GET','/api/mcp/tools')


SCHEMA_PROBE = ServerSchemaProbe(fetch_server_meta)
CATALOG = ToolCatalog(TOOLS, ROUTES, fetch_tool_catalog)


def call_tool(params: dict, probe: ServerSchemaProbe, catalog: ToolCatalog | None = None) -> dict:
    """Validate a tools/call request and run it. Unknown arguments pass through only when the server is newer than
    this adapter and its catalog could not be fetched."""
    catalog = catalog or ToolCatalog(TOOLS, ROUTES)
    name = params.get('name')
    if name != 'agent_loop':  # answered locally; must not trigger the version probe's HTTP request
        catalog.sync(probe)
    definition = catalog.definition(name)
    if not definition:
        raise ValueError(unknown_tool_message(name, probe))
    args = params.get('arguments',{})
    if not isinstance(args,dict):
        raise ValueError('arguments must be an object')
    schema = definition['inputSchema']
    args = apply_argument_aliases(name, schema, args)
    unknown, missing = argument_problems(schema, args)
    notes = []
    if unknown or missing:
        message = describe_argument_problems(name, schema, unknown, missing)
        if missing or not probe.adapter_is_stale():
            raise ValueError(message + (' ' + probe.stale_message() if probe.adapter_is_stale() else ''))
        notes.append(
            'Forwarded argument(s) this adapter does not know: ' + ', '.join(unknown) + '. ' + probe.stale_message()
        )
    # agent_loop is answered locally and must not trigger the version probe's HTTP request
    outdated = None if name == 'agent_loop' else probe.outdated_warning()
    if outdated:
        notes.append(json.dumps(outdated))
    try:
        value=call(name,args,catalog.routes.get(name))
        content=[{'type':'text','text':value if name=='agent_loop' else json.dumps(value)}]
        content.extend({'type':'text','text':note} for note in notes)
        return {'content':content,'isError':False}
    except (OSError,RuntimeError,ValueError) as error:
        content=[{'type':'text','text':str(error)}]
        content.extend({'type':'text','text':note} for note in notes)
        return {'content':content,'isError':True}


def main() -> None:
    global CLAIM_CACHE
    os.environ.setdefault('WORKBENCH_AGENT',default_agent_name())
    CLAIM_CACHE = ClaimCache(cache_path_for(os.environ['WORKBENCH_AGENT']))
    initialized = False
    ready = False
    listed_version = CATALOG.version
    for line in sys.stdin:
        identifier = None
        try:
            message = json.loads(line)
            if not isinstance(message,dict) or message.get('jsonrpc')!='2.0':
                raise ValueError('Invalid JSON-RPC request')
            if 'id' not in message:
                if message.get('method')=='notifications/initialized' and initialized:
                    ready = True
                continue
            identifier = message['id']
            method = message.get('method')
            params = message.get('params',{})
            if not isinstance(params,dict):
                raise ValueError('params must be an object')
            if method=='initialize':
                supported = ('2024-11-05','2025-03-26','2025-06-18','2025-11-25')
                version = params.get('protocolVersion')
                initialized = True
                ready = False
                result = {
                    'protocolVersion': version if version in supported else supported[-1],
                    'capabilities': {'tools': {'listChanged': True}},
                    'serverInfo': {'name': 'workbench', 'version': '1.0.0'},
                    'instructions': (
                        'At session start resolve projects and load project_context, then read relevant '
                        'memories/documents. Save durable project facts with save_document kind=memory and project_id. '
                        'Use Workbench for task tracking; do not create repo TODO/roadmap/session memory files. Group '
                        'larger outcomes with milestones and divide tickets with parent_id; children inherit milestone '
                        'membership. Dependencies express ordering and must not conflict with the parent completion '
                        'order. Then create detailed tickets with work_type planned, experimental, research or '
                        'proposal. Publish research/proposals as versioned documents and submit for human review. '
                        'Approval does not authorize implementation. Claim before coding. Read project instructions, '
                        'renew leases, and leave result evidence. Workbench coordinates tasks; it does not execute '
                        'code.'
                    ),
                }
            elif method=='ping':
                result={}
            elif not ready:
                raise ValueError('Initialize and send notifications/initialized first')
            elif method=='tools/list':
                CATALOG.sync(SCHEMA_PROBE)
                listed_version = CATALOG.version
                result={'tools':CATALOG.tools}
            elif method=='tools/call':
                result = call_tool(params, SCHEMA_PROBE, CATALOG)
            else:
                print(
                    json.dumps(
                        {'jsonrpc': '2.0', 'id': identifier, 'error': {'code': -32601, 'message': 'Method not found'}}
                    ),
                    flush=True,
                )
                continue
            print(json.dumps({'jsonrpc':'2.0','id':identifier,'result':result}),flush=True)
            if ready and CATALOG.version != listed_version:
                # BENCH-138: the server's newer catalog was adopted mid-session; ask the client to list tools again
                listed_version = CATALOG.version
                print(json.dumps({'jsonrpc':'2.0','method':'notifications/tools/list_changed'}),flush=True)
        except json.JSONDecodeError:
            print(json.dumps({'jsonrpc':'2.0','id':None,'error':{'code':-32700,'message':'Parse error'}}),flush=True)
        except (ValueError,TypeError,KeyError) as error:
            print(json.dumps({'jsonrpc':'2.0','id':identifier,'error':{'code':-32602,'message':str(error)}}),flush=True)

if __name__=='__main__':
    main()
