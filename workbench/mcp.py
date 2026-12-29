import http.client
import json
import logging
import os
import socket
import sys
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple
from urllib.parse import quote, urlencode

from workbench.argument_values import refuse_invalid_values
from workbench.claim_cache import ClaimCache, cache_path_for, hand_over, is_stale_token_error
from workbench.claim_keeper import ClaimKeeper
from workbench.client import request
from workbench.intake import GitHubCLI, process_intake
from workbench.mcp_calls import TOOL_NAME_LIMIT
from workbench.mcp_tools import LIST_TOOLS, MCP_LIST_LIMIT, ROUTES, TOOLS
from workbench.outcome_reports import OutcomeReporter
from workbench.tool_arguments import (
    RELOAD_HINT,
    ServerSchemaProbe,
    ToolCatalog,
    apply_argument_aliases,
    argument_problems,
    describe_argument_problems,
    unknown_tool_message,
)
from workbench.waiting import DEFAULT_WAIT_SECONDS, MAX_WAIT_SECONDS

LOG = logging.getLogger('workbench.mcp')
AGENT_LOOP_PATH = Path(__file__).resolve().parent.parent / 'docs' / 'agent-loop.md'
AGENT_LOOP_MAX_BYTES = 64 * 1024


BRIEF = {'view': 'brief'}
WIDENING_ARGUMENTS = ('comments', 'events', 'full')

def route_request(spec: dict, data: dict) -> object:
    args = {**spec.get('query', {}), **data}
    token = args.pop('claim_token',None)
    path = spec['path']
    if '{id}' in path:
        path = path.replace('{id}',quote(str(args.pop('id','')),safe=''))
    if spec['method']=='GET':
        return request('GET',path+(('?'+urlencode(args)) if args else ''))
    if token or 'claim_token' in spec:
        return request(spec['method'],path,args,token)
    return request(spec['method'],path,args)


class ToolCall(NamedTuple):
    args: dict
    key: str
    token: str | None
    data: dict


def tool_agent_loop(call: ToolCall) -> object:
    with AGENT_LOOP_PATH.open('rb') as source:
        content = source.read(AGENT_LOOP_MAX_BYTES + 1)
    if len(content) > AGENT_LOOP_MAX_BYTES:
        raise ValueError('Agent loop guidance exceeds the size limit')
    return content.decode('utf-8')


def tool_process_intake(call: ToolCall) -> object:
    return process_intake(call.args, request, GitHubCLI())


def tool_projects(call: ToolCall) -> object:
    return request('GET', '/api/projects' + ('' if call.args.get('detail') else '?compact=true'))


def tool_save_project(call: ToolCall) -> object:
    args = call.args
    updating = args.pop('update', False) is True
    if not updating:
        args['id'] = call.key
    return request('PATCH' if updating else 'POST', '/api/projects' + ('/' + call.key if updating else ''), args)


def tool_tasks(call: ToolCall) -> object:
    return request('GET', '/api/tasks?' + urlencode(call.args))


def tool_search_content(call: ToolCall) -> object:
    args = call.args
    if 'kind' in args and isinstance(args['kind'], list):
        args['kind'] = ','.join(str(k) for k in args['kind'])
    return request('GET', '/api/search?' + urlencode(args))


def tool_ready_queue(call: ToolCall) -> object:
    args = call.args
    return request('GET', '/api/tasks/ready-queue' + (('?' + urlencode(args)) if args else ''))


def tool_project_context(call: ToolCall) -> object:
    sections = call.args.get('sections')
    return request(
        'GET',
        '/api/projects/'
        + call.key
        + '/context'
        + (('?' + urlencode({'sections': ','.join(sections)})) if sections is not None else ''),
    )


def tool_publish_document(call: ToolCall) -> object:
    return request('POST', '/api/documents/' + call.key + '/reviews', {**call.args, 'action': 'publish'}, call.token)


def tool_save_milestone(call: ToolCall) -> object:
    key = call.key
    return request('PATCH' if key else 'POST', '/api/milestones' + ('/' + key if key else ''), call.args)


def tool_diff_document(call: ToolCall) -> object:
    args = call.args
    return request('GET', '/api/documents/' + call.key + '/diff' + (('?' + urlencode(args)) if args else ''))


def tool_save_document(call: ToolCall) -> object:
    key = call.key
    return request('PATCH' if key else 'POST', '/api/documents' + ('/' + key if key else ''), call.args, call.token)


def tool_submit_document(call: ToolCall) -> object:
    return request('POST', '/api/documents/' + call.key + '/reviews', {**call.args, 'action': 'submit'}, call.token)


def tool_schedules(call: ToolCall) -> object:
    args = call.args
    if call.key:
        return request('GET', '/api/schedules/' + call.key)
    if 'enabled' in args and isinstance(args['enabled'], bool):
        args['enabled'] = 'true' if args['enabled'] else 'false'
    return request('GET', '/api/schedules' + (('?' + urlencode(args)) if args else ''))


def tool_update_schedule(call: ToolCall) -> object:
    args = call.args
    trigger = args.pop('trigger', False)
    if trigger is True:
        return request('POST', '/api/schedules/' + call.key + '/trigger', args)
    return request('PATCH', '/api/schedules/' + call.key, args)


def tool_claim(call: ToolCall) -> object:
    key = call.key
    return request('POST', '/api/tasks/' + key + '/claim' if key else '/api/claim-next', {**call.args, **BRIEF})


def tool_next_task(call: ToolCall) -> object:
    return request('POST', '/api/tasks/next', {**call.data, **BRIEF})


def whole_seconds(value: object, name: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError(f'{name} must be a whole number of seconds') from error


def tool_wait_for_work(call: ToolCall) -> object:
    args = call.args
    asked = whole_seconds(args.get('timeout_s', DEFAULT_WAIT_SECONDS), 'timeout_s')
    wait = max(0, min(MAX_WAIT_SECONDS, asked))
    return request('GET', '/api/tasks/wait?' + urlencode(args), timeout=wait + 15)


LOCAL_TOOLS = {
    'agent_loop': tool_agent_loop,
    'process_intake': tool_process_intake,
    'projects': tool_projects,
    'save_project': tool_save_project,
    'tasks': tool_tasks,
    'search_content': tool_search_content,
    'ready_queue': tool_ready_queue,
    'project_context': tool_project_context,
    'publish_document': tool_publish_document,
    'save_milestone': tool_save_milestone,
    'diff_document': tool_diff_document,
    'save_document': tool_save_document,
    'submit_document': tool_submit_document,
    'schedules': tool_schedules,
    'update_schedule': tool_update_schedule,
    'claim': tool_claim,
    'next_task': tool_next_task,
    'wait_for_work': tool_wait_for_work,
}


def list_defaults(name: str, data: dict) -> dict:
    if name not in LIST_TOOLS or (name == 'schedules' and data.get('id')):
        return data
    compact = 'false' if data.get('compact') is False else 'true'
    return {**data, 'limit': data.get('limit', MCP_LIST_LIMIT), 'compact': compact}


def dispatch_tool(name: str, data: dict, spec: dict | None = None) -> object:
    data = list_defaults(name, data)
    spec = spec or ROUTES.get(name)
    if spec:
        return route_request(spec, data)
    args = dict(data)
    token = args.pop('claim_token', None)
    key = quote(str(args.pop('id', '')), safe='')
    handler = LOCAL_TOOLS.get(name)
    if handler is None:
        raise ValueError(f'Tool {name} needs adapter code this MCP adapter does not have. ' + RELOAD_HINT)
    return handler(ToolCall(args, key, token, data))


CLAIM_CACHE = None
CLAIM_KEEPER = None


DOCUMENT_TOOLS = ('save_document', 'submit_document', 'publish_document')


def document_task_id(name: str, data: dict) -> str:
    if name not in DOCUMENT_TOOLS:
        return ''
    if not data.get('id'):
        return str(data.get('task_id') or '')
    document = request('GET', '/api/documents/' + quote(str(data['id']), safe=''))
    return str(document.get('task_id') or '') if isinstance(document, dict) else ''


def claimed_task_id(name: str, data: dict, spec: dict | None) -> str:
    if CLAIM_CACHE is None or data.get('claim_token'):
        return ''
    if name == 'next_task':
        current = data.get('complete_current')
        return '' if not isinstance(current, dict) or current.get('claim_token') else str(current.get('id') or '')
    key = (spec or {}).get('claim_token')
    if key:
        return str(data.get(key) or '')
    return document_task_id(name, data)


def inject_cached_token(name: str, data: dict, task_id: str) -> dict:
    token = CLAIM_CACHE.get(task_id) if task_id else None
    if not token:
        return data
    if name == 'next_task':
        return {**data, 'complete_current': {**data['complete_current'], 'claim_token': token}}
    return {**data, 'claim_token': token}


def remember_claim_tokens(name: str, data: dict, result: object) -> None:
    if CLAIM_CACHE is None or not isinstance(result, dict):
        return
    if name in ('claim','heartbeat') and result.get('claim_token') and result.get('id'):
        CLAIM_CACHE.remember(result['id'], result['claim_token'])
    elif name in ('release','transfer_claim') and data.get('id'):
        CLAIM_CACHE.forget(data['id'])
        if name=='transfer_claim':
            hand_over(CLAIM_CACHE.path, str(data.get('to_owner') or ''), data['id'], result.get('claim_token'))
    elif name in ('update_task','submit_for_review','complete') and result.get('id') and (
            result.get('status')!='in_progress'
    ):
        CLAIM_CACHE.forget(result['id'])
    elif name=='next_task':
        completed = result.get('completed_task') or {}
        if completed.get('id'):
            CLAIM_CACHE.forget(completed['id'])
        upcoming = result.get('next_task') or {}
        if upcoming.get('claim_token') and upcoming.get('id'):
            CLAIM_CACHE.remember(upcoming['id'], upcoming['claim_token'])


def call(name: str, data: dict, spec: dict | None = None) -> object:
    spec = spec or ROUTES.get(name)
    if name == 'claim' and CLAIM_KEEPER is not None:
        CLAIM_KEEPER.refuse_hoarding(data.get('id'))
    task_id = claimed_task_id(name, data, spec)
    prepared = inject_cached_token(name, data, task_id)
    token_was_injected = prepared is not data
    try:
        result = dispatch_tool(name, prepared, spec)
    except RuntimeError as error:
        if not (token_was_injected and is_stale_token_error(error)):
            raise
        CLAIM_CACHE.forget(task_id)
        if CLAIM_KEEPER is not None:
            CLAIM_KEEPER.drop(task_id)
        prepared = data
        result = dispatch_tool(name, prepared, spec)
    remember_claim_tokens(name, prepared, result)
    if CLAIM_KEEPER is not None and isinstance(result, dict):
        CLAIM_KEEPER.note(name, prepared, result)
    return result


def default_agent_name() -> str:
    return f'mcp-{socket.gethostname()}'


def fetch_server_meta() -> object:
    return request('GET','/api/meta')


def fetch_tool_catalog() -> object:
    return request('GET','/api/mcp/tools')


SCHEMA_PROBE = ServerSchemaProbe(fetch_server_meta)
CATALOG = ToolCatalog(TOOLS, ROUTES, fetch_tool_catalog)


CUT_OFF_NOTE = ('The response was cut off, so the change may already have been saved. '
                'Read the ticket before you try again. ')


def call_tool(params: dict, probe: ServerSchemaProbe, catalog: ToolCatalog | None = None) -> dict:
    catalog = catalog or ToolCatalog(TOOLS, ROUTES)
    name = params.get('name')
    if name != 'agent_loop':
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
    refuse_invalid_values(definition, args, probe.adapter_is_stale())
    outdated = None if name == 'agent_loop' else probe.outdated_warning()
    if outdated:
        notes.append(json.dumps(outdated))
    try:
        value=call(name,args,catalog.routes.get(name))
        content=[{'type':'text','text':value if name=='agent_loop' else json.dumps(value)}]
        content.extend({'type':'text','text':note} for note in notes)
        return {'content':content,'isError':False}
    except http.client.HTTPException as error:
        content=[{'type':'text','text':CUT_OFF_NOTE+str(error)}]
        content.extend({'type':'text','text':note} for note in notes)
        return {'content':content,'isError':True}
    except (OSError,RuntimeError,ValueError) as error:
        content=[{'type':'text','text':str(error)}]
        content.extend({'type':'text','text':note} for note in notes)
        return {'content':content,'isError':True}


SUPPORTED_PROTOCOLS = ('2024-11-05', '2025-03-26', '2025-06-18', '2025-11-25')
SERVER_INSTRUCTIONS = (
    'At session start resolve projects and load project_context, then read relevant '
    'memories/documents. If project_context returns a page, read it first; before finishing, change a line '
    'of it (save_document with its id and version) only if your work made it wrong or added a lasting rule. '
    'Save durable project facts with save_document kind=memory and project_id. '
    'Use Workbench for task tracking; do not create repo TODO/roadmap/session memory files. Group '
    'larger outcomes with milestones and divide tickets with parent_id; children inherit milestone '
    'membership. Dependencies express ordering and must not conflict with the parent completion '
    'order. Then create detailed tickets with work_type planned, experimental, research or '
    'proposal. Save research and proposals as versioned documents and submit them. A document that asks Kevin to '
    'choose (money, security or access, anything public or a launch, product direction, or a standing approval) '
    'goes to review with a decision. Set routine true only for a research or proposal document that holds no such '
    'choice; it is then published without review. When unsure, leave routine unset so it goes to review. '
    'Approval does not authorize implementation. Claim before coding. Read project instructions, '
    'renew leases, and leave result evidence. Workbench coordinates tasks; it does not execute '
    'code.'
)


def emit(payload: dict) -> None:
    print(json.dumps(payload), flush=True)


def default_read_size(name: str, params: dict, result: dict) -> tuple[int, ...]:
    arguments = params.get('arguments') or {}
    if name != 'task' or result['isError'] or any(arguments.get(key) for key in WIDENING_ARGUMENTS):
        return ()
    return (len(result['content'][0]['text']),)


class Session:
    def __init__(self, report: Callable[..., None] | None = None) -> None:
        self.initialized = False
        self.ready = False
        self.listed_version = CATALOG.version
        self.report = report
        self.outcome: tuple | None = None

    def call_tool(self, params: dict) -> dict:
        name = str(params.get('name'))[:TOOL_NAME_LIMIT] or 'unnamed'
        self.outcome = (name, 'refused')
        result = call_tool(params, SCHEMA_PROBE, CATALOG)
        self.outcome = (name, 'error' if result['isError'] else 'ok', *default_read_size(name, params, result))
        return result

    def report_outcome(self) -> None:
        outcome, self.outcome = self.outcome, None
        if outcome is not None and self.report is not None:
            self.report(*outcome)

    def notify(self, message: dict) -> None:
        if message.get('method') == 'notifications/initialized' and self.initialized:
            self.ready = True

    def initialize(self, params: dict) -> dict:
        version = params.get('protocolVersion')
        self.initialized = True
        self.ready = False
        return {
            'protocolVersion': version if version in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[-1],
            'capabilities': {'tools': {'listChanged': True}},
            'serverInfo': {'name': 'workbench', 'version': '1.0.0'},
            'instructions': SERVER_INSTRUCTIONS,
        }

    def result_for(self, method: object, params: dict) -> dict | None:
        if method == 'initialize':
            return self.initialize(params)
        if method == 'ping':
            return {}
        if not self.ready:
            raise ValueError('Initialize and send notifications/initialized first')
        if method == 'tools/list':
            CATALOG.sync(SCHEMA_PROBE)
            self.listed_version = CATALOG.version
            return {'tools': CATALOG.tools}
        if method == 'tools/call':
            return self.call_tool(params)
        return None

    def handle_message(self, message: dict) -> None:
        if 'id' not in message:
            self.notify(message)
            return
        identifier = message['id']
        params = message.get('params', {})
        if not isinstance(params, dict):
            raise ValueError('params must be an object')
        result = self.result_for(message.get('method'), params)
        if result is None:
            emit({'jsonrpc': '2.0', 'id': identifier, 'error': {'code': -32601, 'message': 'Method not found'}})
            return
        emit({'jsonrpc': '2.0', 'id': identifier, 'result': result})
        if self.ready and CATALOG.version != self.listed_version:
            self.listed_version = CATALOG.version
            emit({'jsonrpc': '2.0', 'method': 'notifications/tools/list_changed'})

    def handle_line(self, line: str) -> None:
        identifier = None
        try:
            message = json.loads(line)
            if not isinstance(message, dict) or message.get('jsonrpc') != '2.0':
                raise ValueError('Invalid JSON-RPC request')
            identifier = message.get('id')
            self.handle_message(message)
        except json.JSONDecodeError:
            emit({'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'Parse error'}})
        except (ValueError, TypeError, KeyError) as error:
            emit({'jsonrpc': '2.0', 'id': identifier, 'error': {'code': -32602, 'message': str(error)}})
        finally:
            self.report_outcome()


def log_report_crash(report: Future) -> None:
    crash = report.exception()
    if crash is not None:
        LOG.error('MCP call outcome report crashed: %s: %s', type(crash).__name__, crash)


def main() -> None:
    global CLAIM_CACHE, CLAIM_KEEPER
    os.environ.setdefault('WORKBENCH_AGENT', default_agent_name())
    CLAIM_CACHE = ClaimCache(cache_path_for(os.environ['WORKBENCH_AGENT']))
    CLAIM_KEEPER = ClaimKeeper(request)
    stop = threading.Event()
    threading.Thread(target=CLAIM_KEEPER.run, args=(stop,), daemon=True).start()
    reporter = OutcomeReporter(CLAIM_CACHE.path.with_suffix('.outcomes'), request)
    with ThreadPoolExecutor(max_workers=1) as outbox:
        session = Session(lambda *outcome: outbox.submit(reporter.report, *outcome).add_done_callback(log_report_crash))
        for line in sys.stdin:
            session.handle_line(line)
        stop.set()


if __name__=='__main__':
    main()
