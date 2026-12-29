import hmac
import os
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import wraps
from urllib.parse import quote

from workbench import redispatches
from workbench.artifacts import picture_type
from workbench.auth import AuthStore
from workbench.boardroom import AskResolution
from workbench.contract import contract_document
from workbench.documents import DOCUMENT_STATES, KINDS, without_revision_text
from workbench.errors import Problem, page_numbers, require, unencodable_text
from workbench.filters import is_truthy
from workbench.heartbeats import grace_of
from workbench.list_views import (
    DEFAULT_EVENT_LIMIT,
    MAX_EVENT_LIMIT,
    actions_page,
    compact_ready_queue,
    compact_view,
    events_page,
)
from workbench.mcp_tools import catalog as mcp_catalog
from workbench.okr_collector import health as okr_collector_health
from workbench.okr_live import LIVE_METRICS, all_live_rows, live_rows
from workbench.okr_summary import OKR_SPECS, build_summary
from workbench.restarts import days_of
from workbench.schema_version import MCP_SCHEMA_VERSION
from workbench.spend import SPEND_REPORTER
from workbench.statuses import STATES
from workbench.store import CANCELLATION_RESOLUTIONS, CLAIM_AUTHENTICATED, SETTLE_OPEN_QUESTION
from workbench.ticket_brief import ReadOptions
from workbench.usage_rows import BODY_LIMIT as USAGE_BODY_LIMIT
from workbench.waiting import wait_for_work
from workbench.work_types import WORK_TYPES

JSON = 'application/json'
ARTIFACT_BODY_BYTES = 15 * 1024 * 1024
DEFAULT_LIST_LIMIT = 100
MAX_SQLITE_INTEGER = 2**63 - 1
ROW_NUMBER_FIELDS = ('limit', 'offset', 'before', 'after')
MAX_LIST_LIMIT = 500
CLAIM_ACTIONS = ('claim', 'heartbeat', 'release', 'transfer')

API_INDEX = {
    'documentation': 'See README.md and docs/agents.md in the Workbench repository',
    'endpoints': [
        'GET /api/mcp/tools (MCP tool catalog for adapters older than the server)',
        'POST /api/mcp/calls {tool, outcome: ok|error|refused} (one MCP tools/call outcome, sent by the adapter; '
        '{reports: [{report_id, day, tool, outcome, calls}]} delivers counts kept during an outage)',
        'GET/POST /api/milestones',
        'GET/PATCH /api/milestones/{id}',
        'GET/POST /api/schedules',
        'GET/PATCH /api/schedules/{id}',
        'POST /api/schedules/{id}/trigger',
        'POST /api/preflight {runner?, checked_at?, ttl_seconds?, next_check_seconds?, results: [{task_id, '
        'task_version, outcome: executable|refused|unsupported, reasons?: [{code, owner?, message?}]}]}',
        'POST /api/preflight/invalidate {cause: permission|infrastructure|scope|dependency, '
        'project_id | task_ids | all: true}',
        'GET /api/heartbeats?grace_seconds=300 (schedule runs and job heartbeats; late lists missed runs)',
        'POST /api/heartbeats {name, next_due_at | every_seconds, detail?} (a job reports a finished run)',
        'GET/POST /api/projects (GET ?compact=true: id, name, active_tasks)',
        'PATCH /api/projects/{id}',
        'GET/POST /api/tasks (GET ?view=list: short web list rows; ?compact=true: summaries)',
        'POST /api/tasks/batch',
        'GET/PATCH /api/tasks/{id}',
        'POST /api/claim-next',
        'POST /api/tasks/next',
        'POST /api/tasks/{id}/claim',
        'POST /api/tasks/{id}/submit {version, result, review_reason?, reason?} (review; auto-done when verified)',
        'POST /api/tasks/{id}/complete {version, result?, retroactive_reason?} (status done)',
        'GET /api/tasks/interrupted',
        'GET /api/tasks/probably-finished?project_id=... (open tickets whose work looks finished; read-only)',
        'GET /api/tasks/wait?project_id=...&timeout_s=60',
        'GET /api/tasks/ready-queue?project_id=...&milestone_id=...&work_type=...',
        'POST /api/tasks/{id}/heartbeat',
        'POST /api/tasks/{id}/checkpoint',
        'POST /api/tasks/{id}/release',
        'POST /api/tasks/{id}/transfer',
        'POST /api/tasks/{id}/comments',
        'POST /api/tasks/{id}/dispatches',
        'POST /api/tasks/{id}/delivery',
        'POST /api/slates',
        'GET /api/audit?before=0&project_id=...&event_type=dispatch',
        'GET /api/reviews?project_id=... (oldest first; review_load warns past 5 tasks in review)',
        'GET /api/your-actions?project_id=... (blocked tasks waiting on the user, with user_action steps)',
        'POST /api/tasks/{id}/user-action-done (signed-in human)',
        'GET /api/review-count',
        'GET /api/change-marker',
        'POST /api/tasks/{id}/review',
        'GET /api/task-counts?project_id=...&q=...&work_type=...&milestone_id=...',
        'GET /api/stats?project_id=...',
        'GET /api/okr/test-restrictions (agent blocks attributed to test policy, seven UTC days)',
        'GET /api/okr/auth-coverage (daily authenticated vs unauthenticated API request counts, coverage_pct)',
        'GET /api/okr/history?metric=... (daily platform OKR values)',
        'GET /api/okr/restarts?days=30 (restart to first health check or first job; mean recovery seconds)',
        'GET /api/okr/agent-completion?days=30 (daily clean agent completion rate: no retry, no manual fix; rule)',
        'GET /api/okr/idea-to-live (weekly median hours from ticket creation to live release, Bullpen work, 4 weeks)',
        'GET /api/okr/waiting-on-kevin (weekly mean hours each shipped change was blocked on Kevin, 4 weeks)',
        'GET /api/okr/asks-of-kevin (daily count of what the system asked Kevin, by source and by category, 30 days)',
        'GET /api/okr/rework (weekly share of shipped changes reopened for rework after their first done, 4 weeks)',
        'GET /api/okr/claude-usage (weekly mean estimated Claude usage in USD per shipped change, 4 weeks)',
        'GET /api/okr/spend (equivalent list-price AI spend per Toronto day, week and month, and what was paid)',
        'POST /api/okr/spend-usage {rows:[{day,source,model,tokens...}], counters?} (daily totals from the Mac)',
        'POST /api/okr/tool-times {weeks:[{week,calls,sleep_checked,kinds}]} (weekly tool call times from the Mac)',
        'POST /api/okr/restarts {service, started_at, start_event, ready_at?, end_event?} (a service restart)',
        'POST /api/okr/history {rows:[{day,metric,value,detail}]} (daily platform OKR values)',
        'GET /api/upcoming?kind=...&from=2027-01-01&to=2027-01-31 (dates coming up, overdue first, then earliest)',
        'POST /api/follow-ups {key,project_id,title,due,source,done}',
        'POST /api/incidents {project_id,happened_at,broke,cause,prevention,id,version}',
        'GET /api/roadmap?tz=<minutes east of UTC> (open milestones by due date, with forecasts)',
        (
            'GET /api/dashboard?project_id=...&tz=<minutes east of UTC>&unit=complexity|usage|count '
            '(homepage chart aggregates)'
        ),
        (
            'GET /api/search?q=...&project_id=...&kind=comments|documents|memory|tasks|all '
            '(memory: only documents whose kind is memory)'
        ),
        'GET /api/projects/{id}/context',
        'GET/POST /api/artifacts',
        'GET /api/artifacts/{id}/download',
        'GET /api/artifacts/{id}/view (png, jpeg, webp or gif inline; anything else downloads)',
        'GET/POST /api/documents',
        'GET/PATCH /api/documents/{id}',
        'GET /api/documents/{id}/diff?from_revision=&to_revision=',
        'POST /api/documents/{id}/reviews',
        'GET /api/events?after=0&project_id=...&limit=100&compact=true (more=true means another page)',
        'GET /api/export',
    ],
    'auth': [
        'GET /api/auth/info (mode, authenticated_since cutover)',
        'POST /api/auth/login',
        'POST /api/auth/logout',
        'GET /api/auth/session',
        'GET /api/auth/tokens (session, claude-mac, codex-mac: all; other tokens: own rows)',
        'POST /api/auth/tokens (signed-in human)',
        'POST /api/auth/sign-out-everywhere (signed-in human)',
        'POST /api/auth/tokens/{id}/revoke (signed-in human)',
    ],
    'headers': {
        'Authorization': 'Bearer wbt_... agent token; the actor comes from the token',
        'X-Agent': 'agent name within the token scope',
        'X-Claim-Token': 'required for writes to claimed tasks',
    },
    'concurrency': 'PATCH requires version; claim-next is atomic; claim tokens are returned only to the claimant',
}


@dataclass
class Response:
    status: int
    data: object
    content_type: str = JSON
    headers: dict | None = None


@dataclass
class RouteContext:
    store: object
    actor: str
    query: dict
    read_body: Callable[..., dict]
    has_body: Callable[[], bool]
    token: str = ''
    bearer_id: str = ''
    bearer_agent: str = ''
    authenticated: bool = False
    verified_agent: str | None = None
    capabilities: tuple | None = None
    human_session: bool = False
    auth_mode: str = 'off'
    params: dict = field(default_factory=dict)

    def body(self, maximum: int | None = None) -> dict:
        data = self.read_body() if maximum is None else self.read_body(maximum)
        broken = unencodable_text(data, '')
        require(not broken, f'{broken} must be valid Unicode text')
        return data


WARMED_REPORTS: list = []


@dataclass(frozen=True)
class Route:
    method: str
    pattern: tuple
    handler: Callable[[RouteContext], Response]
    server_only: bool = False
    capability: str | None = None

    def match(self, method: str, parts: Sequence[str]) -> dict | None:
        if method != self.method or len(parts) != len(self.pattern):
            return None
        params = {}
        for segment, part in zip(self.pattern, parts, strict=True):
            if segment.startswith('{'):
                params[segment[1:-1]] = part
            elif segment != part:
                return None
        return params

    def literal_count(self) -> int:
        return sum(1 for segment in self.pattern if not segment.startswith('{'))


def ok(data: object) -> Response:
    return Response(200, data)


def created(data: object) -> Response:
    return Response(201, data)


def api_meta(c: RouteContext) -> Response:
    return ok(
        {
            'name': 'Workbench',
            'version': 1,
            'mcp_schema_version': MCP_SCHEMA_VERSION,
            'states': list(STATES),
            'cancellation_resolutions': list(CANCELLATION_RESOLUTIONS),
            'docs': '/api',
            'milestone_states': ['planned', 'active', 'done', 'cancelled'],
            'task_hierarchy': True,
            'task_model_selection': True,
            'dispatch_phases': ['planning', 'implementation'],
            'work_types': WORK_TYPES,
            'document_kinds': list(KINDS),
            'document_states': list(DOCUMENT_STATES),
            'claim_lease_seconds': 1800,
            'auth_mode': c.auth_mode,
            'contract': contract_document(),
        }
    )


def mcp_tools(c: RouteContext) -> Response:
    return ok(mcp_catalog())


def api_index(c: RouteContext) -> Response:
    return ok(API_INDEX)


def list_projects(c: RouteContext) -> Response:
    return ok({'items': c.store.projects(compact=is_truthy(c.query.get('compact')))})


def create_project(c: RouteContext) -> Response:
    return created(c.store.save_project(c.body(), c.actor, exists=False))


def update_project(c: RouteContext) -> Response:
    return ok(c.store.save_project(c.body(), c.actor, c.params['id'], exists=True))


def project_context(c: RouteContext) -> Response:
    sections = c.query.get('sections')
    return ok(c.store.project_context(c.params['id'], sections.split(',') if sections is not None else None))


def list_artifacts(c: RouteContext) -> Response:
    return ok(compact_view(c.query, {'items': c.store.list_artifacts(c.query)}, 'artifacts'))


def save_artifact(c: RouteContext) -> Response:
    return created(c.store.save_artifact(c.body(ARTIFACT_BODY_BYTES), c.actor, c.token))


def artifact_detail(c: RouteContext) -> Response:
    return ok(c.store.artifact_detail(c.params['id']))


def download_artifact(c: RouteContext) -> Response:
    item = c.store.artifact_detail(c.params['id'], True)
    disposition = "attachment; filename*=UTF-8''" + quote(item['filename'], safe='')
    return Response(200, item['content'], 'application/octet-stream', {'Content-Disposition': disposition})


def view_artifact(c: RouteContext) -> Response:
    item = c.store.artifact_detail(c.params['id'], True)
    mime = picture_type(item['content'])
    if mime is None:
        return download_artifact(c)
    disposition = "inline; filename*=UTF-8''" + quote(item['filename'], safe='')
    return Response(
        200,
        item['content'],
        mime,
        {'Content-Disposition': disposition, 'Cache-Control': 'private, max-age=86400'},
    )


def list_milestones(c: RouteContext) -> Response:
    return ok(compact_view(c.query, {'items': c.store.milestones(c.query)}, 'milestones'))


def create_milestone(c: RouteContext) -> Response:
    return created(c.store.save_milestone(c.body(), c.actor, human=c.human_session))


def milestone_detail(c: RouteContext) -> Response:
    return ok(c.store.milestone_detail(c.params['id'], c.query))


def update_milestone(c: RouteContext) -> Response:
    return ok(c.store.save_milestone(c.body(), c.actor, c.params['id'], c.human_session))


def list_schedules(c: RouteContext) -> Response:
    return ok(compact_view(c.query, {'items': c.store.list_schedules(c.query)}, 'schedules'))


def create_schedule(c: RouteContext) -> Response:
    return created(c.store.create_schedule(c.body(), c.actor))


def schedule_detail(c: RouteContext) -> Response:
    return ok(c.store.get_schedule(c.params['id']))


def update_schedule(c: RouteContext) -> Response:
    return ok(c.store.update_schedule(c.params['id'], c.body(), c.actor))


def trigger_schedule(c: RouteContext) -> Response:
    payload = c.body() if c.has_body() else {}
    changes = {k: v for k, v in payload.items() if k != 'now'}
    return created(c.store.trigger_schedule(c.params['id'], c.actor, now=payload.get('now'), changes=changes))


def record_preflight(c: RouteContext) -> Response:
    return ok(c.store.record_preflight(c.body(), c.actor))


def invalidate_preflight(c: RouteContext) -> Response:
    return ok(c.store.invalidate_preflight(c.body()))


def list_heartbeats(c: RouteContext) -> Response:
    return ok(c.store.heartbeats(grace_of(c.query)))


def record_heartbeat(c: RouteContext) -> Response:
    return ok(c.store.record_heartbeat(c.body(), c.actor))


def review_count(c: RouteContext) -> Response:
    return ok({'count': c.store.review_count()})


def change_marker(c: RouteContext) -> Response:
    return ok({'marker': c.store.change_marker()})


def review_queue(c: RouteContext) -> Response:
    return ok(
        {
            **c.store.review_page(c.query),
            'recently_auto_done': c.store.recently_auto_done(c.query.get('project_id')),
            'review_load': c.store.review_load(),
        }
    )


def your_actions(c: RouteContext) -> Response:
    return ok(actions_page(c.query, c.store.your_actions(c.query)))


def probably_finished(c: RouteContext) -> Response:
    return ok(c.store.probably_finished(c.query))


def stuck_chains(c: RouteContext) -> Response:
    return ok(c.store.stuck_chains(c.query))


def complete_user_action(c: RouteContext) -> Response:
    return ok(c.store.complete_user_action(c.params['id'], c.body(), c.actor, human=c.human_session))


def task_counts(c: RouteContext) -> Response:
    return ok({'counts': c.store.status_counts(c.query)})


def stats(c: RouteContext) -> Response:
    return ok(c.store.stats(c.query))


def write_okr_history(c: RouteContext) -> Response:
    return created({'written': c.store.write_okr_history(c.body())})


def record_mcp_call(c: RouteContext) -> Response:
    return created(c.store.record_mcp_call(c.body(), c.actor))


def cached_report(handler: Callable[[RouteContext], Response]) -> Callable[[RouteContext], Response]:
    @wraps(handler)
    def answer(c: RouteContext) -> Response:
        if c.query:
            return handler(c)
        return c.store.report_cache.get(handler.__name__, lambda: handler(c))

    WARMED_REPORTS.append(handler)
    return answer


def cached_live_rows(store: object) -> list[dict]:
    return store.report_cache.get('live_rows', lambda: all_live_rows(store))


def warm_reports(store: object) -> None:
    context = RouteContext(store, actor='', query={}, read_body=dict, has_body=lambda: False)
    builds = {handler.__name__: lambda report=handler: report(context) for handler in WARMED_REPORTS}
    store.report_cache.warm({'live_rows': lambda: all_live_rows(store), **builds})


def read_okr_history(c: RouteContext) -> Response:
    metric = c.query.get('metric')
    return ok(live_rows(c.store, metric) if metric in LIVE_METRICS else c.store.read_okr_history(metric))


def okr_summary(c: RouteContext) -> Response:
    rows = c.store.read_okr_history(None) + cached_live_rows(c.store)
    now = time.time()
    return ok({'okrs': build_summary(OKR_SPECS, rows, now), 'collector': okr_collector_health(rows, now)})


@cached_report
def agent_completion(c: RouteContext) -> Response:
    return ok(c.store.agent_completion(days_of(c.query)))


@cached_report
def idea_to_live(c: RouteContext) -> Response:
    return ok(c.store.idea_to_live())


@cached_report
def asks_of_kevin(c: RouteContext) -> Response:
    return ok(c.store.asks_of_kevin())


@cached_report
def waiting_on_kevin(c: RouteContext) -> Response:
    return ok(c.store.waiting_on_kevin())


@cached_report
def rework_rate(c: RouteContext) -> Response:
    return ok(c.store.rework_rate())


@cached_report
def claude_usage(c: RouteContext) -> Response:
    return ok(c.store.claude_usage())


def read_spend(c: RouteContext) -> Response:
    require(c.authenticated, 'Send an agent token or sign in to read spend', 401)
    return ok(c.store.spend())


def write_spend_usage(c: RouteContext) -> Response:
    require(c.authenticated, 'Spend usage needs an agent token', 401)
    reporter = not c.human_session and c.verified_agent == c.actor == SPEND_REPORTER
    require(reporter, f'Only {SPEND_REPORTER} reports spend usage', 403)
    return created({'rows': c.store.record_spend_rows(c.body())})


def write_tool_times(c: RouteContext) -> Response:
    require(c.authenticated, 'Tool times need an agent token', 401)
    reporter = not c.human_session and c.verified_agent == c.actor == SPEND_REPORTER
    require(reporter, f'Only {SPEND_REPORTER} reports tool times', 403)
    return created({'weeks': c.store.record_tool_weeks(c.body())})


@cached_report
def read_restarts(c: RouteContext) -> Response:
    return ok(c.store.restarts(days_of(c.query)))


def record_restart(c: RouteContext) -> Response:
    return created(c.store.record_restart(c.body(), c.actor))


@cached_report
def redispatch_report(c: RouteContext) -> Response:
    with c.store.connect() as db:
        return ok(redispatches.report(db))


@cached_report
def test_restrictions(c: RouteContext) -> Response:
    return ok(c.store.test_restriction_report())


@cached_report
def auth_coverage(c: RouteContext) -> Response:
    return ok(AuthStore(c.store).auth_coverage_daily())


def dashboard(c: RouteContext) -> Response:
    return ok(c.store.dashboard(c.query))


def roadmap(c: RouteContext) -> Response:
    return ok(c.store.roadmap(c.query))


def upcoming(c: RouteContext) -> Response:
    return ok(c.store.upcoming(c.query))


def save_follow_up(c: RouteContext) -> Response:
    return ok(c.store.save_follow_up(c.body(), c.actor))


def save_incident(c: RouteContext) -> Response:
    return ok(c.store.save_incident(c.body(), c.actor))


def search(c: RouteContext) -> Response:
    return ok(compact_view(c.query, c.store.search_content(c.query), 'search'))


def list_tasks(c: RouteContext) -> Response:
    page = c.store.listing_page(c.query)
    items = page['items']
    limit, offset = page_numbers(c.query, DEFAULT_LIST_LIMIT, MAX_LIST_LIMIT)
    next_offset = offset + len(items) if offset + len(items) < page['total'] else None
    return ok({'items': items, 'limit': limit, 'offset': offset, 'total': page['total'], 'next_offset': next_offset})


def create_task(c: RouteContext) -> Response:
    return created(c.store.create_task(c.body(), c.actor, c.token, authenticated=c.authenticated))


def batch_create_tasks(c: RouteContext) -> Response:
    return created(c.store.batch_create_tasks(c.body(), c.actor, c.token, authenticated=c.authenticated))


def claim_body(c: RouteContext) -> dict:
    return {**c.body(), CLAIM_AUTHENTICATED: c.authenticated}


def claim_next(c: RouteContext) -> Response:
    return ok(c.store.claim(claim_body(c), c.actor))


def next_task(c: RouteContext) -> Response:
    return ok(c.store.next_task(claim_body(c), c.actor))


def wait_for_tasks(c: RouteContext) -> Response:
    return ok(wait_for_work(c.store, c.query))


def ready_queue(c: RouteContext) -> Response:
    return ok(compact_ready_queue(c.query, c.store.ready_queue(c.query)))


def interrupted_tasks(c: RouteContext) -> Response:
    return ok(compact_view(c.query, c.store.interrupted_tasks(c.query), 'interrupted'))


def task_detail(c: RouteContext) -> Response:
    if c.query.get('view') == 'brief':
        options = ReadOptions(
            c.query.get('comments') or 'recent', c.query.get('events') or '', is_truthy(c.query.get('full')),
        )
        return ok(c.store.brief(c.params['id'], options))
    return ok(c.store.detail(c.params['id'], c.query.get('events') or 'summary'))


def update_task(c: RouteContext) -> Response:
    body = {**c.body(), SETTLE_OPEN_QUESTION: c.human_session}
    return ok(c.store.update_task(c.params['id'], body, c.actor, c.token, authenticated=c.authenticated))


def transition_task(status: str) -> Callable[[RouteContext], Response]:
    def handler(c: RouteContext) -> Response:
        body = {**c.body(), 'status': status, SETTLE_OPEN_QUESTION: c.human_session}
        return ok(c.store.update_task(c.params['id'], body, c.actor, c.token, authenticated=c.authenticated))
    handler.__name__ = f'{status}_transition'
    return handler


def validate_proof(c: RouteContext) -> Response:
    return ok(c.store.validate_proof(c.params['id'], c.body()))


def record_agent_run(c: RouteContext) -> Response:
    return created(c.store.record_run(c.body(), c.actor))


def record_usage_row(c: RouteContext) -> Response:
    require(c.authenticated, 'Usage rows need an agent token', 401)
    require(not c.human_session, 'Usage rows are reported by agents, not by a signed-in person', 403)
    status, row = c.store.record_usage_row(c.body(USAGE_BODY_LIMIT), c.actor)
    return Response(status, row)


def usage_rows(c: RouteContext) -> Response:
    require(c.authenticated, 'Send an agent token or sign in to read usage rows', 401)
    return ok(c.store.usage_report(None if c.human_session else c.actor, c.query))


def daily_usage(c: RouteContext) -> Response:
    require(c.authenticated, 'Send an agent token or sign in to read usage rows', 401)
    return ok(c.store.daily_usage(None if c.human_session else c.actor, c.query))


def read_usage_caps(c: RouteContext) -> Response:
    require(c.authenticated, 'Send an agent token or sign in to read usage caps', 401)
    return ok(c.store.usage_caps())


def write_usage_cap(c: RouteContext) -> Response:
    require(c.authenticated, 'Usage caps need a sign-in or an agent token', 401)
    recorder = c.human_session or c.verified_agent == c.actor == SPEND_REPORTER
    require(recorder, f'Only Kevin, or {SPEND_REPORTER} recording his number, sets a usage cap', 403)
    return ok(c.store.set_usage_cap(c.body(), c.actor))


def agent_run_summary(c: RouteContext) -> Response:
    require(c.human_session, 'Only Kevin can read run metrics', 403)
    return ok({'items': c.store.run_summary()})


def record_boardroom_record(c: RouteContext) -> Response:
    body = c.body()
    return created(c.store.create_boardroom_record(
        body.get('kind'), body.get('subject_key'), body.get('body'), c.actor,
    ))


def close_boardroom_thread(c: RouteContext) -> Response:
    body = c.body()
    memory_diff = body.get('memory_diff', [])
    no_changes = body.get('no_changes', False)
    return created(c.store.close_thread(c.params['id'], memory_diff, no_changes, c.actor))


def open_boardroom_thread(c: RouteContext) -> Response:
    body = c.body()
    return created(c.store.open_thread(body.get('thread'), body.get('title'), c.actor))


def post_to_boardroom_thread(c: RouteContext) -> Response:
    return created(c.store.post_to_thread(c.params['id'], c.body(), c.actor))


def read_boardroom_thread(c: RouteContext) -> Response:
    synced = c.capabilities is not None and 'boardroom_sync' in c.capabilities
    require(c.human_session or synced, 'Only Kevin or the Boardroom sync token can read a thread', 403)
    return ok(c.store.read_thread(c.params['id']))


def sync_changes(c: RouteContext) -> Response:
    synced = c.capabilities is not None and 'boardroom_sync' in c.capabilities
    require(c.human_session or synced, 'Only Kevin or the Boardroom sync token can read the change feed', 403)
    return ok(c.store.sync_changes(c.query.get('cursor'), c.query.get('limit')))


def boardroom_summary(c: RouteContext) -> Response:
    return ok(c.store.boardroom_summary(human=c.human_session))


def list_open_asks(c: RouteContext) -> Response:
    return ok({'items': c.store.list_open_asks(
        human=c.human_session or can_approve_asks(c), seen_by_kevin=c.human_session,
    )})


def can_approve_asks(c: RouteContext) -> bool:
    return c.capabilities is not None and 'boardroom_approve' in c.capabilities


KEVIN_TELEGRAM_ENV = 'WORKBENCH_KEVIN_TELEGRAM_ID'


def telegram_user_of(body: dict) -> str | None:
    value = body.get('telegram_user_id')
    is_digits = isinstance(value, str) and value.isascii() and value.isdigit()
    require(value is None or is_digits, 'telegram_user_id must be digits', 400)
    return value


def is_kevin_telegram(telegram_user_id: str) -> bool:
    configured = os.environ.get(KEVIN_TELEGRAM_ENV, '').strip()
    return configured != '' and hmac.compare_digest(configured, telegram_user_id)


def resolve_ask(c: RouteContext) -> Response:
    body = c.body()
    request = AskResolution(
        c.params['id'], body.get('version'), body.get('outcome'), c.actor, reported_approver_of(body),
    )
    if c.human_session:
        return ok(c.store.resolve_request(request, human=True))
    if c.store.ask_is_question(request.ask_id):
        require(
            c.capabilities is not None and 'boardroom_approve' in c.capabilities
            and 'question_confirm' not in c.capabilities,
            'Answering a question needs a token granted boardroom_approve and not question_confirm', 403,
        )
    telegram_user_id = telegram_user_of(body) if can_approve_asks(c) else None
    approvable = telegram_user_id is not None and is_kevin_telegram(telegram_user_id)
    if not approvable:
        return ok(c.store.resolve_request(request, human=False))
    return ok(c.store.approve_ask_from_telegram(request, telegram_user_id))


def record_decision(c: RouteContext) -> Response:
    body = c.body()
    telegram_user_id = telegram_user_of(body) if can_approve_asks(c) else None
    approvable = telegram_user_id is not None and is_kevin_telegram(telegram_user_id)
    require(c.human_session or approvable,
            'Recording a decision needs Kevin: his web sign-in, or a boardroom_approve token with his Telegram id', 403)
    return created(c.store.add_decision(body, c.actor, c.human_session, telegram_user_id))


APPROVER_MAX_LENGTH = 200


def reported_approver_of(body: dict) -> str | None:
    value = body.get('approver')
    require(value is None or (isinstance(value, str) and len(value) <= APPROVER_MAX_LENGTH),
            f'approver must be a string of at most {APPROVER_MAX_LENGTH} characters', 400)
    return value


def require_kevin_for_hold(c: RouteContext, body: dict) -> None:
    telegram_user_id = telegram_user_of(body) if can_approve_asks(c) else None
    require(
        c.human_session or (telegram_user_id is not None and is_kevin_telegram(telegram_user_id)),
        'Placing or lifting Kevin\'s hold needs Kevin: his web sign-in, or the approve token with his Telegram id', 403)


def place_kevin_hold(c: RouteContext) -> Response:
    body = c.body()
    require_kevin_for_hold(c, body)
    return ok(c.store.place_kevin_hold(body, c.actor))


def lift_kevin_hold(c: RouteContext) -> Response:
    body = c.body()
    require_kevin_for_hold(c, body)
    return ok(c.store.lift_kevin_hold(body, c.actor))


def review_task(c: RouteContext) -> Response:
    return ok(c.store.review_task(c.params['id'], c.body(), c.actor, human=c.human_session))


def file_boardroom_question(c: RouteContext) -> Response:
    body = c.body()
    claim_token = body.get('claim_token') or c.token
    require(isinstance(claim_token, str), 'claim_token must be text', 400)
    return created(c.store.file_question(
        body, c.actor, c.bearer_id, c.bearer_agent, claim_token,
    ))


def report_answer(c: RouteContext) -> Response:
    return created(c.store.report_answer(c.params['id'], c.body(), c.actor, c.verified_agent))


def agent_close(c: RouteContext) -> Response:
    return ok(c.store.agent_close(c.params['id'], c.body(), c.actor, c.verified_agent, c.token))


def agent_closes(c: RouteContext) -> Response:
    return ok(c.store.agent_closes(days_of(c.query)))


def can_confirm_questions(c: RouteContext) -> bool:
    return c.capabilities is not None and 'question_confirm' in c.capabilities


def pending_boardroom_questions(c: RouteContext) -> Response:
    require(can_confirm_questions(c), 'Listing unconfirmed questions needs a question_confirm token', 403)
    return ok(c.store.pending_questions())


def withdraw_boardroom_question(c: RouteContext) -> Response:
    require(c.human_session or c.bearer_id != '', 'Withdrawing a question needs its filing agent or Kevin', 403)
    reason = str(c.body().get('reason', '')).strip() or 'withdrawn by the filing agent'
    return ok(c.store.withdraw_question(c.params['id'], c.actor, None if c.human_session else c.bearer_id, reason))


def mark_question_shown(c: RouteContext) -> Response:
    telegram_user_id = telegram_user_of(c.body()) if can_approve_asks(c) else None
    require(
        telegram_user_id is not None and is_kevin_telegram(telegram_user_id) and not can_confirm_questions(c),
        'Reporting a question as shown needs the approve token with Kevin\'s Telegram id', 403,
    )
    return ok(c.store.mark_question_shown(c.params['id']))


def confirm_boardroom_question(c: RouteContext) -> Response:
    require(can_confirm_questions(c), 'Confirming a question needs a token granted question_confirm', 403)
    require('boardroom_approve' not in c.capabilities, 'A token that can approve cannot also confirm', 403)
    return ok(c.store.confirm_question(c.params['id'], c.body(), c.bearer_id, c.bearer_agent, c.actor))


def check_permission(c: RouteContext) -> Response:
    return ok(c.store.check_permission(c.query.get('action', ''), c.query.get('target', '')))


def draft_permission(c: RouteContext) -> Response:
    return created(c.store.draft_permission(c.body(), c.actor))


def require_kevin_for_permissions(c: RouteContext, body: dict) -> None:
    if c.human_session:
        return
    telegram_user_id = telegram_user_of(body) if can_approve_asks(c) else None
    require(
        telegram_user_id is not None and is_kevin_telegram(telegram_user_id) and not can_confirm_questions(c),
        'Permissions change only for Kevin: his web sign-in, or the approve token with his Telegram id', 403)


def list_permissions(c: RouteContext) -> Response:
    require(c.human_session or can_approve_asks(c), 'Only Kevin can list permissions', 403)
    return ok({'items': c.store.list_permissions(c.query.get('status', 'pending'))})


def confirm_permission(c: RouteContext) -> Response:
    require_kevin_for_permissions(c, c.body())
    return ok(c.store.confirm_permission(c.params['id'], c.actor))


def revoke_permission(c: RouteContext) -> Response:
    require_kevin_for_permissions(c, c.body())
    return ok(c.store.revoke_permission(c.params['id'], c.actor))


def record_dispatch(c: RouteContext) -> Response:
    return created(c.store.record_dispatch(c.params['id'], c.body(), c.actor))


def record_live_release(c: RouteContext) -> Response:
    body = c.body()
    project_id = str(body.pop('project_id', '') or '')
    record = c.store.record_live_release(
        project_id, body, c.actor, human=c.human_session, verified_agent=c.verified_agent,
    )
    return created(record)


MAX_LIVE_RELEASE_ID_DIGITS = 12


def void_live_release(c: RouteContext) -> Response:
    body = c.body()
    release_id = c.params['id']
    require(release_id.isascii() and release_id.isdigit() and len(release_id) <= MAX_LIVE_RELEASE_ID_DIGITS,
            'Live release not found', 404)
    return ok(c.store.void_live_release(
        int(release_id), str(body.get('reason') or ''), c.actor,
        human=c.human_session, verified_agent=c.verified_agent,
    ))


def record_delivery(c: RouteContext) -> Response:
    return created(c.store.record_delivery(c.params['id'], c.body(), c.actor, c.token, c.human_session))


def checkpoint(c: RouteContext) -> Response:
    return ok(c.store.checkpoint(c.params['id'], c.body(), c.actor, c.token))


def comment(c: RouteContext) -> Response:
    return created(c.store.comment(c.params['id'], c.body(), c.actor))


def claim_action(action: str) -> Callable[[RouteContext], Response]:
    def handler(c: RouteContext) -> Response:
        return ok(c.store.claim(claim_body(c), c.actor, c.params['id'], c.token, action))
    handler.__name__ = f'{action}_task'
    return handler


def record_slate(c: RouteContext) -> Response:
    return created(c.store.record_slate(c.body(), c.actor))


def list_documents(c: RouteContext) -> Response:
    return ok(compact_view(c.query, {'items': c.store.list_documents(c.query)}, 'documents'))


def create_document(c: RouteContext) -> Response:
    return created(c.store.save_document(c.body(), c.actor, token=c.token))


def document_detail(c: RouteContext) -> Response:
    document = c.store.document_detail(c.params['id'])
    return ok(without_revision_text(document) if c.query.get('revisions') == 'summary' else document)


def update_document(c: RouteContext) -> Response:
    return ok(c.store.save_document(c.body(), c.actor, c.params['id'], c.token))


def diff_document(c: RouteContext) -> Response:
    return ok(c.store.diff_document(c.params['id'], c.query))


def review_document(c: RouteContext) -> Response:
    return ok(c.store.review_document(c.params['id'], c.body(), c.actor, c.token, human=c.human_session))


def audit(c: RouteContext) -> Response:
    return ok(compact_view(c.query, c.store.audit(c.query), 'audit'))


def events(c: RouteContext) -> Response:
    limit, _offset = page_numbers(c.query, DEFAULT_EVENT_LIMIT, MAX_EVENT_LIMIT)
    rows = c.store.events(c.query.get('after', 0), c.query.get('project_id'), limit + 1)
    return ok(events_page(c.query, rows, limit))


def export(c: RouteContext) -> Response:
    return ok(c.store.export())


def route(method: str, path: str, handler: Callable[[RouteContext], Response], server_only: bool = False,
          capability: str | None = None) -> Route:
    return Route(method, tuple(path.strip('/').split('/')), handler, server_only, capability)


ROUTES = (
    route('GET', '/api', api_index, server_only=True),
    route('GET', '/api/meta', api_meta),
    route('GET', '/api/mcp/tools', mcp_tools),
    route('POST', '/api/mcp/calls', record_mcp_call),
    route('GET', '/api/projects', list_projects),
    route('POST', '/api/projects', create_project),
    route('PATCH', '/api/projects/{id}', update_project),
    route('GET', '/api/projects/{id}/context', project_context),
    route('GET', '/api/artifacts', list_artifacts),
    route('POST', '/api/artifacts', save_artifact),
    route('GET', '/api/artifacts/{id}', artifact_detail),
    route('GET', '/api/artifacts/{id}/download', download_artifact, server_only=True),
    route('GET', '/api/artifacts/{id}/view', view_artifact, server_only=True),
    route('GET', '/api/permissions/check', check_permission),
    route('POST', '/api/permissions', draft_permission),
    route('GET', '/api/permissions', list_permissions, server_only=True, capability='boardroom_approve'),
    route(
        'POST', '/api/permissions/{id}/confirm', confirm_permission,
        server_only=True, capability='boardroom_approve',
    ),
    route(
        'POST', '/api/permissions/{id}/revoke', revoke_permission,
        server_only=True, capability='boardroom_approve',
    ),
    route('GET', '/api/milestones', list_milestones),
    route('POST', '/api/milestones', create_milestone),
    route('GET', '/api/milestones/{id}', milestone_detail),
    route('PATCH', '/api/milestones/{id}', update_milestone),
    route('GET', '/api/schedules', list_schedules),
    route('POST', '/api/schedules', create_schedule),
    route('GET', '/api/schedules/{id}', schedule_detail),
    route('PATCH', '/api/schedules/{id}', update_schedule),
    route('POST', '/api/schedules/{id}/trigger', trigger_schedule),
    route('POST', '/api/preflight', record_preflight),
    route('POST', '/api/preflight/invalidate', invalidate_preflight),
    route('GET', '/api/heartbeats', list_heartbeats, capability='heartbeat_check'),
    route('POST', '/api/heartbeats', record_heartbeat),
    route('GET', '/api/review-count', review_count, server_only=True),
    route('GET', '/api/change-marker', change_marker, server_only=True),
    route('GET', '/api/reviews', review_queue, server_only=True),
    route('GET', '/api/your-actions', your_actions),
    route('GET', '/api/task-counts', task_counts, server_only=True),
    route('GET', '/api/stats', stats, server_only=True),
    route('GET', '/api/okr/redispatches', redispatch_report, server_only=True),
    route('GET', '/api/okr/test-restrictions', test_restrictions, server_only=True),
    route('GET', '/api/okr/auth-coverage', auth_coverage, server_only=True),
    route('GET', '/api/okr/history', read_okr_history, server_only=True),
    route('GET', '/api/okr/summary', okr_summary, server_only=True),
    route('POST', '/api/okr/history', write_okr_history, server_only=True),
    route('GET', '/api/okr/restarts', read_restarts, server_only=True),
    route('GET', '/api/okr/spend', read_spend, server_only=True),
    route('POST', '/api/okr/spend-usage', write_spend_usage, server_only=True),
    route('POST', '/api/okr/tool-times', write_tool_times, server_only=True),
    route('GET', '/api/okr/agent-completion', agent_completion, server_only=True),
    route('GET', '/api/okr/idea-to-live', idea_to_live, server_only=True),
    route('GET', '/api/okr/waiting-on-kevin', waiting_on_kevin, server_only=True),
    route('GET', '/api/okr/asks-of-kevin', asks_of_kevin, server_only=True),
    route('GET', '/api/okr/rework', rework_rate, server_only=True),
    route('GET', '/api/okr/claude-usage', claude_usage, server_only=True),
    route('POST', '/api/okr/restarts', record_restart, server_only=True),
    route('GET', '/api/dashboard', dashboard, server_only=True),
    route('GET', '/api/roadmap', roadmap, server_only=True),
    route('GET', '/api/upcoming', upcoming),
    route('POST', '/api/follow-ups', save_follow_up),
    route('POST', '/api/incidents', save_incident),
    route('GET', '/api/search', search),
    route('GET', '/api/tasks', list_tasks),
    route('POST', '/api/tasks', create_task),
    route('POST', '/api/claim-next', claim_next),
    route('POST', '/api/tasks/next', next_task),
    route('POST', '/api/tasks/batch', batch_create_tasks),
    route('GET', '/api/tasks/wait', wait_for_tasks),
    route('GET', '/api/tasks/ready-queue', ready_queue),
    route('GET', '/api/tasks/interrupted', interrupted_tasks),
    route('GET', '/api/tasks/probably-finished', probably_finished),
    route('GET', '/api/tasks/stuck-chains', stuck_chains),
    route('GET', '/api/tasks/{id}', task_detail),
    route('PATCH', '/api/tasks/{id}', update_task),
    route('POST', '/api/tasks/{id}/submit', transition_task('review')),
    route('POST', '/api/tasks/{id}/complete', transition_task('done')),
    route('POST', '/api/tasks/{id}/validate-proof', validate_proof),
    route('POST', '/api/tasks/{id}/review', review_task, server_only=True),
    route('POST', '/api/agent-runs', record_agent_run, server_only=True),
    route('GET', '/api/agent-runs/summary', agent_run_summary, server_only=True),
    route('POST', '/api/usage-rows', record_usage_row, server_only=True),
    route('GET', '/api/usage-rows', usage_rows, server_only=True),
    route('GET', '/api/usage-rows/daily', daily_usage, server_only=True),
    route('GET', '/api/usage-caps', read_usage_caps, server_only=True),
    route('POST', '/api/usage-caps', write_usage_cap, server_only=True),
    route('GET', '/api/boardroom/summary', boardroom_summary, server_only=True),
    route('GET', '/api/boardroom/sync', sync_changes, server_only=True, capability='boardroom_sync'),
    route('POST', '/api/boardroom/records', record_boardroom_record, server_only=True, capability='boardroom_write'),
    route('POST', '/api/boardroom/threads', open_boardroom_thread, server_only=True, capability='boardroom_write'),
    route('GET', '/api/boardroom/threads/{id}', read_boardroom_thread, server_only=True, capability='boardroom_sync'),
    route(
        'POST', '/api/boardroom/threads/{id}/posts', post_to_boardroom_thread,
        server_only=True, capability='boardroom_write',
    ),
    route(
        'POST', '/api/boardroom/threads/{id}/close', close_boardroom_thread,
        server_only=True, capability='boardroom_write',
    ),
    route('GET', '/api/boardroom/asks', list_open_asks, server_only=True, capability='boardroom_approve'),
    route('POST', '/api/boardroom/asks/{id}/resolve', resolve_ask, server_only=True, capability='boardroom_approve'),
    route('POST', '/api/boardroom/questions', file_boardroom_question),
    route(
        'GET', '/api/boardroom/questions/pending', pending_boardroom_questions,
        server_only=True, capability='question_confirm',
    ),
    route(
        'POST', '/api/boardroom/questions/{id}/confirm', confirm_boardroom_question,
        server_only=True, capability='question_confirm',
    ),
    route('POST', '/api/boardroom/questions/{id}/withdraw', withdraw_boardroom_question),
    route(
        'POST', '/api/boardroom/questions/{id}/shown', mark_question_shown,
        server_only=True, capability='boardroom_approve',
    ),
    route('POST', '/api/boardroom/decisions', record_decision),
    route('POST', '/api/boardroom/holds', place_kevin_hold, server_only=True, capability='boardroom_approve'),
    route('POST', '/api/boardroom/holds/lift', lift_kevin_hold, server_only=True, capability='boardroom_approve'),
    route('POST', '/api/tasks/{id}/user-action-done', complete_user_action, server_only=True),
    route('POST', '/api/tasks/{id}/dispatches', record_dispatch),
    route('POST', '/api/tasks/{id}/delivery', record_delivery),
    route('POST', '/api/tasks/{id}/reported-answer', report_answer),
    route('POST', '/api/tasks/{id}/agent-close', agent_close),
    route('GET', '/api/agent-closes', agent_closes),
    route('POST', '/api/live-releases', record_live_release),
    route('POST', '/api/live-releases/{id}/void', void_live_release),
    route('POST', '/api/tasks/{id}/checkpoint', checkpoint),
    route('POST', '/api/tasks/{id}/comments', comment),
    *(route('POST', f'/api/tasks/{{id}}/{action}', claim_action(action)) for action in CLAIM_ACTIONS),
    route('POST', '/api/slates', record_slate),
    route('GET', '/api/documents', list_documents),
    route('POST', '/api/documents', create_document),
    route('GET', '/api/documents/{id}', document_detail),
    route('PATCH', '/api/documents/{id}', update_document),
    route('GET', '/api/documents/{id}/diff', diff_document),
    route('POST', '/api/documents/{id}/reviews', review_document),
    route('GET', '/api/audit', audit),
    route('GET', '/api/events', events),
    route('GET', '/api/export', export),
)


def resolve(method: str, parts: Sequence[str], local: bool = False) -> tuple[Route, dict] | None:
    best, best_params = None, None
    for candidate in ROUTES:
        if local and candidate.server_only:
            continue
        params = candidate.match(method, parts)
        if params is None:
            continue
        if best is None or candidate.literal_count() > best.literal_count():
            best, best_params = candidate, params
    if best is None:
        return None
    return best, best_params


def is_oversized(value: object) -> bool:
    try:
        return abs(int(value)) > MAX_SQLITE_INTEGER
    except (TypeError, ValueError):
        return False


def refuse_oversized_numbers(query: dict) -> None:
    for name in ROW_NUMBER_FIELDS:
        require(not is_oversized(query.get(name)), f'{name} is too large; the maximum is {MAX_SQLITE_INTEGER}')


def handle(method: str, parts: Sequence[str], context: RouteContext, local: bool = False,
           not_found: str = 'Endpoint not found') -> Response:
    found = resolve(method, parts, local)
    if found is None:
        raise Problem(404, not_found)
    selected, params = found
    require_capability(selected, context)
    refuse_oversized_numbers(context.query)
    context.params = params
    response = selected.handler(context)
    if method != 'GET' and tuple(parts[:2]) == ('api', 'okr'):
        context.store.report_cache.clear()
    return response


def ordinary_access(selected: Route, capabilities: tuple) -> bool:
    if selected.capability is not None:
        return False
    if selected.method in ('GET', 'HEAD'):
        return capabilities == () or 'workbench_write' in capabilities
    return 'workbench_write' in capabilities


def require_capability(selected: Route, context: RouteContext) -> None:
    if context.capabilities is not None:
        if selected.capability in context.capabilities or ordinary_access(selected, context.capabilities):
            return
        raise Problem(403, 'This token cannot use this endpoint', 'capability_denied')
    if selected.capability is None:
        return
    if not context.authenticated:
        raise Problem(403, 'Sign in or use an agent token for this endpoint', 'capability_denied')
