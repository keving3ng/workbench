import base64
import inspect
import json
import logging
import os
import re
import secrets
import sqlite3
import time
import unicodedata
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import UTC, date, datetime
from difflib import SequenceMatcher
from functools import cached_property
from pathlib import Path

from workbench import (
    burndown,
    dashboard,
    finished,
    follow_ups,
    incidents,
    project_page,
    restrictions,
    roadmap,
    ticket_brief,
    ticket_format,
    ticket_schema,
    upcoming,
    wait_graph,
    work_categories,
)
from workbench.agent_close import (
    ANSWER_REPORTED,
    CLOSER_AGENTS,
    CLOSER_NEXT_ACTION,
    HELD_CLOSE_NEXT_ACTION,
    AgentCloses,
    lifted_at,
)
from workbench.artifacts import Artifacts, artifact_value
from workbench.asks_of_kevin import asks_of_kevin_report
from workbench.blockers import (
    COMMIT_PATTERN,
    PREREQUISITE_CAUSES,
    only_time_would_retry,
    validate_blocker,
    wait_condition,
    wait_warnings,
    with_wait_author,
)
from workbench.boardroom import (
    DEDICATED_KINDS,
    AskResolution,
    Confirmer,
    answer_effect,
    answer_holds_ticket,
    answer_line,
    answered_before,
    check_decision_slot,
    confirm_question,
    confirmed_questions,
    decision_recorded_for,
    ensure_boardroom_table,
    file_question,
    filer_identity,
    flagged_thread_closes,
    initiative_summary,
    insert_record,
    is_question,
    lapsed_questions,
    link_superseded,
    live_ask_row,
    matching_decision,
    missing_record_ids,
    next_question,
    not_open_question_sql,
    open_asks,
    open_question_id,
    open_thread_record,
    pending_questions,
    post_record,
    recently_withdrawn_same_question,
    record_decision,
    record_shown,
    record_view,
    refuse_web_answer_to_question,
    require_filing_claim,
    require_open_thread,
    require_same_kind,
    resolve_ask,
    retire_superseded,
    search_records,
    states_effects,
    task_decisions,
    thread_close_body,
    thread_view,
    ticket_waits_on_question,
    unconfirmed_question_ids,
    usable_agent_name,
    validate_ask,
    validate_decision,
    validate_question,
    validate_record,
    withdraw_question_record,
)
from workbench.claude_usage import claude_usage_report
from workbench.completion_rate import completion_report
from workbench.confirmed_close import (
    LIVE_FINDING_ASK,
    RELEASE_JOB_AGENT,
    asked_fingerprint,
    confirmed_close_allowed,
    finished_wait_problems,
    readable_asked,
    stays_with_agents,
    wait_problems,
)
from workbench.delivery_receipt import DELIVERY_REQUIRED, HEALTH_STATUSES
from workbench.dispatch_hold import DISPATCHABLE_SQL, dispatchable_sql, ensure_hold_column, holds_for, refuse_held
from workbench.documents import Documents
from workbench.duplicate_close import cancellation_is_kevins, duplicate_close_problem
from workbench.errors import (
    SQLITE_MAX_INTEGER,
    SQLITE_MIN_INTEGER,
    Problem,
    ReopenRefused,
    page_numbers,
    require,
    require_choice,
    require_current_version,
    require_nullable_choice,
    require_optional_choice,
    require_sqlite_integer,
    string,
)
from workbench.event_kinds import AUTHOR_SIGNED_IN, author_signed_in, require_event_kind
from workbench.filters import is_truthy, require_known_reference
from workbench.hand_step import (
    SETTLED_REASON,
    STEP_ANSWERED,
    STOPPED_REASON,
    completes_a_step,
    step_answer,
)
from workbench.idea_to_live import idea_to_live_report
from workbench.initiative_slots import ensure_slot_schema
from workbench.kevin_hold import (
    CARRY_OVER_MIGRATION,
    ensure_kevin_hold_column,
    hold_blocker,
    hold_record,
    parked_stops,
    refuse_held_change,
    unrecorded_holds,
)
from workbench.kevin_list import OFF_KEVIN_LIST, WAIT_LIFTED, left_kevins_list, lifted_body, recorded_reason
from workbench.mcp_calls import MCP_METRICS, daily_rows, ensure_mcp_calls_table, record_calls
from workbench.okr_history import ensure_okr_history_table, list_rows, upsert_rows
from workbench.paused import (
    COUNT_VISIBLE_SQL,
    PAUSED_LABEL,
    hides_paused,
    include_paused,
    park_filed_task,
    park_open_tasks,
    resume_parked_tasks,
    visible_task_sql,
)
from workbench.planning import Planning, listed_ids, progress
from workbench.preflight import clock_marker, ensure_runner_tables
from workbench.prerequisites import (
    HELD_CANCELLATIONS,
    HELD_PREREQUISITE_SQL,
    OPEN_PREREQUISITE_SQL,
    TASK_ID_PATTERN,
)
from workbench.progress import LANDED_STATES, commit_is_live, readable_landed
from workbench.release_waits import release_wait_ids
from workbench.report_cache import ReportCache
from workbench.restarts import ensure_restart_table, restart_report, restart_start, validate_restart, write_restart
from workbench.result_waits import RESULTS_DUE, WAITING_STATUS, due_handoff, waiting_for_update
from workbench.review_reasons import (
    ASIDE_DRAFTS_SQL,
    DECISION,
    DECISION_PENDING_PROBLEM,
    LEAVE_FOR_KEVIN,
    PROPOSAL_REVIEW,
    REVIEW_EXIT_ACTIONS,
    SECURITY_CLOSE,
    SPARE_DRAFTS_SQL,
    USER_OWNERS,
    TaskChange,
    action_item,
    is_investigation,
    proposal_close_problems,
    refuse_agent_kevin_blocker,
    refuse_reasonless_submission,
    require_reason_fits,
    review_load,
    review_reason_input,
    submitter_is_stale,
    superseding_task_problem,
)
from workbench.rework_rate import rework_report
from workbench.role_memory import ensure_role_documents, ensure_role_table, write_role_memory
from workbench.run_metrics import ensure_run_metrics_table, insert_run, minutes_report, validate_run
from workbench.run_metrics import summary as run_summary
from workbench.schedules import Schedules
from workbench.search_index import ensure_search_keys, index_search_item, rebuild_search_index, retitle_task_comments
from workbench.sent_back import (
    CHANGES_DECIDED,
    SENT_BACK_NEXT_ACTION,
    SENT_BACK_PROBLEM,
    answer_approves,
    holds_ticket,
    still_sent_back,
)
from workbench.spend import BULLPEN, ensure_spend_table, record_spend_rows, spend_report
from workbench.spend_counters import counter_report, ensure_counter_table, record_counters
from workbench.spend_tools import ensure_tool_week_table, record_tool_weeks, tool_week_report
from workbench.statuses import (
    LEGACY_NEEDS_SPEC,
    NEEDS_SPEC,
    NEW_TASK_STATES,
    STATES,
    TERMINAL,
    StatusChange,
    canonical_status,
    default_new_status,
    status_columns,
    status_input,
)
from workbench.sync_feed import changed_task_ids, decode_cursor, encode_cursor, new_events, new_runs, page_limit
from workbench.text_author import TEXT_AUTHOR_FIELDS, backfill_text_authors
from workbench.throughput import shipped_per_day_report
from workbench.usage_caps import cap_report, evaluate_caps_safely, set_cap
from workbench.usage_daily import daily_usage_report
from workbench.usage_rows import ensure_usage_rows_table, record_usage_row, usage_report, validate_usage_row
from workbench.verified_done import (
    AUTO_DONE_NOTE,
    CHANGE_LINE,
    PROOF_COMMAND_HINT,
    PROOF_EXEMPT_WORK_TYPES,
    PROOF_FORMAT,
    human_hold_labels,
    label_key,
    label_keys,
    proof_block_problems,
    proof_lines,
    security_labels,
    security_marked,
    verification_problems,
)
from workbench.waiting_on_kevin import waiting_on_kevin_report
from workbench.work_types import WORK_TYPES

COMPLETED_AT_SCHEMA_VERSION = 6
FUZZY_MATCH_THRESHOLD = 0.6
MAX_BATCH_TASKS = 100
MAX_COMPLEXITY = 10
SCORE_INPUT_CHOICES = {'impact': (1, 2, 3), 'confidence': (50, 80, 100)}
SCORE_ORDER_SQL = 'impact*confidence*1.0/complexity DESC'
MAX_LABELS = 30
MAX_LABEL_LENGTH = 100
MAX_LEASE_SECONDS = 86400
MAX_LEGACY_PRIORITY = 4
MAX_LIST_ITEMS = 100
MAX_METADATA_KEY_LENGTH = 100
MAX_METADATA_VALUE_LENGTH = 2000
MAX_MODEL_LENGTH = 120
MAX_PRIORITY = 3
MAX_RATIONALE_LENGTH = 3000
MAX_SOURCE_JSON_CHARS = 10000
MAX_TASK_IDS = 50
MILESTONES_SCHEMA_VERSION = 4
MIN_FUZZY_MATCH_LENGTH = 3
MIN_LEASE_SECONDS = 60
SCHEDULES_SCHEMA_VERSION = 11
SCHEMA_VERSION_BEFORE_SEARCH_INDEX_REBUILD = 5
SEARCH_INDEX_SCHEMA_VERSION = 12
HIGHLIGHT_START = '\ue000'
HIGHLIGHT_END = '\ue001'
DATABASE_SCHEMA_VERSION = 13

STATUS_RANK_ORDER = (
    "CASE status WHEN 'in_progress' THEN 0 WHEN 'review' THEN 1 WHEN 'ready' THEN 2 WHEN 'waiting_for_results' THEN 3 "
    "WHEN 'blocked' THEN 4 WHEN 'needs_spec' THEN 5 ELSE 6 END"
)
LOG = logging.getLogger('workbench.store')
SLOW_WRITE_SECONDS = 2.0
APPROVAL_RESULT = 'Approved by human review.'
LEGACY_PRIORITIES = (0, 1, 2, 2, 3)
MODEL_COMPLEXITIES = ('bounded', 'moderate', 'complex')
MODEL_SELECTION_FIELDS = ('complexity', 'separate_plan', 'planning_model', 'implementation_model', 'rationale')
CANCELLATION_RESOLUTIONS = ('wont_do', 'cancelled', 'duplicate', 'superseded', 'requester_withdrew')

SETTLE_OPEN_QUESTION = 'settle_open_question'
CLAIM_AUTHENTICATED = 'claim_authenticated'


@dataclass(frozen=True)
class QuestionClosure:
    actor: str
    comment: str
    withdraw_reason: str | None = None


def without_question_block(data: dict, question_id: str) -> dict:
    blocker = data.get('blocker')
    if blocker is not None and blocker != {} and not is_settled_question_block(blocker, question_id):
        return data if 'status' in data else {**data, 'status': 'blocked'}
    cleaned = {k: v for k, v in data.items() if k != 'blocker'}
    if cleaned.get('status') == 'blocked':
        cleaned = {**cleaned, 'status': NEEDS_SPEC}
    return cleaned


def is_settled_question_block(blocker: object, question_id: str) -> bool:
    return isinstance(blocker, dict) and blocker.get('reason') == f'Waiting on Kevin: {question_id}'


def priority_input(data: dict) -> dict:
    values = dict(data)
    if 'legacy_priority' in values:
        require('priority' not in values, 'Send priority (P0–P3) or legacy_priority, not both')
        old = values.pop('legacy_priority')
        require(
            type(old) is int and 0 <= old <= MAX_LEGACY_PRIORITY, 'legacy_priority must be an integer from 0 through 4'
        )
        values['priority'] = LEGACY_PRIORITIES[old]
    return values

BATCH_TITLE_CHARS = 80
SEARCH_KINDS = ('comments', 'documents', 'memory', 'tasks')
PROJECT_STATUSES = ('active', 'paused', 'archived')
PAUSED_HIDDEN_STATES = ('blocked', 'review')
CHANGE_MARKER_TABLES = ('tasks', 'documents', 'projects', 'milestones', 'schedules', 'preflight_results')
RESERVED_AGENT_NAMES = frozenset({'human', 'digest', 'lease-sweep'})
HUMAN_ACTOR = 'human'
RESULT_HINT = (
    'send result as one text string (summary and evidence) in the same update that sets status=done, '
    'for example {"version":N,"status":"done","result":"<text>"} with the claim token'
)
ACTIVITY_SUMMARY_CHARS = 300
REVIEW_DOCUMENT_KINDS = ('proposal', 'research', 'decision')
PENDING_REVIEW_STATES = ('draft', 'in_review', 'changes_requested')

def has_unreviewed_review_documents(db: sqlite3.Connection, task_id: str) -> bool:
    kinds = ','.join('?' * len(REVIEW_DOCUMENT_KINDS))
    states = ','.join('?' * len(PENDING_REVIEW_STATES))
    return db.execute(f'SELECT 1 FROM documents WHERE task_id=? AND kind IN ({kinds}) AND status IN ({states})',
                      (task_id, *REVIEW_DOCUMENT_KINDS, *PENDING_REVIEW_STATES)).fetchone() is not None
PRIORITY_STALL_SECONDS = 300
NO_PROGRESS_SECONDS = 45 * 60
NEXT_TASK_RECOVERY_REASON = 'Lease expired; taken over by next_task'
CLAIM_START_KINDS = ('claim','claim_recovered','claim_resumed','claim_transferred')


def event_body_object(text: str | None) -> dict:
    try:
        parsed = json.loads(text or '{}')
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def ticket_claim_owners(db: sqlite3.Connection, task_id: str, current_owner: str) -> list[str]:
    rows = db.execute(
        f"SELECT actor, body FROM events WHERE task_id=? AND kind IN ({','.join('?' * len(CLAIM_START_KINDS))})",
        (task_id.strip().upper(), *CLAIM_START_KINDS),
    ).fetchall()
    owners = [current_owner]
    for row in rows:
        owners.append(row['actor'])
        body = event_body_object(row['body'])
        if body.get('new_owner'):
            owners.append(str(body['new_owner']))
    return sorted({owner for owner in owners if owner})


def last_claim_event(db: sqlite3.Connection, task_id: str) -> sqlite3.Row | None:
    placeholders = ','.join('?' for _ in CLAIM_START_KINDS)
    return db.execute(
        f'SELECT id,kind,actor,body FROM events WHERE task_id=? AND kind IN ({placeholders}) ORDER BY id DESC LIMIT 1',
        (task_id, *CLAIM_START_KINDS),
    ).fetchone()


def claim_event_owner(event: sqlite3.Row) -> str | None:
    if event['kind'] == 'claim_transferred':
        return json.loads(event['body']).get('new_owner')
    return event['actor']


PROGRESS_EVENT_KINDS = (
    'comment',
    'activity',
    'checkpoint',
    'updated',
    'claim',
    'claim_recovered',
    'claim_resumed',
    'claim_transferred',
    'task_delivered',
)
PROGRESS_EVENT_SQL = ','.join(f"'{kind}'" for kind in PROGRESS_EVENT_KINDS)

def interruption_reason(task: dict, last_activity: float, last_progress: float, now: float) -> str:
    if not task['claim_until'] or task['claim_until'] <= now:
        return 'lease_expired'
    if task['priority'] <= 1 and last_activity < now - PRIORITY_STALL_SECONDS:
        return 'priority_stalled'
    return 'no_progress'
RELEASE_STATUSES = ('ready', 'blocked')
CLAIM_EXPIRED_REQUEUED = 'claim_expired_requeued'
QUESTION_PENDING_LABEL = 'question-pending'
SWEEP_ACTOR = 'lease-sweep'
LEASE_REQUEUE_GRACE_SECONDS = 2 * 3600
BLOCK_EXPIRED = 'block_expired'
BLOCK_EXPIRY_LIMIT = 3
BLOCK_BACKOFF_SECONDS = 24 * 3600
BLOCK_STALE_CHECK_SECONDS = 7 * 24 * 3600
BLOCK_EDGE_BACKFILL_ENV = 'WORKBENCH_BACKFILL_BLOCK_EDGES'
BLOCK_STALE_REPORTED = 'stale_wait_reported'
PREREQUISITE_REPOINTED = 'prerequisite_repointed'
PREREQUISITE_HELD = 'prerequisite_held'
LIVE_RELEASE_WRITERS: frozenset[str] = frozenset({RELEASE_JOB_AGENT, 'claude-mac'})
RELEASE_ID_LIMIT = 200


def evidence_of(blocker: dict) -> tuple:
    resolution = blocker.get('resolution') or {}
    condition = resolution.get('condition') or {}
    return (resolution.get('owner'), resolution.get('task_id'), resolution.get('url'),
            condition.get('project'), condition.get('commit'), condition.get('label'))
BLOCK_DATE_SPREAD_SECONDS = 48 * 3600
DELIVERY_AMEND_STATUSES = ('done', 'review')

TASK_SUMMARY_FIELDS = (
    'dependencies_resolved',
    'id',
    'project_id',
    'title',
    'status',
    'priority',
    'complexity',
    'impact',
    'confidence',
    'score',
    'work_type',
    'labels',
    'held_for_human',
    'parent_id',
    'milestone_id',
    'claim_owner',
    'claim_until',
    'version',
    'updated_at',
    'updated_by',
    'blocked_by',
    'created_by',
    'created_at',
    'created_by_authenticated',
    'claim_owner_authenticated',
    'text_edited_by',
    'text_edited_by_authenticated',
)

TASK_LIST_FIELDS = (
    'id',
    'project_id',
    'title',
    'status',
    'priority',
    'complexity',
    'impact',
    'confidence',
    'score',
    'work_type',
    'labels',
    'held_for_human',
    'parent_id',
    'claim_owner',
    'claim_active',
    'updated_at',
    'completed_at',
    'blocked_by',
    'dependencies_resolved',
    'waits_for_release',
    'blocker',
    'cancellation',
    'waiting',
    'child_ids',
    'subtask_progress',
    'delivery_receipt',
    'prerequisites',
)
LIST_RECEIPT_FIELDS = ('commit_sha', 'branch', 'release_id', 'health_status', 'live_url')
LIST_VIEWS = ('full', 'list')

def task_summary(task: dict) -> dict:
    return {field: task.get(field) for field in TASK_SUMMARY_FIELDS}

def linked_task_id(row: dict) -> str:
    blocker = json.loads(row['blocker']) if row.get('blocker') else {}
    return ((blocker or {}).get('resolution') or {}).get('task_id') or ''

def with_warnings(task: dict, warning: str) -> dict:
    if warning:
        task['warnings'] = [*task.get('warnings', []), warning]
    return task

def task_list_item(task: dict) -> dict:
    return {field: task.get(field) for field in TASK_LIST_FIELDS}

def lease_receipt(task: dict, token: str | None) -> dict:
    return {'id': task['id'], 'version': task['version'], 'status': task['status'], 'claim_owner': task['claim_owner'],
            'claim_until': task['claim_until'], 'lease_expires_at': task['claim_until'], 'claim_token': token}
DEFAULT_BRANCHES = ('main', 'master')
BRANCH_PREFIXES = ('refs/heads/', 'origin/', 'refs/remotes/origin/')

def is_default_branch(branch: str | None) -> bool:
    name = (branch or '').strip()
    for prefix in sorted(BRANCH_PREFIXES, key=len, reverse=True):
        if name.startswith(prefix):
            name = name[len(prefix):]
            break
    return name in DEFAULT_BRANCHES

def agent_name(raw_name: str | None) -> str:
    name = (raw_name or '').strip()
    require(
        name.lower() not in RESERVED_AGENT_NAMES,
        f"Agent name '{name}' is reserved for the Workbench web UI; use a unique agent name",
    )
    return name

def closest_project(rows: list, key: str | None) -> tuple[str, str] | None:
    needle = str(key or '').strip().lower()
    best, best_score = None, 0.0
    for row in rows:
        pid, name = row['id'], row['name'] or ''
        score = 0.0
        for candidate in (pid.lower(), name.strip().lower()):
            if not candidate or not needle:
                continue
            if needle == candidate:
                score = max(score, 1.0)
            elif (
                len(needle) >= MIN_FUZZY_MATCH_LENGTH
                and len(candidate) >= MIN_FUZZY_MATCH_LENGTH
                and (needle in candidate or candidate in needle)
            ):
                score = max(score, 0.85)
            else:
                score = max(score, SequenceMatcher(None, needle, candidate).ratio())
        if score > best_score:
            best, best_score = (pid, name), score
    return best if best_score >= FUZZY_MATCH_THRESHOLD else None

def project_not_found(db: sqlite3.Connection, key: str | None) -> Problem:
    match = closest_project(db.execute('SELECT id,name FROM projects ORDER BY id').fetchall(), key)
    message = f'Project "{key}" not found'
    message += f'; did you mean "{match[0]}" ({match[1]})?' if match else '; call projects to list valid IDs'
    return Problem(404, message, 'project_not_found', {'project_id': key, 'suggestion': match[0] if match else None})

def repository_name(repo_url: str | None) -> str:
    return re.sub(r'\.git$', '', str(repo_url or '').rstrip('/').rsplit('/', 1)[-1].rsplit(':', 1)[-1]).lower()

def project_summary(project: dict) -> dict:
    return {
        'id': project['id'],
        'name': project['name'],
        'active_tasks': project['active_tasks'],
        'status': project['status'],
    }


def model_selection(value: object) -> dict | None:
    if value is None:
        return None
    require(isinstance(value, dict), 'model_selection must be an object or null')
    require(not set(value).difference(MODEL_SELECTION_FIELDS), 'model_selection has unknown fields')
    complexity = value.get('complexity')
    require_nullable_choice(complexity, MODEL_COMPLEXITIES, 'model_selection.complexity')
    separate_plan = value.get('separate_plan')
    require(separate_plan is None or type(separate_plan) is bool,
            'model_selection.separate_plan must be boolean or null')
    result = {'complexity': complexity, 'separate_plan': separate_plan}
    for key in ('planning_model', 'implementation_model'):
        model = value.get(key)
        require(model is None or (isinstance(model, str) and len(model) <= MAX_MODEL_LENGTH),
                f'model_selection.{key} must be text (maximum 120 characters) or null')
        result[key] = (model.strip() or None) if isinstance(model, str) else None
    require(separate_plan is not False or result['planning_model'] is None,
            'model_selection.planning_model must be unset when separate_plan is false')
    rationale = value.get('rationale')
    require(rationale is None or (isinstance(rationale, str) and len(rationale) <= MAX_RATIONALE_LENGTH),
            'model_selection.rationale must be text (maximum 3000 characters) or null')
    result['rationale'] = (rationale.strip() or None) if isinstance(rationale, str) else None
    return result

def cancellation(value: object) -> dict | None:
    if value is None:
        return None
    require(isinstance(value, dict), 'cancellation must be an object or null')
    require(not set(value).difference({'resolution', 'reason'}), 'cancellation has unknown fields')
    resolution = string(value, 'resolution', required=True)
    require_choice(resolution, CANCELLATION_RESOLUTIONS, 'cancellation.resolution')
    reason = string(value, 'reason', default='', required=False, limit=10000)
    return {'resolution': resolution, 'reason': reason}

@dataclass
class BatchState:
    default_project: str | None
    batch_idem: str | None
    prepared: list = dataclass_field(default_factory=list)
    ref_map: dict = dataclass_field(default_factory=dict)
    next_numbers: dict = dataclass_field(default_factory=dict)
    seen_idems: set = dataclass_field(default_factory=set)
    existing_hits: int = 0


@dataclass(frozen=True)
class TaskAuthor:
    actor: str
    token: str = ''
    authenticated: bool = False
    historical: bool = False


@dataclass
class BatchEntry:
    prepared: dict
    values: dict
    source: dict
    token: str
    scope: dict
    deps: list


def resolve_batch_ref(ref: object, ref_map: dict, count: int, field_name: str) -> str:
    if isinstance(ref, int) and not isinstance(ref, bool):
        require(0 <= ref < count, f'{field_name} index {ref} out of range (0..{count - 1})')
        return ref_map[f'#{ref}']
    require(isinstance(ref, str) and bool(ref.strip()), f'{field_name} must be a non-empty string or batch index')
    s = ref.strip()
    if s in ref_map:
        return ref_map[s]
    if s.upper() in ref_map:
        return ref_map[s.upper()]
    if s.startswith('#'):
        idx_str = s[1:]
        require(idx_str.isdigit() and 0 <= int(idx_str) < count, f'{field_name} reference {s} out of range')
        return ref_map[f'#{int(idx_str)}']
    if s.startswith('$'):
        alias = s[1:]
        require(alias in ref_map, f'Unknown batch reference: {s}')
        return ref_map[alias]
    return s.upper()


@contextmanager
def batch_item(idx: int, raw_item: object) -> Iterator[None]:
    title = raw_item.get('title') if isinstance(raw_item, dict) else None
    name = f' "{title[:BATCH_TITLE_CHARS]}"' if isinstance(title, str) and title.strip() else ''
    try:
        yield
    except Problem as problem:
        problem.message = f'tasks[{idx}]{name}: {problem.message}'
        raise


def batch_ref_id(item: dict) -> str | None:
    for name in ('ref_id', 'local_id'):
        if item.get(name) is not None:
            return string(item, name, required=False, limit=100)
    return None


def resolve_batch_blocker(raw_blocker: object, ref_map: dict, count: int) -> object:
    if not (
        isinstance(raw_blocker, dict)
        and isinstance(raw_blocker.get('resolution'), dict)
        and raw_blocker['resolution'].get('task_id') is not None
    ):
        return raw_blocker
    task_ref = resolve_batch_ref(raw_blocker['resolution']['task_id'], ref_map, count, 'blocker.resolution.task_id')
    return {**raw_blocker, 'resolution': {**raw_blocker['resolution'], 'task_id': task_ref}}


UPDATE_FIELDS = (
    'title',
    'description',
    'acceptance',
    'context',
    'links',
    'status',
    'priority',
    'labels',
    'result',
    'work_type',
    'work_category',
    'parent_id',
    'milestone_id',
    'blocker',
    'model_selection',
    'cancellation',
    'complexity',
    'impact',
    'confidence',
    'waiting',
)


@dataclass
class ReviewOutcome:
    review_exit: str | None
    auto_done_via: str
    submit_problems: list | None


RARE_AUDIT_TYPES = ('created', 'review', 'slate', 'schedule')
AUDIT_METADATA_FIELDS = (
    'operation',
    'warnings',
    'warning_count',
    'machine',
    'coordinator',
    'model',
    'effort',
    'phase',
    'status',
    'cancellation',
    'action',
    'to',
    'document_id',
    'commit_sha',
    'branch',
    'worktree',
    'keg_job_id',
    'release_id',
    'live_url',
    'health_status',
    'old_owner',
    'new_owner',
    'lease_expired_at',
    'last_activity_at',
    'reason',
    'task_ids',
    'total_complexity',
    'time_budget_hours',
    'rationale',
    'schedule_id',
    'task_id',
    'trigger',
    'scheduled_for',
    'next_run_at',
    'run_id',
    'directive',
)


SKIPPED_CLAIM_NOTE = (
    'is a stalled P0/P1 claim held by another agent, so it was skipped. Claim it with a reason to take it over.'
)


def own_claim_next_action(key: str, claim_until: float) -> str:
    lease_end = datetime.fromtimestamp(claim_until, UTC).strftime('%Y-%m-%dT%H:%M:%SZ')
    return (
        f'retry with the token your claim of {key} returned (the adapter claim cache keeps it); without it, wait '
        f'until the lease ends at {lease_end}, then claim {key} again'
    )


@dataclass
class ClaimRequest:
    data: dict
    actor: str
    token: str | None
    action: str
    now: float
    ttl: int
    new_owner: str = ''
    skipped_claim: str = ''
    authenticated: bool = False


class Connection(sqlite3.Connection):
    def __exit__(self, *args: object) -> bool:
        try:
            return super().__exit__(*args)
        finally:
            self.close()


def event_row(row: sqlite3.Row) -> dict:
    return {**dict(row), AUTHOR_SIGNED_IN: author_signed_in(row)}


def event_summary(row: sqlite3.Row) -> dict:
    if row['kind'] == 'comment':
        return event_row(row)
    try:
        body = json.loads(row['body'])
    except ValueError:
        body = None
    summary = {key: row[key] for key in ('id', 'kind', 'actor', 'created_at')}
    summary[AUTHOR_SIGNED_IN] = author_signed_in(row)
    if isinstance(body, dict):
        summary['fields'] = list(body)
    return summary


def transaction_operation() -> str:
    frame = inspect.currentframe()
    for _ in range(3):
        frame = frame.f_back if frame else None
    return frame.f_code.co_qualname if frame else 'unknown'


def ticket_score(item: dict) -> float | None:
    inputs = [item.get(field) for field in ('impact', 'confidence', 'complexity')]
    if None in inputs:
        return None
    impact, confidence, complexity = inputs
    return round(impact * confidence / 100 / complexity, 4)


def signed_in_claim(task: dict) -> bool:
    return bool(task.get('claim_owner') and task.get('claim_owner_authenticated'))


def decoded_task(row: sqlite3.Row) -> dict:
    item = dict(row)
    item.pop('idempotency_key')
    item.pop('claim_token')
    item['created_by_authenticated'] = bool(item.get('created_by_authenticated'))
    item['claim_owner_authenticated'] = signed_in_claim(item)
    flag = item.get('text_edited_by_authenticated')
    item['text_edited_by_authenticated'] = None if flag is None else bool(flag)
    item.setdefault('completed_at',None)
    item.setdefault('updated_by',None)
    item.setdefault('complexity',None)
    item['score'] = ticket_score(item)
    item.setdefault('review_reason',None)
    item.setdefault('review_question',None)
    item['labels'] = json.loads(item['labels'])
    item['held_for_human'] = human_hold_labels(item)
    item['source'] = json.loads(item['source'])
    item.setdefault('context', '')
    item['links'] = json.loads(item.get('links') or '[]')
    item['blocker'] = json.loads(item['blocker']) if item.get('blocker') else None
    item['kevin_hold'] = json.loads(item['kevin_hold']) if item.get('kevin_hold') else None
    item['model_selection'] = json.loads(item['model_selection']) if item.get('model_selection') else None
    item['cancellation'] = json.loads(item['cancellation']) if item.get('cancellation') else None
    item['waiting'] = json.loads(item['waiting']) if item.get('waiting') else None
    item['checkpoint'] = json.loads(item['recovery_checkpoint']) if item.get('recovery_checkpoint') else None
    return item


def require_held_labels_kept(before: dict, labels: list, actor: str) -> None:
    removed = sorted(set(human_hold_labels(before)) - label_keys(labels))
    require(
        actor == HUMAN_ACTOR or not removed,
        f"Only a human can remove the label {', '.join(removed)}",
        403,
        'keep the label',
    )


def require_no_security_label(task: dict, actor: str, security: list[str]) -> None:
    next_action=(CLOSER_NEXT_ACTION if actor in CLOSER_AGENTS
                 else 'submit_for_review with review_reason security_close so Kevin closes it')
    require(
        actor==HUMAN_ACTOR or not security,
        f"Label {', '.join(security)} keeps this ticket with a human: only Kevin closes a security ticket",
        403,
        next_action,
    )


def decision_spent(db: sqlite3.Connection, decision: dict) -> bool:
    return db.execute(
        "SELECT 1 FROM events WHERE task_id=? AND created_at>=? AND (kind IN ('review_decided','auto_done',"
        "'review_withdrawn','document_reject','document_request_changes','changes_decided') "
        "OR (kind='updated' AND json_valid(body) "
        "AND (json_extract(body,'$.status') IN ('done','cancelled') "
        "OR (actor=? AND json_type(body,'$.status') IS NOT NULL))) "
        "OR (kind IN ('updated','release') AND actor!=? AND json_valid(body) "
        "AND (json_extract(body,'$.blocker.resolution.owner') IN ('user','shared') "
        "OR json_extract(body,'$.question') IS NOT NULL)))",
        (decision['task_id'], decision['created_at'], HUMAN_ACTOR, HUMAN_ACTOR),
    ).fetchone() is not None


def require_not_sent_back(db: sqlite3.Connection, task_id: str) -> None:
    if not still_sent_back(db, task_id):
        return
    decisions = task_decisions(db, task_id)
    require(
        bool(decisions) and decisions[-1]['closes'] and not decision_spent(db, decisions[-1]),
        SENT_BACK_PROBLEM,
        403,
        SENT_BACK_NEXT_ACTION,
    )


def require_decision_answered(db: sqlite3.Connection, task: dict) -> None:
    if task['review_reason'] != DECISION:
        return
    asked_at = db.execute(
        "SELECT max(created_at) FROM events WHERE task_id=? AND kind='updated' AND json_valid(body) "
        "AND json_extract(body,'$.status')='review'",
        (task['id'],),
    ).fetchone()[0] or 0
    decisions = task_decisions(db, task['id'])
    answered = bool(decisions) and decisions[-1]['closes'] and decisions[-1]['created_at'] >= asked_at
    require(
        answered and not decision_spent(db, decisions[-1]),
        DECISION_PENDING_PROBLEM,
        403,
        LEAVE_FOR_KEVIN,
    )


def kevin_answered_since(db: sqlite3.Connection, task_id: str, since: int) -> bool:
    if db.execute(
        'SELECT 1 FROM events WHERE task_id=? AND id>? AND kind=?', (task_id, since, ANSWER_REPORTED),
    ).fetchone():
        return True
    decisions = task_decisions(db, task_id)
    asked_at = db.execute('SELECT created_at FROM events WHERE id=?', (since,)).fetchone()[0]
    return bool(
        decisions and decisions[-1]['closes'] and decisions[-1]['created_at'] >= asked_at
        and not decision_spent(db, decisions[-1])
    )


def blocked_on_user(blocker: str | None) -> bool:
    return bool(blocker) and json.loads(blocker)['resolution']['owner'] in USER_OWNERS


def kevin_results_wait_at(db: sqlite3.Connection, key: str) -> int:
    asked = db.execute(
        "SELECT max(id) FROM events WHERE task_id=? AND actor=? AND json_valid(body) "
        "AND (json_extract(body,'$.waiting.owner')=? "
        "OR (json_extract(body,'$.status')=? AND json_type(body,'$.waiting') IS NULL))",
        (key, HUMAN_ACTOR, HUMAN_ACTOR, WAITING_STATUS),
    ).fetchone()[0] or 0
    return asked if asked > lifted_at(db, key) else 0


def kevin_standing_block_at(db: sqlite3.Connection, key: str) -> int:
    owners = ','.join('?' * len(USER_OWNERS))
    blocked = db.execute(
        "SELECT max(id) FROM events WHERE task_id=? AND json_valid(body) AND ("
        "(actor=? AND kind IN ('created','updated','release') "
        f"AND json_extract(body,'$.blocker.resolution.owner') IN ({owners})) "
        "OR (kind=? AND json_extract(body,'$.owner')=? AND json_extract(body,'$.to')='blocked'))",
        (key, HUMAN_ACTOR, *USER_OWNERS, RESULTS_DUE, HUMAN_ACTOR),
    ).fetchone()[0]
    if blocked is None:
        return 0
    cleared = db.execute(
        "SELECT 1 FROM events WHERE task_id=? AND id>? AND (kind='kevin_hold_lifted' OR (json_valid(body) AND ("
        "(kind IN ('updated','release') AND json_extract(body,'$.status')!='blocked') "
        "OR (kind IN ('dependencies_released','block_expired','review_decided') "
        "AND json_extract(body,'$.to')!='blocked') "
        "OR (kind='claim_resumed' AND json_extract(body,'$.from')='blocked') "
        "OR (actor=? AND kind IN ('updated','release') "
        f"AND json_extract(body,'$.blocker.resolution.owner') NOT IN ({owners})))))",
        (key, blocked, HUMAN_ACTOR, *USER_OWNERS),
    ).fetchone()
    return 0 if cleared else blocked


def require_kevins_block_answered(db: sqlite3.Connection, key: str, old: sqlite3.Row, change: StatusChange) -> None:
    if change.actor in (HUMAN_ACTOR, SWEEP_ACTOR):
        return
    parked = old['status'] == 'blocked' and blocked_on_user(old['blocker'])
    if parked and change.status == 'blocked' and blocked_on_user(change.columns.get('blocker', old['blocker'])):
        return
    since = kevin_standing_block_at(db, key) if parked else 0
    if change.status in TERMINAL:
        since = max(since, kevin_results_wait_at(db, key))
    require(
        not since or kevin_answered_since(db, key, since),
        f'Kevin put {key} on hold for himself: it stays there until he moves it or his answer is recorded',
        403,
        LEAVE_FOR_KEVIN,
    )


def decision_overtaken(db: sqlite3.Connection, decision: dict) -> bool:
    return db.execute(
        "SELECT 1 FROM events WHERE task_id=? AND created_at>=? AND (kind IN ('auto_done','document_reject',"
        "'document_request_changes','changes_decided') OR (json_valid(body) AND ("
        "(kind='review_decided' AND json_extract(body,'$.action')!='approve') "
        "OR (kind='updated' AND (json_extract(body,'$.status') IN ('done','cancelled') "
        "OR json_extract(body,'$.question') IS NOT NULL)) "
        "OR (actor!=? AND kind IN ('updated','release') AND (json_array_length(body,'$.blocker.resolution.options')>0 "
        "OR coalesce(json_extract(body,'$.blocker.resolution.kind'),'') NOT IN ('','hands_on'))))))",
        (decision['task_id'], decision['created_at'], HUMAN_ACTOR),
    ).fetchone() is not None


def unanswered_decision_review_at(db: sqlite3.Connection, key: str) -> int:
    asked, asked_at = db.execute(
        "SELECT max(id),created_at FROM events WHERE task_id=? AND json_valid(body) "
        "AND json_extract(body,'$.review_reason')=?",
        (key, DECISION),
    ).fetchone()
    if asked is None or db.execute(
        "SELECT 1 FROM events WHERE task_id=? AND id>? AND actor=? AND (kind='review_decided' "
        "OR (json_valid(body) AND json_extract(body,'$.status') IN ('done','cancelled')))",
        (key, asked, HUMAN_ACTOR),
    ).fetchone():
        return 0
    decisions = task_decisions(db, key)
    answered = (
        bool(decisions) and decisions[-1]['closes'] and decisions[-1]['created_at'] >= asked_at
        and not decision_overtaken(db, decisions[-1])
    )
    return 0 if answered else asked


def require_decision_review_closed(db: sqlite3.Connection, key: str) -> None:
    require(not unanswered_decision_review_at(db, key), DECISION_PENDING_PROBLEM, 403, LEAVE_FOR_KEVIN)


class Store(Documents, Artifacts, Planning, Schedules, AgentCloses):
    unreviewed_documents = staticmethod(has_unreviewed_review_documents)
    claim_owners = staticmethod(ticket_claim_owners)
    require_held_labels_kept = staticmethod(require_held_labels_kept)
    unanswered_decision_review_at = staticmethod(unanswered_decision_review_at)

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.dashboard_cache = dashboard.DashboardCache()
        with self.connect() as db:
            if self.frozen():
                self.schema_version=db.execute('PRAGMA user_version').fetchone()[0]
                require(
                    self.schema_version in (3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13),
                    'Frozen database needs a controlled migration',
                    503,
                )
                return
            self._create_base_schema(db)
            db.execute('PRAGMA foreign_keys=OFF')
            db.execute('BEGIN IMMEDIATE')
            previous_schema_version = db.execute('PRAGMA user_version').fetchone()[0]
            self._migrate_project_columns(db)
            self._migrate_documents(db)
            self._migrate_artifacts_and_milestones(db)
            ensure_hold_column(db)
            ensure_slot_schema(db)
            work_categories.ensure_category_columns(db)
            self._migrate_task_columns(db)
            self._migrate_block_dates(db)
            self._migrate_block_edges(db)
            self._migrate_priorities(db, previous_schema_version)
            self._migrate_completed_at(db)
            self._migrate_task_extras(db)
            ensure_kevin_hold_column(db)
            self._migrate_schedules(db)
            ensure_runner_tables(db)
            ensure_restart_table(db)
            self._migrate_search_index(db, previous_schema_version)
            self.migrate_credentials(db)
            ticket_format.ensure_format_schema(db)
            for ensure_table in (ensure_role_table, ensure_boardroom_table, ensure_run_metrics_table,
                                 ensure_usage_rows_table, ensure_mcp_calls_table,
                                 ensure_spend_table, ensure_counter_table, ensure_tool_week_table,
                                 follow_ups.ensure_follow_up_table):
                ensure_table(db)
            self.migrate_backlog_status(db)
            self.migrate_overwritten_review_results(db)
            self.migrate_missing_completion_times(db)
            db.execute(f'PRAGMA user_version={DATABASE_SCHEMA_VERSION}')
            self.schema_version=13
            for migrate in (self.migrate_reevaluate_reviews, self.migrate_major_initiatives, backfill_text_authors,
                            self.carry_over_kevin_holds):
                migrate(db)
            require(
                not db.execute('PRAGMA foreign_key_check').fetchall(), 'Database migration has invalid references', 500
            )

    def _create_base_schema(self, db: sqlite3.Connection) -> None:
        db.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL,
                repo_url TEXT NOT NULL, locations TEXT NOT NULL, instructions TEXT NOT NULL,
                created_at REAL NOT NULL, updated_at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
                number INTEGER NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL,
                acceptance TEXT NOT NULL, status TEXT NOT NULL, priority INTEGER NOT NULL,
                labels TEXT NOT NULL, result TEXT NOT NULL DEFAULT '',
                version INTEGER NOT NULL DEFAULT 1, created_by TEXT NOT NULL,
                created_at REAL NOT NULL, updated_at REAL NOT NULL,
                claim_owner TEXT, claim_token TEXT, claim_until REAL,
                idempotency_key TEXT UNIQUE, complexity INTEGER, UNIQUE(project_id,number));
            CREATE TABLE IF NOT EXISTS dependencies (
                task_id TEXT REFERENCES tasks(id), depends_on TEXT REFERENCES tasks(id),
                PRIMARY KEY(task_id, depends_on));
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT REFERENCES tasks(id),
                project_id TEXT REFERENCES projects(id), kind TEXT NOT NULL,
                actor TEXT NOT NULL, body TEXT NOT NULL, reply_to INTEGER REFERENCES events(id),
                created_at REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS task_queue ON tasks(project_id,status,priority,created_at);
            CREATE INDEX IF NOT EXISTS event_ticket ON events(task_id,id);
            CREATE TABLE IF NOT EXISTS documents (
                id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id),
                title TEXT NOT NULL, content TEXT NOT NULL, status TEXT NOT NULL,
                revision INTEGER NOT NULL, version INTEGER NOT NULL,
                created_by TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS document_revisions (
                document_id TEXT NOT NULL REFERENCES documents(id), revision INTEGER NOT NULL,
                title TEXT NOT NULL, content TEXT NOT NULL, actor TEXT NOT NULL, created_at REAL NOT NULL,
                PRIMARY KEY(document_id,revision));
            CREATE TABLE IF NOT EXISTS document_reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT, document_id TEXT NOT NULL,
                revision INTEGER NOT NULL, action TEXT NOT NULL, feedback TEXT NOT NULL,
                actor TEXT NOT NULL, created_at REAL NOT NULL,
                FOREIGN KEY(document_id,revision) REFERENCES document_revisions(document_id,revision));
            CREATE INDEX IF NOT EXISTS documents_by_task ON documents(task_id,updated_at);
            CREATE INDEX IF NOT EXISTS document_review_queue ON documents(status,updated_at);
        ''')

    def _migrate_project_columns(self, db: sqlite3.Connection) -> None:
        if 'work_type' not in {r[1] for r in db.execute('PRAGMA table_info(tasks)')}:
            db.execute("ALTER TABLE tasks ADD COLUMN work_type TEXT NOT NULL DEFAULT 'planned'")
        project_columns={r[1] for r in db.execute('PRAGMA table_info(projects)')}
        for column in ('status','status_reason','resume_on'):
            if column not in project_columns:
                default="'active'" if column=='status' else "''"
                db.execute(f"ALTER TABLE projects ADD COLUMN {column} TEXT NOT NULL DEFAULT {default}")
        if 'require_proof' not in project_columns:
            db.execute('ALTER TABLE projects ADD COLUMN require_proof INTEGER NOT NULL DEFAULT 0')
        project_page.add_column(db, project_columns)

    def _migrate_documents(self, db: sqlite3.Connection) -> None:
        if 'project_id' not in {r[1] for r in db.execute('PRAGMA table_info(documents)')}:
            db.execute('''CREATE TABLE documents_v3 (
                id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
                task_id TEXT REFERENCES tasks(id), title TEXT NOT NULL, content TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'document', status TEXT NOT NULL,
                revision INTEGER NOT NULL, version INTEGER NOT NULL,
                source TEXT NOT NULL DEFAULT '{}', source_key TEXT UNIQUE,
                created_by TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL)''')
            db.execute('''INSERT INTO \
documents_v3(id,project_id,task_id,title,content,status,revision,version,created_by,created_at,updated_at)
                SELECT \
d.id,t.project_id,d.task_id,d.title,d.content,d.status,d.revision,d.version,d.created_by,d.created_at,d.updated_at
                FROM documents d JOIN tasks t ON t.id=d.task_id''')
            db.execute('DROP TABLE documents')
            db.execute('ALTER TABLE documents_v3 RENAME TO documents')
        if 'source' not in {r[1] for r in db.execute('PRAGMA table_info(document_revisions)')}:
            db.execute("ALTER TABLE document_revisions ADD COLUMN source TEXT NOT NULL DEFAULT '{}'")
        review_columns={r[1] for r in db.execute('PRAGMA table_info(document_reviews)')}
        if 'request' not in review_columns:
            db.execute('ALTER TABLE document_reviews ADD COLUMN request TEXT')
        if 'answers' not in review_columns:
            db.execute('ALTER TABLE document_reviews ADD COLUMN answers TEXT')
        db.execute('CREATE INDEX IF NOT EXISTS documents_by_task ON documents(task_id,updated_at)')
        db.execute('CREATE INDEX IF NOT EXISTS document_review_queue ON documents(status,updated_at)')
        db.execute('CREATE INDEX IF NOT EXISTS project_knowledge ON documents(project_id,kind,updated_at)')

    def _migrate_artifacts_and_milestones(self, db: sqlite3.Connection) -> None:
        db.execute('''CREATE TABLE IF NOT EXISTS live_releases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,project_id TEXT NOT NULL REFERENCES projects(id),
            commit_sha TEXT NOT NULL,release_id TEXT NOT NULL,covers TEXT NOT NULL,
            reported_by TEXT NOT NULL,reported_at REAL NOT NULL)''')
        db.execute('CREATE INDEX IF NOT EXISTS live_releases_by_project ON live_releases(project_id,commit_sha)')
        if 'voided_at' not in {r[1] for r in db.execute('PRAGMA table_info(live_releases)')}:
            db.execute('ALTER TABLE live_releases ADD COLUMN voided_at REAL')
            db.execute('ALTER TABLE live_releases ADD COLUMN voided_by TEXT')
            db.execute('ALTER TABLE live_releases ADD COLUMN void_reason TEXT')
        if 'removed' not in {r[1] for r in db.execute('PRAGMA table_info(live_releases)')}:
            db.execute("ALTER TABLE live_releases ADD COLUMN removed TEXT NOT NULL DEFAULT '[]'")
        if 'landed' not in {r[1] for r in db.execute('PRAGMA table_info(live_releases)')}:
            db.execute('ALTER TABLE live_releases ADD COLUMN landed TEXT')
        db.execute('''CREATE TABLE IF NOT EXISTS artifacts (
            id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id),
            task_id TEXT REFERENCES tasks(id),document_id TEXT REFERENCES documents(id),
            filename TEXT NOT NULL,mime_type TEXT NOT NULL,sha256 TEXT NOT NULL,
            size INTEGER NOT NULL,content BLOB NOT NULL,source TEXT NOT NULL,
            source_key TEXT UNIQUE,created_by TEXT NOT NULL,created_at REAL NOT NULL)''')
        if 'source' not in {r[1] for r in db.execute('PRAGMA table_info(tasks)')}:
            db.execute("ALTER TABLE tasks ADD COLUMN source TEXT NOT NULL DEFAULT '{}'")
        db.execute('''CREATE TABLE IF NOT EXISTS milestones (
            id TEXT PRIMARY KEY,project_id TEXT REFERENCES projects(id),number INTEGER NOT NULL,
            title TEXT NOT NULL,description TEXT NOT NULL,outcome TEXT NOT NULL,status TEXT NOT NULL,
            target_date TEXT,version INTEGER NOT NULL,created_by TEXT NOT NULL,
            created_at REAL NOT NULL,updated_at REAL NOT NULL,idempotency_key TEXT UNIQUE,
            UNIQUE(project_id,number))''')
        if any(r[1]=='project_id' and r[3] for r in db.execute('PRAGMA table_info(milestones)')):
            db.execute('''CREATE TABLE milestones_v2 (
                id TEXT PRIMARY KEY,project_id TEXT REFERENCES projects(id),number INTEGER NOT NULL,
                title TEXT NOT NULL,description TEXT NOT NULL,outcome TEXT NOT NULL,status TEXT NOT NULL,
                target_date TEXT,version INTEGER NOT NULL,created_by TEXT NOT NULL,
                created_at REAL NOT NULL,updated_at REAL NOT NULL,idempotency_key TEXT UNIQUE,
                UNIQUE(project_id,number))''')
            db.execute('''INSERT INTO \
milestones_v2(id,project_id,number,title,description,outcome,status,target_date,version,created_by,created_at,updated_at,idempotency_key)
                SELECT \
id,project_id,number,title,description,outcome,status,target_date,version,created_by,created_at,updated_at,\
idempotency_key FROM milestones''')
            db.execute('DROP TABLE milestones')
            db.execute('ALTER TABLE milestones_v2 RENAME TO milestones')
        db.execute('''CREATE TABLE IF NOT EXISTS milestone_projects (
            milestone_id TEXT NOT NULL REFERENCES milestones(id) ON DELETE CASCADE,
            project_id TEXT NOT NULL REFERENCES projects(id),
            PRIMARY KEY(milestone_id,project_id))''')
        db.execute(
            'INSERT OR IGNORE INTO milestone_projects(milestone_id,project_id) SELECT id,project_id FROM '
            'milestones WHERE project_id IS NOT NULL'
        )
        db.execute(
            'CREATE INDEX IF NOT EXISTS milestone_projects_by_project ON milestone_projects(project_id,'
            'milestone_id)'
        )
        columns={r[1] for r in db.execute('PRAGMA table_info(tasks)')}
        if 'parent_id' not in columns:
            db.execute('ALTER TABLE tasks ADD COLUMN parent_id TEXT REFERENCES tasks(id)')
        if 'milestone_id' not in columns:
            db.execute('ALTER TABLE tasks ADD COLUMN milestone_id TEXT REFERENCES milestones(id)')
        db.execute('CREATE INDEX IF NOT EXISTS task_parent ON tasks(parent_id,status)')
        db.execute('CREATE INDEX IF NOT EXISTS task_milestone ON tasks(milestone_id,status)')

    def _migrate_task_columns(self, db: sqlite3.Connection) -> None:
        if 'blocker' not in {r[1] for r in db.execute('PRAGMA table_info(tasks)')}:
            db.execute('ALTER TABLE tasks ADD COLUMN blocker TEXT')
        if 'model_selection' not in {r[1] for r in db.execute('PRAGMA table_info(tasks)')}:
            db.execute('ALTER TABLE tasks ADD COLUMN model_selection TEXT')
        if 'cancellation' not in {r[1] for r in db.execute('PRAGMA table_info(tasks)')}:
            db.execute('ALTER TABLE tasks ADD COLUMN cancellation TEXT')
        if 'waiting' not in {r[1] for r in db.execute('PRAGMA table_info(tasks)')}:
            db.execute('ALTER TABLE tasks ADD COLUMN waiting TEXT')

    @staticmethod
    def _migrate_block_dates(db: sqlite3.Connection) -> None:
        rows = db.execute(
            """SELECT id FROM tasks WHERE status='blocked' AND json_valid(blocker)
            AND json_extract(blocker,'$.resolution.owner')='agent'
            AND coalesce(json_extract(blocker,'$.resolution.task_id'),'')=''
            AND json_extract(blocker,'$.check_after') IS NULL
            ORDER BY updated_at,id"""
        ).fetchall()
        now = time.time() if rows else 0.0
        for index, row in enumerate(rows, start=1):
            db.execute(
                "UPDATE tasks SET blocker=json_set(blocker,'$.check_after',?) WHERE id=?",
                (now + BLOCK_DATE_SPREAD_SECONDS * index / len(rows), row[0]),
            )

    def _migrate_block_edges(self, db: sqlite3.Connection) -> None:
        if os.environ.get(BLOCK_EDGE_BACKFILL_ENV) != '1':
            return
        rows = db.execute(
            """SELECT id, project_id, blocker FROM tasks WHERE status='blocked' AND json_valid(blocker)
            AND json_extract(blocker,'$.resolution.owner')!='user'
            AND coalesce(json_extract(blocker,'$.resolution.task_id'),'')!=''
            ORDER BY id"""
        ).fetchall()
        for row in rows:
            self._backfill_block_edge(db, row['id'], row['project_id'], row['blocker'])

    def _backfill_block_edge(self, db: sqlite3.Connection, key: str, project: str, raw_blocker: str) -> None:
        named = json.loads(raw_blocker)['resolution']['task_id'].strip().upper()
        if named == key or not db.execute('SELECT 1 FROM tasks WHERE id=?', (named,)).fetchone():
            return
        if db.execute('SELECT 1 FROM dependencies WHERE task_id=? AND depends_on=?', (key, named)).fetchone():
            return
        graph = wait_graph.edges(db)
        for child, parent in db.execute('SELECT id,parent_id FROM tasks WHERE parent_id IS NOT NULL'):
            graph.setdefault(parent, set()).add(child)
        graph[key].discard(named)
        refusal = f'{named} already waits on {key}' if wait_graph.reaches(graph, named, key) else ''
        if not refusal:
            db.execute('INSERT INTO dependencies VALUES(?,?)', (key, named))
            try:
                self.validate_work_graph(db)
            except Problem as problem:
                db.execute('DELETE FROM dependencies WHERE task_id=? AND depends_on=?', (key, named))
                refusal = f'with the parent/subticket order this would create a completion cycle ({problem.message})'
        if refusal:
            already_logged = db.execute(
                'SELECT 1 FROM events WHERE task_id=? AND kind=?', (key, 'dependency_backfill_skipped')
            ).fetchone()
            if not already_logged:
                self.event(db, key, project, 'dependency_backfill_skipped', 'migration', json.dumps(
                    {'depends_on': named, 'reason': f'Not backfilled: {refusal}'}))
            return
        self.event(db, key, project, 'dependency_added', 'migration', json.dumps(
            {'depends_on': named, 'reason': f'Backfilled the edge for the blocker naming {named}'}))

    def _migrate_priorities(self, db: sqlite3.Connection, previous_schema_version: int) -> None:
        if previous_schema_version < SCHEMA_VERSION_BEFORE_SEARCH_INDEX_REBUILD:
            require(
                not db.execute(
                    "SELECT 1 FROM tasks WHERE typeof(priority) != 'integer' OR priority NOT BETWEEN 0 AND 4 LIMIT "
                    "1"
                ).fetchone(),
                'Cannot migrate invalid legacy task priorities',
                500,
            )
            for row in db.execute('SELECT id,project_id,priority FROM tasks WHERE priority IN (3,4)').fetchall():
                priority = LEGACY_PRIORITIES[row['priority']]
                db.execute('UPDATE tasks SET priority=?,version=version+1 WHERE id=?',(priority,row['id']))
                self.event(db,row['id'],row['project_id'],'priority_migrated','schema-migration',
                           json.dumps({'previous_priority':row['priority'],'priority':priority,'priority_scale':'p0-p3'}))
        for operation in ('INSERT','UPDATE OF priority'):
            name = 'task_priority_insert' if operation == 'INSERT' else 'task_priority_update'
            db.execute(f'''CREATE TRIGGER IF NOT EXISTS {name} BEFORE {operation} ON tasks
                WHEN typeof(NEW.priority) != 'integer' OR NEW.priority NOT BETWEEN 0 AND 3
                BEGIN SELECT RAISE(ABORT, 'priority must be P0 through P3'); END''')

    def _migrate_completed_at(self, db: sqlite3.Connection) -> None:
        if 'completed_at' in {r[1] for r in db.execute('PRAGMA table_info(tasks)')}:
            return
        db.execute('ALTER TABLE tasks ADD COLUMN completed_at REAL')
        for row in db.execute("SELECT id FROM tasks WHERE status='done'").fetchall():
            completed_at = self._legacy_completion_time(db, row['id'])
            if completed_at is not None:
                db.execute('UPDATE tasks SET completed_at=? WHERE id=?', (completed_at, row['id']))

    @staticmethod
    def _legacy_completion_time(db: sqlite3.Connection, task_id: str) -> float | None:
        for event in db.execute(
            "SELECT kind,body,created_at FROM events WHERE task_id=? AND kind IN ('updated',"
            "'review_decided') ORDER BY id DESC",
            (task_id,),
        ):
            try:
                change = json.loads(event['body'])
            except (ValueError, TypeError):
                continue
            if isinstance(change, dict) and (
                (event['kind'] == 'updated' and change.get('status') == 'done')
                or (event['kind'] == 'review_decided' and change.get('to') == 'done')
            ):
                return event['created_at']
        return None

    def _migrate_task_extras(self, db: sqlite3.Connection) -> None:
        db.execute('CREATE INDEX IF NOT EXISTS task_completion ON tasks(status,completed_at,id)')
        db.execute('CREATE INDEX IF NOT EXISTS event_kind_ticket ON events(kind,task_id,id)')
        db.execute('CREATE INDEX IF NOT EXISTS event_project_time ON events(project_id,created_at)')
        db.execute('CREATE INDEX IF NOT EXISTS event_project ON events(project_id,id)')
        if 'complexity' not in {r[1] for r in db.execute('PRAGMA table_info(tasks)')}:
            db.execute('ALTER TABLE tasks ADD COLUMN complexity INTEGER')
        for operation in ('INSERT','UPDATE OF complexity'):
            name = 'task_complexity_insert' if operation == 'INSERT' else 'task_complexity_update'
            db.execute(f'''CREATE TRIGGER IF NOT EXISTS {name} BEFORE {operation} ON tasks
                WHEN NEW.complexity IS NOT NULL AND (typeof(NEW.complexity) != 'integer' OR NEW.complexity NOT \
BETWEEN 1 AND 10)
                BEGIN SELECT RAISE(ABORT, 'complexity must be an integer from 1 to 10 or null'); END''')
        for column in SCORE_INPUT_CHOICES:
            if column not in {r[1] for r in db.execute('PRAGMA table_info(tasks)')}:
                db.execute(f'ALTER TABLE tasks ADD COLUMN {column} INTEGER')
        if 'recovery_checkpoint' not in {r[1] for r in db.execute('PRAGMA table_info(tasks)')}:
            db.execute('ALTER TABLE tasks ADD COLUMN recovery_checkpoint TEXT')
        for column in ('review_reason','review_question'):
            if column not in {r[1] for r in db.execute('PRAGMA table_info(tasks)')}:
                db.execute(f'ALTER TABLE tasks ADD COLUMN {column} TEXT')

    def _migrate_schedules(self, db: sqlite3.Connection) -> None:
        db.execute('''CREATE TABLE IF NOT EXISTS schedules (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES projects(id),
            number INTEGER NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            acceptance TEXT NOT NULL,
            priority INTEGER NOT NULL DEFAULT 2,
            labels TEXT NOT NULL DEFAULT '[]',
            work_type TEXT NOT NULL DEFAULT 'planned',
            complexity INTEGER,
            recurrence TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'enabled',
            enabled INTEGER NOT NULL DEFAULT 1,
            next_run_at REAL,
            last_run_at REAL,
            last_task_id TEXT REFERENCES tasks(id),
            version INTEGER NOT NULL DEFAULT 1,
            created_by TEXT NOT NULL,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            idempotency_key TEXT UNIQUE,
            UNIQUE(project_id, number))''')
        db.execute('CREATE INDEX IF NOT EXISTS schedules_due ON schedules(status, next_run_at)')

    def _migrate_search_index(self, db: sqlite3.Connection, previous_schema_version: int) -> None:
        db.execute('''CREATE VIRTUAL TABLE IF NOT EXISTS search_index USING fts5(
            kind UNINDEXED,
            entity_id UNINDEXED,
            project_id UNINDEXED,
            task_id UNINDEXED,
            document_id UNINDEXED,
            doc_kind UNINDEXED,
            author UNINDEXED,
            created_at UNINDEXED,
            title,
            body
        )''')
        keys_created = ensure_search_keys(db)
        if (
            keys_created
            or previous_schema_version < SEARCH_INDEX_SCHEMA_VERSION
            or not db.execute('SELECT 1 FROM search_index LIMIT 1').fetchone()
        ):
            rebuild_search_index(db)

    def migrate_backlog_status(self, db: sqlite3.Connection) -> None:
        for row in db.execute('SELECT id,project_id FROM tasks WHERE status=?', (LEGACY_NEEDS_SPEC,)).fetchall():
            db.execute('UPDATE tasks SET status=?,version=version+1 WHERE id=?', (NEEDS_SPEC, row['id']))
            self.event(db, row['id'], row['project_id'], 'status_migrated', 'schema-migration',
                       json.dumps({'previous_status': LEGACY_NEEDS_SPEC, 'status': NEEDS_SPEC}))

    def migrate_missing_completion_times(self, db: sqlite3.Connection) -> None:
        for row in db.execute("""SELECT id,project_id,updated_at FROM tasks WHERE status='done' AND completed_at IS NULL
                AND NOT EXISTS (SELECT 1 FROM events e WHERE e.task_id=tasks.id AND \
e.kind='completed_at_unknown')""").fetchall():
            self.event(
                db,
                row['id'],
                row['project_id'],
                'completed_at_unknown',
                'schema-migration',
                json.dumps(
                    {
                        'reason': 'BENCH-120',
                        'note': 'Legacy import with no completion event; lists use updated_at',
                        'updated_at': row['updated_at'],
                    }
                ),
            )

    def migrate_overwritten_review_results(self, db: sqlite3.Connection) -> None:
        for row in db.execute(
            'SELECT id,project_id,created_by,title,description,acceptance FROM tasks WHERE result=?', (APPROVAL_RESULT,)
        ).fetchall():
            original = ''
            for event in db.execute(
                "SELECT body FROM events WHERE task_id=? AND kind='updated' ORDER BY id DESC", (row['id'],)
            ):
                try:
                    candidate = json.loads(event['body']).get('result')
                except (ValueError, AttributeError):
                    continue
                if isinstance(candidate, str) and candidate.strip() and candidate != APPROVAL_RESULT:
                    original = candidate
                    break
            if not original:
                continue
            now = time.time()
            db.execute(
                'UPDATE tasks SET result=?,version=version+1,updated_at=? WHERE id=?', (original, now, row['id'])
            )
            body_text = '\n'.join(
                part for part in (row['description'], row['acceptance'], original) if part and part.strip()
            )
            index_search_item(
                db,
                'tasks',
                row['id'],
                row['project_id'],
                row['id'],
                '',
                '',
                row['created_by'],
                now,
                row['title'],
                body_text,
            )
            self.event(
                db,
                row['id'],
                row['project_id'],
                'result_restored',
                'schema-migration',
                json.dumps({'reason': 'BENCH-116', 'replaced': APPROVAL_RESULT}),
            )
            LOG.info('BENCH-116: restored result of %s', row['id'])

    def migrate_credentials(self, db: sqlite3.Connection) -> None:
        if AUTHOR_SIGNED_IN not in {r[1] for r in db.execute('PRAGMA table_info(events)')}:
            db.execute(f'ALTER TABLE events ADD COLUMN {AUTHOR_SIGNED_IN} INTEGER NOT NULL DEFAULT 0')
        if 'created_by_authenticated' not in {r[1] for r in db.execute('PRAGMA table_info(tasks)')}:
            db.execute('ALTER TABLE tasks ADD COLUMN created_by_authenticated INTEGER NOT NULL DEFAULT 0')
        if 'claim_owner_authenticated' not in {r[1] for r in db.execute('PRAGMA table_info(tasks)')}:
            db.execute('ALTER TABLE tasks ADD COLUMN claim_owner_authenticated INTEGER')
        if 'updated_by' not in {r[1] for r in db.execute('PRAGMA table_info(tasks)')}:
            db.execute('ALTER TABLE tasks ADD COLUMN updated_by TEXT')
        if 'text_edited_by' not in {r[1] for r in db.execute('PRAGMA table_info(tasks)')}:
            db.execute('ALTER TABLE tasks ADD COLUMN text_edited_by TEXT')
            db.execute('ALTER TABLE tasks ADD COLUMN text_edited_by_authenticated INTEGER')
        db.execute('''CREATE TABLE IF NOT EXISTS agent_tokens (
            id TEXT PRIMARY KEY, agent TEXT NOT NULL, scope TEXT NOT NULL, label TEXT NOT NULL,
            token_hash TEXT NOT NULL UNIQUE, created_by TEXT NOT NULL, created_at REAL NOT NULL,
            last_used_at REAL, revoked_at REAL, revoked_by TEXT)''')
        token_columns = {row['name'] for row in db.execute('PRAGMA table_info(agent_tokens)')}
        if 'capabilities' not in token_columns:
            db.execute('ALTER TABLE agent_tokens ADD COLUMN capabilities TEXT')
        db.execute('''CREATE TABLE IF NOT EXISTS human_sessions (
            session_hash TEXT PRIMARY KEY, credential_digest TEXT NOT NULL,
            created_at REAL NOT NULL, expires_at REAL NOT NULL)''')
        db.execute('''CREATE TABLE IF NOT EXISTS auth_cutover (
            id INTEGER PRIMARY KEY CHECK (id = 1), authenticated_since REAL NOT NULL, mode TEXT NOT NULL)''')
        db.execute('''CREATE TABLE IF NOT EXISTS unauthenticated_writes (
            actor TEXT NOT NULL, method TEXT NOT NULL, route TEXT NOT NULL, count INTEGER NOT NULL,
            first_seen REAL NOT NULL, last_seen REAL NOT NULL, PRIMARY KEY(actor,method,route))''')
        db.execute('''CREATE TABLE IF NOT EXISTS request_auth_daily (
            day TEXT PRIMARY KEY, authenticated INTEGER NOT NULL DEFAULT 0,
            unauthenticated INTEGER NOT NULL DEFAULT 0)''')

    def write_okr_history(self, body: dict, now: float | None = None) -> int:
        with self.transaction() as db:
            ensure_okr_history_table(db)
            return upsert_rows(db, body.get('rows'), time.time() if now is None else now)

    def read_okr_history(self, metric: str | None = None) -> list:
        with self.connect() as db:
            ensure_okr_history_table(db)
            rows = list_rows(db, metric)
            if metric is None or metric in MCP_METRICS:
                found = [row for row in daily_rows(db, time.time()) if metric in (None, row['metric'])]
                rows = sorted(rows + found,
                              key=lambda row: (row['metric'], row['sampled_at']))
            return rows

    def record_mcp_call(self, data: object, actor: str) -> dict:
        with self.transaction() as db:
            return record_calls(db, data, actor)

    def begin_restart(self, service: str, process_started_at: float, booted_at: float | None) -> dict:
        with self.transaction() as db:
            restart = restart_start(db, service, process_started_at, booted_at)
            write_restart(db, {**restart, 'ready_at': None, 'end_event': None}, service)
            return restart

    def record_restart(self, data: object, actor: str) -> dict:
        restart = validate_restart(data)
        with self.transaction() as db:
            return write_restart(db, restart, actor)

    def restarts(self, days: int, now: float | None = None) -> dict:
        with self.connect() as db:
            return restart_report(db, time.time() if now is None else now, days)

    def agent_completion(self, days: int, now: float | None = None) -> dict:
        with self.connect() as db:
            return completion_report(db, time.time() if now is None else now, days, HUMAN_ACTOR)

    def idea_to_live(self, now: float | None = None) -> dict:
        with self.connect() as db:
            return idea_to_live_report(db, time.time() if now is None else now)

    def waiting_on_kevin(self, now: float | None = None) -> dict:
        with self.connect() as db:
            return waiting_on_kevin_report(db, time.time() if now is None else now)

    def asks_of_kevin(self, now: float | None = None) -> dict:
        with self.connect() as db:
            ensure_okr_history_table(db)
            return asks_of_kevin_report(db, time.time() if now is None else now)

    def rework_rate(self, now: float | None = None) -> dict:
        with self.connect() as db:
            return rework_report(db, time.time() if now is None else now)

    def shipped_per_day(self, now: float | None = None) -> dict:
        with self.connect() as db:
            return shipped_per_day_report(db, time.time() if now is None else now)

    def claude_usage(self, now: float | None = None) -> dict:
        with self.connect() as db:
            return claude_usage_report(db, time.time() if now is None else now)

    def create_boardroom_record(
            self, kind: str, subject_key: str | None, body: dict, actor: str, supersedes: str | None = None,
    ) -> dict:
        require(kind not in DEDICATED_KINDS,
                f'{kind} records are written by their own methods, not the generic record path', 400)
        with self.transaction() as db:
            validate_record(kind, subject_key, body)
            check_decision_slot(db, kind, subject_key, supersedes)
            if supersedes is not None:
                require_same_kind(db, supersedes, kind)
                retire_superseded(db, supersedes)
            record_id = insert_record(db, kind, subject_key, body, actor)
            if supersedes is not None:
                link_superseded(db, supersedes, record_id)
            self.event(db, None, None, 'boardroom_record_created', actor,
                       json.dumps({'id': record_id, 'kind': kind, 'supersedes': supersedes}, sort_keys=True))
            row = db.execute('SELECT * FROM boardroom_records WHERE id=?', (record_id,)).fetchone()
            return record_view(row)

    def list_open_asks(self, human: bool, seen_by_kevin: bool = False) -> list[dict]:
        require(human, 'Only Kevin can read open Asks', 403)
        with self.transaction() as db:
            asks = open_asks(db)
            if seen_by_kevin:
                record_shown(db, asks)
            return asks

    def mark_question_shown(self, ask_id: str) -> dict:
        with self.transaction() as db:
            record_shown(db, [view for view in next_question(confirmed_questions(db)) if view['id'] == ask_id])
        return {'id': ask_id}

    def create_ask(self, body: dict, actor: str, supersedes: str | None = None) -> dict:
        with self.transaction() as db:
            validate_ask(body)
            version = 1
            if supersedes is not None:
                version = json.loads(live_ask_row(db, supersedes)['body'])['version'] + 1
            record_id = insert_record(db, 'ask', None, {**body, 'version': version}, actor)
            if supersedes is not None:
                retire_superseded(db, supersedes)
                link_superseded(db, supersedes, record_id)
            row = db.execute('SELECT * FROM boardroom_records WHERE id=?', (record_id,)).fetchone()
            return record_view(row)

    def resolve_ask(self, ask_id: str, version: int, outcome: str, actor: str, human: bool) -> dict:
        return self.resolve_request(AskResolution(ask_id, version, outcome, actor), human)

    def resolve_request(self, request: AskResolution, human: bool) -> dict:
        require(human, 'Only Kevin can resolve an Ask', 403)
        return self.record_ask_resolution(request, None)

    def approve_ask_from_telegram(self, request: AskResolution, telegram_user_id: str) -> dict:
        return self.record_ask_resolution(request, telegram_user_id)

    def carry_over_kevin_holds(self, db: sqlite3.Connection) -> None:
        if db.execute('SELECT 1 FROM one_off_migrations WHERE name=?', (CARRY_OVER_MIGRATION,)).fetchone():
            return
        blocked, parked = unrecorded_holds(db), parked_stops(db)
        for row in blocked:
            record = hold_record(SWEEP_ACTOR, time.time())
            db.execute('UPDATE tasks SET kevin_hold=?,version=version+1 WHERE id=?', (record, row['id']))
            body = json.dumps({'kevin_hold': True, 'via': 'carried over'})
            self.event(db, row['id'], row['project_id'], 'updated', SWEEP_ACTOR, body)

        for row, blocker in parked:
            now = time.time()
            labels = [label for label in json.loads(row['labels']) if label != PAUSED_LABEL]
            columns = {'blocker': json.dumps(blocker, sort_keys=True), 'kevin_hold': hold_record(SWEEP_ACTOR, now),
                       'labels': json.dumps(labels)}
            self.change_status(db, row['id'], StatusChange('blocked', SWEEP_ACTOR, now, columns))
            body = json.dumps({'status': 'blocked', 'blocker': blocker, 'labels': labels, 'kevin_hold': True,
                               'via': 'carried over'})
            self.event(db, row['id'], row['project_id'], 'updated', SWEEP_ACTOR, body)
        detail = json.dumps({'held': [row['id'] for row in blocked] + [row['id'] for row, _ in parked]})
        db.execute('INSERT INTO one_off_migrations(name,ran_at,detail) VALUES(?,?,?)',
                   (CARRY_OVER_MIGRATION, time.time(), detail))

    def place_kevin_hold(self, data: dict, actor: str) -> dict:
        blocker = hold_blocker(data)
        with self.transaction() as db:
            task = self.task(db, string(data, 'task_id', required=True, limit=100).upper())
            key = task['id']
            require(task['status'] not in TERMINAL, f'{key} is {task["status"]}, so there is nothing to hold', 409)
            if task['kevin_hold']:
                return task
            question_id = open_question_id(db, key)
            if question_id is not None:
                reason = STOPPED_REASON
                self.close_question(db, question_id, QuestionClosure(actor, f'Question {question_id} withdrawn: '
                                                                    f'{reason}', reason))
            now = time.time()
            columns = {'blocker': json.dumps(blocker, sort_keys=True), 'kevin_hold': hold_record(actor, now)}
            self.change_status(db, key, StatusChange('blocked', actor, now, columns))
            self.event(db, key, task['project_id'], 'updated', actor, json.dumps(
                {'status': 'blocked', 'blocker': blocker, 'previous_blocker': task['blocker'], 'kevin_hold': True}))
            return self.task(db, key)

    def lift_kevin_hold(self, data: dict, actor: str) -> dict:
        with self.transaction() as db:
            task = self.task(db, string(data, 'task_id', required=True, limit=100).upper())
            require_current_version(data.get('version'), task['version'])
            if not task['kevin_hold']:
                return task
            now = time.time()
            db.execute(
                'UPDATE tasks SET kevin_hold=NULL,version=version+1,updated_at=?,updated_by=? WHERE id=?',
                (now, actor, task['id']),
            )
            self.event(db, task['id'], task['project_id'], 'kevin_hold_lifted', actor, '{}')
            return self.task(db, task['id'])

    def file_question(self, body: dict, actor: str, bearer_id: str, bearer_agent: str, claim_token: str) -> dict:
        require(bearer_id != '', 'Filing a question needs a bearer token', 403)
        with self.transaction() as db:
            claim_owner = require_filing_claim(db, str(body.get('task_id', '')), claim_token, time.time())
            question_body = validate_question(body)
            decided = matching_decision(db, question_body['task_id'], question_body['what'])
            require(decided is None, f'Kevin already decided this: {decided and decided["outcome"]}', 409)
            require(not recently_withdrawn_same_question(db, question_body, time.time()),
                    'This question was withdrawn within the last 7 days; file it with a new reason', 409)
            owners = ticket_claim_owners(db, question_body['task_id'], claim_owner)
            require(all(usable_agent_name(name) for name in [bearer_agent, *owners]),
                    'Filing a question needs agent names that identify the agent', 403)
            filer = {'token_id': bearer_id, 'agent': bearer_agent, 'claim_owners': owners}
            question = file_question(db, question_body, actor, filer)
            self.block_ticket_for_question(db, question['body']['task_id'], question['id'], actor)
            return question

    def withdraw_question(self, ask_id: str, actor: str, bearer_id: str | None, reason: str) -> dict:
        with self.transaction() as db:
            if bearer_id is not None:
                filer = filer_identity(db, ask_id)
                require(bearer_id != '' and bearer_id == filer['token_id'],
                        'Only the agent that filed the question can withdraw it', 403)
            self.close_question(db, ask_id, QuestionClosure(actor, f'Question {ask_id} withdrawn: {reason}', reason))
        return {'id': ask_id, 'status': 'withdrawn', 'reason': reason}

    def withdraw_stale_questions(self, now: float | None = None) -> list[str]:
        moment = time.time() if now is None else now
        with self.connect() as db:
            candidates = unconfirmed_question_ids(db, moment)
        return [ask_id for ask_id in candidates if self.withdraw_unconfirmed_question(ask_id, moment)]

    def withdraw_unconfirmed_question(self, ask_id: str, now: float) -> bool:
        with self.transaction() as db:
            if ask_id not in unconfirmed_question_ids(db, now):
                return False
            reason = 'nobody confirmed this needs Kevin'
            self.close_question(db, ask_id, QuestionClosure('system', f'Question {ask_id} withdrawn: {reason}', reason))
        return True

    def take_lapsed_recommendations(self, now: float | None = None) -> list[str]:
        moment = time.time() if now is None else now
        with self.transaction() as db:
            lapsed = lapsed_questions(db, moment)
            for view in lapsed:
                self.take_recommendation(db, view['id'], view['body'])
        return [view['id'] for view in lapsed]

    def take_recommendation(self, db: sqlite3.Connection, ask_id: str, question: dict) -> None:
        outcome = question['recommendation']
        resolve_ask(db, AskResolution(ask_id, question['version'], outcome, 'system'))
        payload = {'ask': ask_id, 'version': question['version'], 'outcome': outcome, 'unanswered': True}
        self.event(db, None, None, 'ask_resolved', 'system', json.dumps(payload, sort_keys=True))
        comment = f'No answer in 3 days; taking the recommendation: {outcome}'
        if answer_holds_ticket(question, outcome) and self.blocked_for_question(db, question['task_id'], ask_id):
            self.hold_refused_ticket(db, question['task_id'], comment, 'system')
        self.close_question(db, ask_id, QuestionClosure('system', comment))

    def close_question(self, db: sqlite3.Connection, ask_id: str, closure: QuestionClosure) -> str:
        body = json.loads(live_ask_row(db, ask_id)['body'])
        require(is_question(body), f'Ask {ask_id} is not a question', 409)
        task_id = body['task_id']
        if closure.withdraw_reason is not None:
            withdraw_question_record(db, ask_id, closure.actor, closure.withdraw_reason)
        self.event(db, task_id, self.project_of(db, task_id), 'comment', closure.actor, closure.comment)
        if self.release_ticket_for_question(db, task_id, ask_id, closure.actor):
            self.event(db, task_id, self.project_of(db, task_id), 'updated', closure.actor,
                       json.dumps({'status': NEEDS_SPEC}))
        return task_id

    def settle_open_question(self, db: sqlite3.Connection, task_id: str, actor: str, settle: bool, old: dict) -> dict:
        question_id = open_question_id(db, task_id)
        if question_id is None:
            return old
        require(settle, f'Ticket waits on question {question_id}; Kevin answers it in Telegram', 409)
        reason = SETTLED_REASON
        comment = f'Question {question_id} withdrawn: {reason}'
        self.close_question(db, question_id, QuestionClosure(actor, comment, reason))
        return self.task(db, task_id)

    def add_decision(self, body: dict, actor: str, human: bool, telegram_user_id: str | None) -> dict:
        decision = validate_decision(body)
        with self.transaction() as db:
            self.task(db, decision['task_id'])
            record_id = record_decision(db, decision, actor, None)
            self.note_requested_changes(db, decision, actor)
            self.event(db, decision['task_id'], self.project_of(db, decision['task_id']), 'comment', actor,
                       f'Kevin decided: {decision["what"]} -> {decision["outcome"]}')
            return {'id': record_id, 'created_by': actor, 'human': human, 'telegram_user_id': telegram_user_id,
                    **decision}

    def note_requested_changes(self, db: sqlite3.Connection, decision: dict, actor: str) -> None:
        if holds_ticket(decision):
            self.record_send_back(db, decision, actor)

    def record_send_back(self, db: sqlite3.Connection, decision: dict, actor: str) -> None:
        task_id = decision['task_id']
        self.event(db, task_id, self.project_of(db, task_id), CHANGES_DECIDED, actor, json.dumps(decision))

    def note_answer(self, db: sqlite3.Connection, answer: dict, actor: str) -> None:
        if not answer_approves(answer):
            self.record_send_back(db, {**answer, 'closes': False}, actor)

    def pending_questions(self) -> dict:
        with self.transaction() as db:
            items = pending_questions(db, time.time())
        return {'items': items, 'count': len(items)}

    def confirm_question(self, ask_id: str, data: dict, bearer_id: str, bearer_agent: str, actor: str) -> dict:
        with self.transaction() as db:
            confirmation = confirm_question(db, ask_id, data, Confirmer(bearer_id, bearer_agent, actor))
            question = json.loads(live_ask_row(db, ask_id)['body'])
            if not self.blocked_for_question(db, question['task_id'], ask_id):
                return confirmation
            if confirmation['body']['decision'] == 'confirm':
                self.set_question_blocker(
                    db, question['task_id'], ask_id, ('user', f'Answer question {ask_id} in Telegram'), actor,
                )
            else:
                self.hand_back_declined_question(db, question['task_id'], ask_id, confirmation['body'], actor)
            return confirmation

    def blocked_for_question(self, db: sqlite3.Connection, task_id: str, ask_id: str) -> bool:
        row = db.execute(
            "SELECT 1 FROM tasks WHERE id = ? AND status = 'blocked' AND json_extract(blocker, '$.reason') LIKE ?",
            (task_id, f'%{ask_id}%'),
        ).fetchone()
        return row is not None

    def hand_back_declined_question(self, db: sqlite3.Connection, task_id: str, ask_id: str,
                                    decline: dict, actor: str) -> None:
        now = time.time()
        if self.blocked_for_question(db, task_id, ask_id):
            self.change_status(db, task_id, StatusChange(NEEDS_SPEC, actor, now))
        project = self.project_of(db, task_id)
        self.event(db, task_id, project, 'comment', actor, f"Question {ask_id} declined: {decline['reason']}")

    def block_ticket_for_question(self, db: sqlite3.Connection, task_id: str, ask_id: str, actor: str) -> None:
        labels = self.task(db, task_id)['labels']
        kept = [label for label in labels if label != QUESTION_PENDING_LABEL]
        db.execute('UPDATE tasks SET labels=? WHERE id=?', (json.dumps(kept), task_id))
        self.set_question_blocker(
            db, task_id, ask_id, ('agent', f'Waiting for a second agent to confirm question {ask_id}'), actor,
        )

    def set_question_blocker(self, db: sqlite3.Connection, task_id: str, ask_id: str, waiting: tuple[str, str],
                             actor: str) -> None:
        owner, action = waiting
        blocker = validate_blocker({
            'cause': 'user_input',
            'reason': f'Waiting on Kevin: {ask_id}',
            'resolution': {'owner': owner, 'action': action},
        })
        now = time.time()
        columns = {'blocker': json.dumps(blocker, sort_keys=True)}
        require(
            not kevin_standing_block_at(db, task_id),
            f'Kevin put {task_id} on hold for himself, so a question cannot take its place',
            403,
            LEAVE_FOR_KEVIN,
        )
        self.change_status(db, task_id, StatusChange('blocked', actor, now, columns))
        project = db.execute('SELECT project_id FROM tasks WHERE id = ?', (task_id,)).fetchone()['project_id']
        self.event(db, task_id, project, 'updated', actor, json.dumps({'status': 'blocked', 'question': ask_id}))

    def apply_question_answer(self, db: sqlite3.Connection, ask_id: str, outcome: str, actor: str) -> None:
        question = json.loads(live_ask_row(db, ask_id)['body'])
        ticket = db.execute(
            'SELECT id, project_id, version FROM tasks WHERE id = ?', (question['task_id'],),
        ).fetchone()
        if ticket is None or not self.blocked_for_question(db, ticket['id'], ask_id):
            return
        stated = states_effects(question)
        effect = answer_effect(question, outcome)
        answered = answer_line(effect, outcome) if stated else f'Kevin answered: {outcome}'
        if answer_holds_ticket(question, outcome):
            self.hold_refused_ticket(db, ticket['id'], answered, actor)
        self.close_question(db, ask_id, QuestionClosure(actor, answered))
        if completes_a_step(question, outcome):
            released = self.task(db, ticket['id'])
            body = step_answer(ask_id, question, outcome, released['version'])
            self.event(db, ticket['id'], ticket['project_id'], STEP_ANSWERED, actor, json.dumps(body, sort_keys=True))

    def hold_refused_ticket(self, db: sqlite3.Connection, task_id: str, reason: str, actor: str) -> None:
        now = time.time()
        blocker = hold_blocker({'reason': reason})
        columns = {'blocker': json.dumps(blocker, sort_keys=True), 'kevin_hold': hold_record(actor, now)}
        self.change_status(db, task_id, StatusChange('blocked', actor, now, columns))
        body = json.dumps({'status': 'blocked', 'blocker': blocker, 'kevin_hold': True})
        self.event(db, task_id, self.project_of(db, task_id), 'updated', actor, body)

    def release_ticket_for_question(self, db: sqlite3.Connection, task_id: str, ask_id: str,
                                    actor: str) -> bool:
        if not ticket_waits_on_question(db, task_id, ask_id):
            return False
        self.change_status(db, task_id, StatusChange(NEEDS_SPEC, actor, time.time()))
        return True

    def project_of(self, db: sqlite3.Connection, task_id: str) -> str:
        return db.execute('SELECT project_id FROM tasks WHERE id = ?', (task_id,)).fetchone()['project_id']

    def return_ticket_to_agent(self, task_id: str, ask_id: str, actor: str) -> None:
        with self.transaction() as db:
            if self.release_ticket_for_question(db, task_id, ask_id, actor):
                body = json.dumps({'status': NEEDS_SPEC})
                self.event(db, task_id, self.project_of(db, task_id), 'updated', actor, body)

    def ask_is_question(self, ask_id: str) -> bool:
        with self.connect() as db:
            row = db.execute("SELECT body FROM boardroom_records WHERE id = ? AND kind = 'ask'", (ask_id,)).fetchone()
            return row is not None and is_question(json.loads(row['body']))

    def record_ask_resolution(self, request: AskResolution, telegram_user_id: str | None) -> dict:
        with self.transaction() as db:
            if telegram_user_id is None:
                refuse_web_answer_to_question(db, request.ask_id)
            require(live_ask_row(db, request.ask_id)['status'] != 'withdrawn', 'This question was withdrawn', 409)
            resent = answered_before(db, request.ask_id, request.version)
            record = resolve_ask(db, request)
            payload = {'ask': request.ask_id, 'version': request.version, 'outcome': request.outcome}
            if telegram_user_id is not None:
                payload['telegram_user_id'] = telegram_user_id
            self.event(db, None, None, 'ask_resolved', request.actor, json.dumps(payload, sort_keys=True))
            question = json.loads(live_ask_row(db, request.ask_id)['body'])
            if is_question(question):
                decision = {'task_id': question['task_id'], 'what': question['what'], 'outcome': request.outcome}
                if states_effects(question):
                    decision['effect'] = answer_effect(question, request.outcome)
                if telegram_user_id is not None and not decision_recorded_for(db, request.ask_id):
                    record_decision(db, decision, request.actor, request.ask_id)
                    self.note_answer(db, decision, request.actor)
                if not resent:
                    self.apply_question_answer(db, request.ask_id, request.outcome, request.actor)
        return record

    def close_thread(self, thread: str, memory_diff: list[str], no_changes: bool, actor: str) -> dict:
        body = thread_close_body(thread, memory_diff, no_changes)
        with self.transaction() as db:
            missing = missing_record_ids(db, memory_diff)
            require(not missing, f'memory_diff names records that do not exist: {", ".join(missing)}', 400)
            require_open_thread(db, thread)
            record_id = insert_record(db, 'thread_close', thread, body, actor)
            self.event(db, None, None, 'thread_closed', actor,
                       json.dumps({'id': record_id, 'thread': thread, 'flagged': body['flagged']}, sort_keys=True))
            return record_view(db.execute('SELECT * FROM boardroom_records WHERE id=?', (record_id,)).fetchone())

    def open_thread(self, thread: str, title: str, actor: str) -> dict:
        with self.transaction() as db:
            record_id = open_thread_record(db, thread, title, actor)
            self.event(db, None, None, 'thread_opened', actor,
                       json.dumps({'id': record_id, 'thread': thread}, sort_keys=True))
            return thread_view(db, thread)

    def post_to_thread(self, thread: str, body: dict, actor: str) -> dict:
        require(isinstance(body, dict), 'body must be an object')
        with self.transaction() as db:
            record_id = post_record(db, thread, body, actor)
            self.event(db, None, None, 'thread_posted', actor,
                       json.dumps({'id': record_id, 'thread': thread}, sort_keys=True))
            return record_view(db.execute('SELECT * FROM boardroom_records WHERE id=?', (record_id,)).fetchone())

    def read_thread(self, thread: str) -> dict:
        with self.connect() as db:
            return thread_view(db, thread)

    def flagged_closes(self) -> list[dict]:
        with self.connect() as db:
            return flagged_thread_closes(db)

    def role_documents(self, role: str, actor: str) -> dict:
        return ensure_role_documents(self, role, actor)

    def write_role_memory(self, role: str, content: str, actor: str) -> dict:
        return write_role_memory(self, role, content, actor)

    def record_run(self, data: dict, actor: str) -> dict:
        row = validate_run(data, actor)
        with self.transaction() as db:
            return insert_run(db, row)

    def record_usage_row(self, data: dict, actor: str, now: float | None = None) -> tuple[int, dict]:
        moment = time.time() if now is None else now
        row = validate_usage_row(data, actor, moment)
        with self.transaction() as db:
            result = record_usage_row(db, row, moment)
        if actor == BULLPEN:
            self.check_usage_caps(moment)
        return result

    def record_spend_rows(self, body: dict, now: float | None = None) -> int:
        with self.transaction() as db:
            moment = time.time() if now is None else now
            record_counters(db, body.get('counters', []), moment)
            written = record_spend_rows(db, body.get('rows'), moment)
        self.check_usage_caps(moment)
        return written

    def record_tool_weeks(self, body: dict, now: float | None = None) -> int:
        with self.transaction() as db:
            return record_tool_weeks(db, body.get('weeks'), time.time() if now is None else now)

    def spend(self, now: float | None = None) -> dict:
        with self.connect() as db:
            moment = time.time() if now is None else now
            return {**spend_report(db, moment), 'counters': counter_report(db, moment),
                    'tool_weeks': tool_week_report(db)}

    def usage_report(self, reporter: str | None, query: dict, now: float | None = None) -> dict:
        with self.connect() as db:
            return usage_report(db, reporter, query, time.time() if now is None else now)

    def check_usage_caps(self, moment: float) -> None:
        evaluate_caps_safely(self.transaction, moment)

    def daily_usage(self, reporter: str | None, query: dict, now: float | None = None) -> dict:
        with self.connect() as db:
            return daily_usage_report(db, reporter, query, time.time() if now is None else now)

    def usage_caps(self, now: float | None = None) -> dict:
        with self.connect() as db:
            return cap_report(db, time.time() if now is None else now)

    def set_usage_cap(self, data: dict, actor: str, now: float | None = None) -> dict:
        moment = time.time() if now is None else now
        with self.transaction() as db:
            set_cap(db, data, actor, moment)
            self.event(db, None, None, 'usage_cap_set', actor, json.dumps(data, sort_keys=True))
            return cap_report(db, moment)

    def sync_changes(self, cursor: str | None, limit: str | None = None) -> dict:
        position, size = decode_cursor(cursor), page_limit(limit)
        with self.connect() as db:
            db.execute('BEGIN')
            task_rows = changed_task_ids(db, position['task'], size)
            events = new_events(db, position['event'], size)
            runs = new_runs(db, position['run'], size)
            more = any(len(rows) > size for rows in (task_rows, events, runs))
            task_rows, events, runs = task_rows[:size], events[:size], runs[:size]
            tasks = [self.task(db, row['id'], lean=True) for row in task_rows]
        if task_rows:
            position['task'] = [task_rows[-1]['updated_at'], task_rows[-1]['id']]
        if events:
            position['event'] = events[-1]['id']
        if runs:
            position['run'] = [runs[-1]['recorded_at'], runs[-1]['agent'], runs[-1]['run_key']]
        return {'tasks': tasks, 'events': events, 'runs': runs, 'cursor': encode_cursor(position), 'more': more}

    def run_minutes(self, now: float | None = None) -> dict:
        with self.connect() as db:
            return minutes_report(db, time.time() if now is None else now)

    def run_summary(self) -> list[dict]:
        with self.connect() as db:
            return run_summary(db)

    def boardroom_summary(self, human: bool = False) -> dict:
        require(human, 'Only Kevin can read the Boardroom summary', 403)
        with self.connect() as db:
            return initiative_summary(db)

    def search_boardroom_records(
            self, kind: str | None = None, subject_key: str | None = None, include_superseded: bool = False,
    ) -> list[dict]:
        with self.connect() as db:
            return search_records(db, kind, subject_key, include_superseded)

    @cached_property
    def report_cache(self) -> ReportCache:
        return ReportCache()

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=15, factory=Connection)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA busy_timeout=15000')
        return db

    def frozen(self) -> bool:
        state=self.path.with_name('agent-backend.json')
        return state.exists() and json.loads(state.read_text()).get('mode') in ('frozen','retired')

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        db = self.connect()
        operation = transaction_operation()
        locked_at = None
        try:
            db.execute('BEGIN IMMEDIATE')
            locked_at = time.monotonic()
            require(
                not self.frozen(),
                'Local writes are frozen for NAS onboarding. Use the authoritative deployed service after cutover.',
                503,
            )
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()
            held = time.monotonic() - locked_at if locked_at is not None else 0.0
            if held > SLOW_WRITE_SECONDS:
                LOG.warning('Slow write transaction: %s held the database lock for %d ms', operation, held * 1000)

    def event(
            self, db: sqlite3.Connection, task: str | None, project: str | None, kind: str, *details: str,
            reply: int | None = None
    ) -> int:
        require_event_kind(kind)
        actor, body = details
        now = time.time()
        event_id = db.execute(
            'INSERT INTO events(task_id,project_id,kind,actor,body,reply_to,created_at) VALUES(?,?,?,?,?,?,?)',
            (task, project, kind, actor, body, reply, now),
        ).lastrowid
        if kind == 'comment' and task:
            t_row = db.execute('SELECT title FROM tasks WHERE id=?', (task,)).fetchone()
            index_search_item(
                db,
                'comments',
                f'comment:{event_id}',
                project,
                task,
                '',
                '',
                actor,
                now,
                t_row['title'] if t_row else task,
                body,
            )
        return event_id

    def search_content(self, filters: dict | None = None) -> dict:
        filters = filters or {}
        raw_q = filters.get('q') if 'q' in filters else filters.get('query', '')
        q = string({'q': raw_q if raw_q is not None else ''}, 'q', required=True, limit=500)
        tokens = [tok for tok in re.findall(r'\w+', unicodedata.normalize('NFC', q)) if tok.strip('_')]
        require(bool(tokens), 'Search query must contain at least one alphanumeric token')
        fts_query = ' AND '.join(f'"{tok}"*' for tok in tokens[:24])

        project_id = string(filters, 'project_id', required=False, limit=32) if filters.get('project_id') else None
        selected_kinds = self._search_kinds(filters.get('kind'))
        limit, offset = page_numbers(filters, 50, 200)

        with self.connect() as db:
            if project_id:
                self.project(db, project_id)
            sql, args = self._search_sql(fts_query, project_id, selected_kinds, limit + 1, offset)
            rows = db.execute(sql, args).fetchall()
            items = [self._search_item(db, row) for row in rows[:limit]]
            return {
                'query': q,
                'project_id': project_id,
                'kind': selected_kinds[0] if selected_kinds and len(selected_kinds) == 1 else (selected_kinds or 'all'),
                'items': items,
                'limit': limit,
                'offset': offset,
                'next_offset': offset + limit if len(rows) > limit else None,
            }

    @staticmethod
    def _search_kinds(raw_kind: object) -> list[str] | None:
        if not raw_kind or raw_kind == 'all':
            return None
        if isinstance(raw_kind, list):
            parts = [str(k).strip().lower() for k in raw_kind if str(k).strip()]
        else:
            parts = [p.strip().lower() for p in str(raw_kind).split(',') if p.strip()]
        normalized = []
        for p in parts:
            if p in ('comment', 'comments'):
                normalized.append('comments')
            elif p in ('document', 'documents'):
                normalized.append('documents')
            elif p in ('memory', 'memories'):
                normalized.append('memory')
            elif p in ('task', 'tasks'):
                normalized.append('tasks')
            else:
                raise Problem(400, f"Invalid search kind '{p}'; use one of: {', '.join(SEARCH_KINDS)}, or all alone")
        if 'documents' in normalized:
            normalized = [k for k in normalized if k != 'memory']
        return list(dict.fromkeys(normalized))

    @staticmethod
    def _search_sql(
        fts_query: str, project_id: str | None, selected_kinds: list[str] | None, limit: int, offset: int
    ) -> tuple[str, list]:
        page = '''SELECT rowid AS entry, created_at AS entry_created_at,
            bm25(search_index, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 2.0, 1.0) AS score
            FROM search_index WHERE search_index MATCH ?'''
        args: list = [fts_query]
        if project_id:
            page += ' AND project_id=?'
            args.append(project_id)
        if selected_kinds:
            memory_clause = "(kind='documents' AND doc_kind='memory')"
            clauses = [memory_clause if k == 'memory' else 'kind=?' for k in selected_kinds]
            page += ' AND (' + ' OR '.join(clauses) + ')'
            args.extend(k for k in selected_kinds if k != 'memory')
        page += ' ORDER BY score ASC, entry_created_at DESC, entry LIMIT ? OFFSET ?'
        args.extend([limit, offset])
        sql = f'''WITH page AS MATERIALIZED ({page})
            SELECT kind, entity_id, project_id, task_id, document_id, doc_kind, author, created_at, title,
            snippet(search_index, 9, ?, ?, '...', 24) AS body_snippet,
            snippet(search_index, 8, ?, ?, '...', 16) AS title_snippet
            FROM search_index CROSS JOIN page ON page.entry=search_index.rowid
            WHERE search_index MATCH ? ORDER BY score ASC, entry_created_at DESC, entry'''
        args.extend([HIGHLIGHT_START, HIGHLIGHT_END, HIGHLIGHT_START, HIGHLIGHT_END, fts_query])
        return sql, args

    @staticmethod
    def _search_item(db: sqlite3.Connection, row: sqlite3.Row) -> dict:
        body_snip = row['body_snippet'] or ''
        title_snip = row['title_snippet'] or ''
        marked = body_snip if (HIGHLIGHT_START in body_snip or not title_snip) else title_snip
        snippet = marked.replace(HIGHLIGHT_START, '[').replace(HIGHLIGHT_END, ']')
        kind = row['kind']
        entity_id = row['entity_id']
        task_id = row['task_id'] or None
        document_id = row['document_id'] or None
        parent_id = task_id if kind == 'comments' else (document_id if kind == 'documents' else entity_id)
        comment_id = int(entity_id.split(':', 1)[1]) if kind == 'comments' and ':' in entity_id else None
        item = {
            'kind': kind,
            'id': entity_id,
            'parent_id': parent_id,
            'project_id': row['project_id'],
            'task_id': task_id,
            'document_id': document_id,
            'document_kind': row['doc_kind'] or None,
            'comment_id': comment_id,
            'title': row['title'],
            'snippet': snippet,
            'author': row['author'],
            'created_at': float(row['created_at']),
        }
        if kind == 'tasks':
            current = db.execute('SELECT * FROM tasks WHERE id=?', (entity_id,)).fetchone()
            current = dict(current) if current else {}
            item['updated_by'] = current.get('updated_by')
            item['updated_at'] = current.get('updated_at')
        return item

    def project_activity(self, db: sqlite3.Connection, key: str | None = None) -> dict:
        rows = db.execute('''SELECT p.id, max(p.updated_at,
                coalesce((SELECT max(updated_at) FROM tasks WHERE project_id=p.id), 0),
                coalesce((SELECT max(created_at) FROM events WHERE project_id=p.id), 0),
                coalesce((SELECT max(updated_at) FROM documents WHERE project_id=p.id), 0))
            FROM projects p WHERE (? IS NULL OR p.id=?)''', (key, key))
        return {row[0]: row[1] for row in rows}

    def project(self, db: sqlite3.Connection, key: str) -> dict:
        found = self.projects_by_id(db, [key], self.project_activity(db, key))
        if not found:
            raise project_not_found(db, key)
        return found[0]

    def projects_by_id(self, db: sqlite3.Connection, ids: list[str], activity: dict) -> list[dict]:
        wanted = json.dumps(ids)
        rows = {r['id']: dict(r) for r in db.execute(
            'SELECT * FROM projects WHERE id IN (SELECT value FROM json_each(?))', (wanted,))}
        active = {r[0]: r[1] for r in db.execute(
            "SELECT project_id,count(*) FROM tasks WHERE status NOT IN ('done','cancelled') AND project_id IN "
            '(SELECT value FROM json_each(?)) GROUP BY project_id', (wanted,))}
        items = [rows[key] for key in ids if key in rows]
        for item in items:
            item['locations'] = json.loads(item['locations'])
            item['require_proof'] = bool(item.get('require_proof'))
            item['last_activity_at'] = activity[item['id']]
            item['active_tasks'] = active.get(item['id'], 0)
        return items

    def task(self, db: sqlite3.Connection, key: str, lean: bool = False) -> dict:
        found = self.tasks_by_id(db, [key.upper()], lean)
        require(bool(found), f'Task not found: {key}', 404)
        return found[0]

    def tasks_by_id(self, db: sqlite3.Connection, ids: list[str], lean: bool = False) -> list[dict]:
        wanted = json.dumps(ids)
        rows = {r['id']: r for r in db.execute(
            'SELECT * FROM tasks WHERE id IN (SELECT value FROM json_each(?))', (wanted,))}
        items = [decoded_task(rows[key]) for key in ids if key in rows]
        dependencies: dict[str, list[sqlite3.Row]] = {key: [] for key in ids}
        for r in db.execute(
            f'SELECT d.task_id,d.depends_on,{OPEN_PREREQUISITE_SQL} AS unfinished FROM dependencies d '
            'JOIN tasks t ON t.id=d.task_id LEFT JOIN tasks dep ON dep.id=d.depends_on '
            'WHERE d.task_id IN (SELECT value FROM json_each(?)) ORDER BY d.task_id,d.depends_on', (wanted,)):
            dependencies[r['task_id']].append(r)
        now, shipping = time.time(), release_wait_ids(db, ids)
        for item in items:
            edges = dependencies[item['id']]
            item['depends_on'] = [r['depends_on'] for r in edges]
            item['blocked_by'] = [r['depends_on'] for r in edges if r['unfinished']]
            item['dependencies_resolved'] = item['status'] == 'blocked' and bool(edges) and not item['blocked_by']
            item['waits_for_release'] = item['id'] in shipping
            item['claim_active'] = bool(item['claim_until'] and item['claim_until'] > now)
        if lean or not items:
            return items
        receipts = self.delivery_receipts(db, ids)
        for item in items:
            item['delivery_receipt'] = receipts.get(item['id'])
        self.add_hierarchy(db, items)
        for item, hold in zip(items, holds_for(db, items), strict=True):
            item['dispatch_hold'] = hold
        if 'work_category' in items[0]:
            for item, category in zip(items, work_categories.resolve_all(db, items), strict=True):
                item['effective_category'] = category
        return items

    @staticmethod
    def delivery_receipts(db: sqlite3.Connection, ids: list[str]) -> dict[str, dict]:
        return {r[0]: json.loads(r[1]) for r in db.execute(
            "SELECT task_id,body FROM events WHERE id IN (SELECT max(id) FROM events WHERE kind='task_delivered' "
            'AND task_id IN (SELECT value FROM json_each(?)) GROUP BY task_id)', (json.dumps(ids),))}

    def require_project_open(self, db: sqlite3.Connection, key: str) -> None:
        project = self.project(db, key)
        if project['status'] != 'active':
            detail = f": {project['status_reason']}" if project['status_reason'] else ''
            raise Problem(
                409,
                f"Project {key} is {project['status']}{detail}",
                'project_paused',
                {'project_id': key, 'status': project['status'], 'resume_on': project['resume_on']},
            )

    def project_key(self, db: sqlite3.Connection, key: str | None) -> str:
        if key and db.execute('SELECT 1 FROM projects WHERE id=?', (key,)).fetchone():
            return key
        needle = str(key or '').strip().lower()
        rows = db.execute('SELECT id,name,repo_url FROM projects ORDER BY id').fetchall()
        names = {row['id']: {row['id'], str(row['name'] or '').strip().lower(), repository_name(row['repo_url'])}
                 for row in rows}
        matches = [pid for pid, aliases in names.items() if needle and needle in aliases]
        if len(matches) == 1:
            return matches[0]
        if matches:
            raise Problem(404, f'Project "{key}" matches several projects: {", ".join(matches)}; pass one id',
                          'project_not_found', {'project_id': key, 'suggestion': None, 'candidates': matches})
        raise project_not_found(db, key)

    def require_project(self, db: sqlite3.Connection, key: str) -> None:
        if key and db.execute('SELECT 1 FROM projects WHERE id=?', (key,)).fetchone() is None:
            raise project_not_found(db, key)

    def projects(self, compact: bool = False) -> list[dict]:
        with self.connect() as db:
            activity = self.project_activity(db)
            ids = [r[0] for r in db.execute('SELECT id FROM projects ORDER BY name')]
            items = self.projects_by_id(db, ids, activity)
        return [project_summary(p) for p in items] if compact else items

    def save_project(self, data: dict, actor: str, key: str | None = None, exists: bool | None = None) -> dict:
        key = key or string(data, 'id', required=True, limit=16).lower()
        require(
            bool(re.fullmatch('[a-z][a-z0-9_]{1,15}', key)),
            'Project id: 2–16 lowercase letters, digits or underscores; start with a letter',
        )
        with self.transaction() as db:
            previous = (
                self.project(db, key) if db.execute('SELECT 1 FROM projects WHERE id=?', (key,)).fetchone() else None
            )
            if exists is False and previous:
                raise Problem(409, f'Project "{key}" already exists; set update=true to change it', 'project_exists',
                              {'project_id': key})
            if exists and not previous:
                raise project_not_found(db, key)
            require(previous is not None or 'name' in data, 'name is required')
            values = {**(previous or {}), **data}
            locations = values.get('locations', {})
            require(
                isinstance(locations, dict)
                and all(
                    isinstance(k, str)
                    and isinstance(v, str)
                    and len(k) < MAX_METADATA_KEY_LENGTH
                    and len(v) < MAX_METADATA_VALUE_LENGTH
                    for k, v in locations.items()
                ),
                'locations must map machine names to repository paths',
            )
            status = values.get('status', 'active')
            require_choice(status, PROJECT_STATUSES, 'project status')
            status_reason = string(values, 'status_reason', limit=500) if status != 'active' else ''
            resume_on = string(values, 'resume_on', limit=10) if status != 'active' else ''
            if resume_on:
                try:
                    date.fromisoformat(resume_on)
                except ValueError as parse_error:
                    raise Problem(400, 'resume_on must be a date like 2027-03-01') from parse_error
            require_proof = values.get('require_proof', False)
            require(isinstance(require_proof, bool), 'require_proof must be true or false')
            if previous and previous['require_proof'] and not require_proof and actor != HUMAN_ACTOR:
                raise Problem(403, 'Only a human can turn off require_proof for a project')
            now = time.time()
            db.execute(
                '''INSERT INTO \
projects(id,name,description,repo_url,locations,instructions,created_at,updated_at,status,status_reason,resume_on,require_proof)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                       name=excluded.name,description=excluded.description,repo_url=excluded.repo_url,
                       locations=excluded.locations,instructions=excluded.instructions,updated_at=excluded.updated_at,
                       \
status=excluded.status,status_reason=excluded.status_reason,resume_on=excluded.resume_on,require_proof=excluded.require_proof''',
                (
                    key,
                    string(values, 'name', required=True, limit=200),
                    string(values, 'description'),
                    string(values, 'repo_url', limit=2000),
                    json.dumps(locations),
                    string(values, 'instructions'),
                    previous['created_at'] if previous else now,
                    now,
                    status,
                    status_reason,
                    resume_on,
                    int(require_proof),
                ),
            )
            project_page.save_pointer(db, key, previous, values)
            category = work_categories.save_default(db, ('projects', key), previous, values, actor == HUMAN_ACTOR)
            self.event(db, None, key, 'project_updated' if previous else 'project_created', actor, key)
            if category != (previous or {}).get('work_category'):
                change = {'from': (previous or {}).get('work_category'), 'to': category}
                self.event(db, None, key, 'project_category_changed', actor, json.dumps(change))
            if previous and previous['status'] != status:
                self.event(
                    db,
                    None,
                    key,
                    'project_status_changed',
                    actor,
                    json.dumps(
                        {'from': previous['status'], 'to': status, 'reason': status_reason, 'resume_on': resume_on}
                    ),
                )
                if status == 'active':
                    resume_parked_tasks(db, key, actor, self)
                else:
                    park_open_tasks(db, key, actor, self)
            return self.project(db, key)

    def listing(self, filters: dict) -> list[dict]:
        return self.listing_page(filters)['items']

    def listing_page(self, filters: dict) -> dict:
        with self.connect() as db:
            self.require_project(db, filters.get('project_id'))
            self._require_known_listing_filters(db, filters)
            status=canonical_status(filters.get('status'))
            where = self._listing_where(filters, status)
            if where is None:
                return {'items':[],'total':0}
            sql, args = where
            list_view = filters.get('view') or 'full'
            require_choice(list_view, LIST_VIEWS, 'view')
            limit, offset = page_numbers(filters, 100, 500)
            order = self._listing_order(filters, status)
            total=db.execute('SELECT count(*) FROM ('+sql+')', args).fetchone()[0]
            rows = db.execute(sql + ' ORDER BY '+order+' LIMIT ? OFFSET ?', [*args, limit, offset]).fetchall()
            ids = [r[0] for r in rows]
            if is_truthy(filters.get('compact')):
                return {'items': [task_summary(t) for t in self.list_rows(db, ids)], 'total': total}
            if list_view == 'list':
                return {'items': [task_list_item(t) for t in self.list_rows(db, ids)], 'total': total}
            return {'items': self.tasks_by_id(db, ids), 'total': total}

    def _require_known_listing_filters(self, db: sqlite3.Connection, filters: dict) -> None:
        require_optional_choice(filters.get('work_type') or None, WORK_TYPES, 'work_type')
        if self.schema_version >= MILESTONES_SCHEMA_VERSION:
            require_known_reference(db, filters, 'parent_id')
            require_known_reference(db, filters, 'milestone_id')

    def _listing_where(self, filters: dict, status: str | None) -> tuple[str, list] | None:
        sql, args = 'SELECT id FROM tasks WHERE 1=1', []
        if status=='active':
            sql+=" AND status NOT IN ('done','cancelled')"
        elif status and status!='all':
            require_choice(status, (*STATES, 'active', 'all'), 'task status')
            sql+=' AND status=?'+(visible_task_sql(filters) if status in PAUSED_HIDDEN_STATES else '')
            args.append(status)
        for key in (
            'project_id',
            'claim_owner',
            'work_type',
            *(['parent_id'] if self.schema_version >= MILESTONES_SCHEMA_VERSION else []),
        ):
            if filters.get(key):
                sql += f' AND {key}=?'
                args.append(filters[key].upper() if key == 'parent_id' else filters[key])
        complexity = self._listing_complexity(filters)
        if complexity is not None:
            sql += ' AND complexity=?'
            args.append(complexity)
        if self.schema_version >= MILESTONES_SCHEMA_VERSION and str(filters.get('roots_only', '')).lower() in (
            '1',
            'true',
        ):
            sql+=' AND parent_id IS NULL'
        if filters.get('milestone_id'):
            if self.schema_version<MILESTONES_SCHEMA_VERSION:
                return None
            sql+=''' AND id IN (WITH RECURSIVE scope(id,milestone_id) AS (
                SELECT id,milestone_id FROM tasks WHERE parent_id IS NULL UNION ALL
                SELECT c.id,coalesce(c.milestone_id,s.milestone_id) FROM tasks c JOIN scope s ON c.parent_id=s.id)
                SELECT id FROM scope WHERE milestone_id=?)'''
            args.append(filters['milestone_id'].upper())
        if filters.get('q'):
            sql += ' AND (title LIKE ? OR description LIKE ? OR id LIKE ?)'
            args.extend(['%' + filters['q'] + '%'] * 3)
        label_sql, label_args = self._listing_label(filters)
        priority_sql, priority_args = self._listing_priority(filters)
        return sql + label_sql + priority_sql, [*args, *label_args, *priority_args]

    @staticmethod
    def _listing_label(filters: dict) -> tuple[str, list]:
        if not filters.get('label'):
            return '', []
        return ' AND EXISTS (SELECT 1 FROM json_each(tasks.labels) WHERE value=? COLLATE NOCASE)', [filters['label']]

    @staticmethod
    def _listing_priority(filters: dict) -> tuple[str, list]:
        value = str(filters.get('priority', ''))
        if not value:
            return '', []
        require(value in {str(level) for level in range(MAX_PRIORITY + 1)},
                'priority must be an integer from 0 (P0) through 3 (P3)')
        return ' AND priority=?', [int(value)]

    @staticmethod
    def _listing_complexity(filters: dict) -> int | None:
        if filters.get('complexity') is None or filters['complexity'] == '':
            return None
        try:
            c = int(filters['complexity'])
            require(1 <= c <= MAX_COMPLEXITY, 'complexity must be an integer from 1 to 10')
        except (ValueError, TypeError) as parse_error:
            raise Problem(400, 'complexity must be an integer from 1 to 10') from parse_error
        return c

    def _listing_order(self, filters: dict, status: str | None) -> str:
        sort_by=filters.get('sort_by') or ('completed' if status=='done' else '')
        direction=filters.get('sort_direction') or ('desc' if sort_by in ('updated','completed') else 'asc')
        require_choice(direction, ('asc', 'desc'), 'sort_direction')
        sort_columns = {
            'task': 'title COLLATE NOCASE',
            'priority': 'priority',
            'complexity': 'complexity',
            'agent': "nullif(claim_owner,'') COLLATE NOCASE",
            'updated': 'updated_at',
            'completed': 'coalesce(completed_at,updated_at)'
            if self.schema_version >= COMPLETED_AT_SCHEMA_VERSION
            else 'updated_at',
        }
        require_optional_choice(sort_by or None, sort_columns, 'task sort column')
        if not sort_by:
            return STATUS_RANK_ORDER+',priority,created_at,id'
        column=sort_columns[sort_by]
        return f'{column} IS NULL,{column} {direction.upper()},created_at,id'

    def list_rows(self, db: sqlite3.Connection, ids: list[str]) -> list[dict]:
        wanted = json.dumps(ids)
        present = {r[1] for r in db.execute('PRAGMA table_info(tasks)')}
        columns = ','.join(c for c in (*TASK_SUMMARY_FIELDS, *TASK_LIST_FIELDS) if c in present)
        rows = {r['id']: dict(r) for r in db.execute(
            f'SELECT {columns} FROM tasks WHERE id IN (SELECT value FROM json_each(?))', (wanted,))}
        depends, blocked = {key: [] for key in ids}, {key: [] for key in ids}
        for r in db.execute(
            f'SELECT d.task_id,d.depends_on,{OPEN_PREREQUISITE_SQL} FROM dependencies d '
            'JOIN tasks t ON t.id=d.task_id JOIN tasks dep ON dep.id=d.depends_on '
            'WHERE d.task_id IN (SELECT value FROM json_each(?)) ORDER BY d.task_id,d.depends_on', (wanted,)):
            depends[r[0]].append(r[1])
            if r[2]:
                blocked[r[0]].append(r[1])
        receipts = self.delivery_receipts(db, ids)
        subtree = self.subtrees(db, ids)
        linked = {key: list(dict.fromkeys(filter(None, [*depends[key], linked_task_id(rows[key])])))
                  for key in ids if rows[key]['status'] == 'blocked'}
        prerequisite_rows = {r['id']: {'id': r['id'], 'title': r['title'], 'status': r['status']} for r in db.execute(
            'SELECT id,title,status FROM tasks WHERE id IN (SELECT value FROM json_each(?))',
            (json.dumps(sorted({i for found in linked.values() for i in found})),))}
        now, shipping = time.time(), release_wait_ids(db, ids)
        items = []
        for key in ids:
            task = rows[key]
            task['labels'] = json.loads(task['labels'])
            task['held_for_human'] = human_hold_labels(task)
            task['score'] = ticket_score(task)
            task['created_by_authenticated'] = bool(task.get('created_by_authenticated'))
            task['claim_owner_authenticated'] = signed_in_claim(task)
            flag = task.get('text_edited_by_authenticated')
            task['text_edited_by_authenticated'] = None if flag is None else bool(flag)
            for field in ('blocker', 'cancellation', 'waiting'):
                task[field] = json.loads(task[field]) if task.get(field) else None
            task['depends_on'], task['blocked_by'] = depends[key], blocked[key]
            task['dependencies_resolved'] = task['status'] == 'blocked' and bool(depends[key]) and not blocked[key]
            task['claim_active'] = bool(task['claim_until'] and task['claim_until'] > now)
            children = sorted((r for r in subtree[key] if r['parent_id'] == key), key=lambda r: r['number'])
            task['child_ids'] = [r['id'] for r in children]
            done = progress(subtree[key]) if children else None
            task['subtask_progress'] = {'done': done['done'], 'work_items': done['work_items']} if done else None
            blocker = task['blocker']
            task['waits_for_release'] = key in shipping
            if blocker:
                resolution = blocker.get('resolution') or {}
                extra = {k: blocker[k] for k in ('check_after', 'keeps_coming_back') if blocker.get(k)}
                task['blocker'] = {'cause': blocker.get('cause'), **extra, 'resolution': {
                    'owner': resolution.get('owner'), 'task_id': resolution.get('task_id'),
                    'user_action': (resolution.get('user_action') or '').strip().split('\n')[0][:200]}}
            task['prerequisites'] = [prerequisite_rows.get(i, {'id': i, 'title': '', 'status': None})
                                     for i in linked.get(key, [])]
            receipt = receipts.get(key)
            task['delivery_receipt'] = {f: receipt.get(f) for f in LIST_RECEIPT_FIELDS} if receipt else None
            items.append(task)
        return items

    def change_marker(self) -> str:
        with self.connect() as db:
            newest_event = db.execute('SELECT coalesce(max(id),0) FROM events').fetchone()[0]
            present = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            stamps = [
                db.execute(f'SELECT coalesce(max(updated_at),0) FROM {table}').fetchone()[0]
                for table in CHANGE_MARKER_TABLES if table in present
            ]
            clock = clock_marker(db, time.time())
        return f"{newest_event}-{max(stamps):.6f}-{clock}"

    def status_counts(self, filters: dict) -> dict:
        with self.connect() as db:
            self.require_project(db, filters.get('project_id'))
            sql, args = 'SELECT status, count(*) AS total FROM tasks WHERE 1=1', []
            if filters.get('project_id'):
                sql += ' AND project_id=?'
                args.append(filters['project_id'])
            if hides_paused(filters):
                sql += COUNT_VISIBLE_SQL
            if filters.get('work_type') and self.schema_version >= MILESTONES_SCHEMA_VERSION:
                sql += ' AND work_type=?'
                args.append(filters['work_type'])
            if filters.get('q'):
                sql += ' AND (title LIKE ? OR description LIKE ? OR id LIKE ?)'
                args.extend(['%' + filters['q'] + '%'] * 3)
            if filters.get('milestone_id'):
                if self.schema_version < MILESTONES_SCHEMA_VERSION:
                    return {}
                sql += ''' AND id IN (WITH RECURSIVE scope(id,milestone_id) AS (
                    SELECT id,milestone_id FROM tasks WHERE parent_id IS NULL UNION ALL
                    SELECT c.id,coalesce(c.milestone_id,s.milestone_id) FROM tasks c JOIN scope s ON c.parent_id=s.id)
                    SELECT id FROM scope WHERE milestone_id=?)'''
                args.append(filters['milestone_id'].upper())
            return {row['status']: row['total'] for row in db.execute(sql + ' GROUP BY status', args)}

    def validate_filed_task(self, values: dict, actor: str) -> None:
        self.validate_task(values)
        refuse_agent_kevin_blocker(values['blocker'], actor)

    def validate_task(self, data: dict) -> None:
        data['blocker'] = validate_blocker(data.get('blocker'))
        data['model_selection'] = model_selection(data.get('model_selection'))
        data['cancellation'] = cancellation(data.get('cancellation'))
        complexity = data.get('complexity')
        require(
            complexity is None
            or (type(complexity) is int and not isinstance(complexity, bool) and 1 <= complexity <= MAX_COMPLEXITY),
            'complexity must be an integer from 1 to 10 or null',
        )
        data['complexity'] = complexity
        for field, choices in SCORE_INPUT_CHOICES.items():
            value = data.get(field)
            require(
                value is None or (type(value) is int and value in choices),
                f'{field} must be one of {", ".join(map(str, choices))} or null',
            )
            data[field] = value
        require_choice(data['status'], STATES, 'status')
        require(
            data['status'] == 'cancelled' or data['cancellation'] is None,
            'cancellation only applies when status is cancelled',
        )
        require_choice(data['work_type'], WORK_TYPES, 'work_type')
        data['work_category'] = work_categories.category_input(data.get('work_category'))
        data['context'] = string(data, 'context')
        data['links'] = ticket_format.stored_links(data.get('links'))
        require(
            type(data['priority']) is int and 0 <= data['priority'] <= MAX_PRIORITY,
            'priority must be an integer from 0 (P0) through 3 (P3); use legacy_priority for the old scale',
        )
        require(
            isinstance(data['labels'], list)
            and len(data['labels']) <= MAX_LABELS
            and all(isinstance(v, str) and 0 < len(v) <= MAX_LABEL_LENGTH for v in data['labels']),
            'labels must be a list of up to 30 short strings',
        )
        require(isinstance(data.get('result', ''), str), 'result must be text, not an object or list: ' + RESULT_HINT)
        for key in ('title', 'description', 'acceptance', 'result'):
            string(data, key, required=key=='title', limit=300 if key=='title' else 50000)
        require(
            data['status'] != 'done' or bool(data['result'].strip()),
            'Completing a task requires a non-empty text result: ' + RESULT_HINT,
        )

    def gate(self, operation: str, key: str | None, data: object, actor: str) -> list[dict]:
        if actor == HUMAN_ACTOR or not isinstance(data, dict):
            return []
        with self.connect() as db:
            old = self.task(db, key) if key else None
            problems, broken = self.schema_problems(db, operation, old, data)
        if broken or (problems and ticket_format.strict_schema(operation)):
            self.refuse_write(broken + problems, old, data, actor)
        return problems

    def schema_problems(
            self, db: sqlite3.Connection, operation: str, old: dict | None, data: dict
    ) -> tuple[list[dict], list[dict]]:
        if operation == 'comment':
            problems = ticket_schema.comment_problems(data) + ticket_format.link_problems(data.get('links'))
            return problems, ticket_format.comment_references(db, old['id'], data)
        if operation == 'batch_create_tasks':
            return self.batch_problems(db, data)
        sent = {name: value for name, value in data.items() if name != SETTLE_OPEN_QUESTION}
        problems = ticket_schema.write_problems(operation, sent) + ticket_format.link_problems(data.get('links'))
        if operation == 'release' and data.get('to_status') == 'blocked':
            problems += ticket_format.status_problems(old, {**data, 'status': 'blocked'})
        if operation in ('update_task', 'create_task', 'batch_item'):
            problems += ticket_format.status_problems(old, status_input(data))
        problems += ticket_format.commit_problems(data)
        return problems, ticket_format.link_references(db, data.get('links'))

    def batch_problems(self, db: sqlite3.Connection, data: dict) -> tuple[list[dict], list[dict]]:
        problems = ticket_schema.write_problems('batch_create_tasks', data)
        broken = []
        items = data.get('tasks') if isinstance(data.get('tasks'), list) else []
        for index, item in enumerate(items):
            if isinstance(item, dict):
                found, missing = self.schema_problems(db, 'batch_item', None, item)
                problems += ticket_format.prefixed(f'tasks[{index}].', found)
                broken += ticket_format.prefixed(f'tasks[{index}].', missing)
        return problems, broken

    def refuse_write(self, problems: list[dict], old: dict | None, data: dict, actor: str) -> None:
        fields = {'kind': ticket_schema.REJECTED_WRITE, 'text': ticket_format.rejected_text(data)}
        with self.transaction() as db:
            task_id = old['id'] if old else None
            project = old['project_id'] if old else None
            saved = self.event(db, task_id, project, ticket_schema.ACTIVITY, actor,
                               'Refused write: ' + fields['text'])
            ticket_format.save_details(db, (saved, task_id), ticket_schema.ACTIVITY, (fields, [], True))
        raise ticket_format.refusal(problems, saved)

    def record_warnings(
            self, db: sqlite3.Connection, target: tuple[str | None, str | None], actor: str,
            warned: tuple[str, list[dict]]
    ) -> list[dict]:
        if warned[1]:
            record = ticket_format.warning_record(target[0], *warned)
            self.event(db, None, target[1], ticket_format.WARNING_EVENT, actor, record)
        return warned[1]

    def store_context(self, db: sqlite3.Connection, key: str, values: dict) -> None:
        db.execute('UPDATE tasks SET context=?,links=? WHERE id=?',
                   (values['context'], json.dumps(values['links']), key))

    def require_blocker_to_block(self, values: dict, old: dict | None = None) -> None:
        if values['status'] != 'blocked' or values['blocker']:
            return
        require(
            old is not None and old['status'] == 'blocked',
            'A blocked task needs a blocker (cause, reason and resolution)',
        )

    def dependencies(
            self, db: sqlite3.Connection, key: str, project: str, values: list, validate_graph: bool = True
    ) -> None:
        require(
            isinstance(values, list) and len(values) <= MAX_LIST_ITEMS and all(isinstance(v, str) for v in values),
            'depends_on must be a list of task IDs',
        )
        values = list(dict.fromkeys(v.upper() for v in values))
        for dep in values:
            require(dep != key, 'Task cannot depend on itself')
            self.task(db, dep)
        before = {r[0] for r in db.execute('SELECT depends_on FROM dependencies WHERE task_id=?', (key,))}
        db.executemany('DELETE FROM dependencies WHERE task_id=? AND depends_on=?',
                       [(key, v) for v in before - set(values)])
        db.executemany('INSERT INTO dependencies VALUES(?,?)', [(key,v) for v in values if v not in before])
        if set(values) - before:
            wait_graph.refuse_cycle(db, [key], f'Cannot make {key} depend on {listed_ids(values)}: ')
        if validate_graph:
            self.validate_work_graph(db)

    def refuse_finished_wait(self, db: sqlite3.Connection, key: str, blocker: dict | None, stored: dict | None) -> None:
        resolution = (blocker or {}).get('resolution') or {}
        named = resolution.get('task_id') or ''
        if not named or named == ((stored or {}).get('resolution') or {}).get('task_id'):
            return
        owner = resolution.get('owner')
        if owner not in ('agent', 'dependency_owner') or (owner == 'agent' and blocker.get('check_after')):
            return
        dep = self.task(db, named)
        waits_to_finish = blocker['cause'] in PREREQUISITE_CAUSES
        never_ends = dep['status'] == 'done' or (dep['status'] == 'cancelled' and waits_to_finish)
        require(not never_ends,
                f"Cannot block {key} on {dep['id']}: it is already {dep['status']}, so nothing would end the wait. "
                'Continue the work, or name what is still open.', 409)

    def record_blocking_dependency(
        self, db: sqlite3.Connection, key: str, blocker: dict | None, actor: str, stored: dict | None = None
    ) -> None:
        self.refuse_finished_wait(db, key, blocker, stored)
        named = ((blocker or {}).get('resolution') or {}).get('task_id') or ''
        if not named or (blocker or {}).get('resolution', {}).get('owner') == 'user':
            return
        dep = self.task(db, named)['id']
        if db.execute('SELECT 1 FROM dependencies WHERE task_id=? AND depends_on=?', (key, dep)).fetchone():
            ticket_format.declare_dependency(db, key, dep)
            return
        refused = f'Cannot block {key} on {dep}: '
        require(dep != key, refused + 'a ticket cannot depend on itself', 409)
        db.execute('INSERT INTO dependencies VALUES(?,?)', (key, dep))
        wait_graph.refuse_cycle(db, [key], refused)
        try:
            self.validate_work_graph(db)
        except Problem as problem:
            raise Problem(409, refused + f'with the parent/subticket order this would create a completion cycle '
                          f'({problem.message})') from problem
        task = self.task(db, key)
        self.event(db, key, task['project_id'], 'dependency_added', actor, json.dumps(
            {'depends_on': dep, 'reason': f'Blocked with cause dependency on {dep}; {key} returns to ready when '
             f'{dep} is finished'}))

    def create_task(self, data: dict, actor: str, token: str = '', authenticated: bool = False) -> dict:
        return self._create_task(data, TaskAuthor(actor, token, authenticated))

    def import_historical_task(self, data: dict, actor: str) -> dict:
        return self._create_task(data, TaskAuthor(actor, historical=True))

    def require_new_task_finished(self, db: sqlite3.Connection, key: str, values: dict, actor: str) -> None:
        if values['status'] != 'done':
            return
        task = self.task(db, key)
        require(
            actor == HUMAN_ACTOR or not task['held_for_human'],
            f"Label {', '.join(task['held_for_human'])} keeps a ticket with Kevin: an agent cannot create it as done",
            403,
            'create it ready or blocked and leave closing it to Kevin',
        )
        self.require_proof_block(
            db, {'status': '', 'work_type': task['work_type'], 'project_id': task['project_id']}, values
        )
        require(
            not task['blocked_by'],
            f"Cannot create this task as done: waiting on unfinished dependencies: {listed_ids(task['blocked_by'])}",
            409,
        )

    @staticmethod
    def store_new_task_fields(db: sqlite3.Connection, key: str, values: dict, actor: str) -> None:
        with_wait_author(values['blocker'], actor, actor == HUMAN_ACTOR)
        db.execute(
            'UPDATE tasks SET blocker=? WHERE id=?',
            (json.dumps(values['blocker']) if values['blocker'] else None, key),
        )
        db.execute(
            'UPDATE tasks SET model_selection=? WHERE id=?',
            (json.dumps(values['model_selection']) if values['model_selection'] is not None else None, key),
        )
        db.execute(
            'UPDATE tasks SET cancellation=? WHERE id=?',
            (json.dumps(values['cancellation']) if values['cancellation'] is not None else None, key),
        )
        db.execute(
            'UPDATE tasks SET complexity=?,work_category=?,impact=?,confidence=? WHERE id=?',
            (values['complexity'], values['work_category'], values['impact'], values['confidence'], key),
        )

    def _create_task(self, data: dict, author: TaskAuthor) -> dict:
        actor, token, authenticated = author.actor, author.token, author.authenticated
        warnings = self.gate('create_task', None, data, actor)
        data = status_input(priority_input(data))
        idem = string(data, 'idempotency_key', limit=200) or None
        with self.transaction() as db:
            project = self.project_key(db, string(data, 'project_id', required=True))
            data = {**data, 'project_id': project}
            if idem:
                old = db.execute('SELECT id FROM tasks WHERE idempotency_key=?', (idem,)).fetchone()
                if old:
                    require(
                        self.task(db, old[0])['project_id'] == project,
                        'Idempotency key already used in a different project',
                        409,
                    )
                    return self.task(db, old[0])
            self.project(db, project)
            values = {
                **dict(
                    title='',
                    description='',
                    acceptance='',
                    status=default_new_status(data.get('source')),
                    priority=2,
                    labels=[],
                    result='',
                    work_type='planned',
                    model_selection=None,
                    cancellation=None,
                    complexity=None,
                    impact=None,
                    confidence=None,
                ),
                **data,
            }
            require_choice(values['status'], NEW_TASK_STATES, 'new task status')
            self.validate_filed_task(values, actor)
            self.require_blocker_to_block(values)
            source=data.get('source',{})
            require(
                isinstance(source, dict) and len(json.dumps(source)) <= MAX_SOURCE_JSON_CHARS,
                'source must be a small metadata object',
            )
            number = db.execute(
                'SELECT coalesce(max(number),0)+1 FROM tasks WHERE project_id=?', (project,)
            ).fetchone()[0]
            key = f'{project.upper()}-{number}'
            scope={'parent_id':data.get('parent_id'),'milestone_id':data.get('milestone_id')}
            self.task_scope(db,key,project,scope,actor,token)
            now = time.time()
            db.execute(
                '''INSERT INTO \
tasks(id,project_id,number,title,description,acceptance,status,priority,labels,result,created_by,created_at,updated_at,idempotency_key,work_type,source,parent_id,milestone_id)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (
                    key,
                    project,
                    number,
                    values['title'].strip(),
                    values['description'],
                    values['acceptance'],
                    values['status'],
                    values['priority'],
                    json.dumps(values['labels']),
                    values['result'],
                    actor,
                    now,
                    now,
                    idem,
                    values['work_type'],
                    json.dumps(source),
                    scope['parent_id'],
                    scope['milestone_id'],
                ),
            )
            db.execute(
                'UPDATE tasks SET created_by_authenticated=?,updated_by=?,text_edited_by=?,'
                'text_edited_by_authenticated=? WHERE id=?',
                (1 if authenticated else 0, actor, actor, 1 if authenticated else 0, key),
            )
            self.store_new_task_fields(db, key, values, actor)
            db.execute('UPDATE tasks SET completed_at=? WHERE id=?',(now if values['status']=='done' else None,key))
            self.store_context(db, key, values)
            if values['blocker'] and values['blocker']['resolution']['task_id']:
                self.task(db,values['blocker']['resolution']['task_id'])
            self.dependencies(db,key,project,data.get('depends_on',[]))
            if not author.historical:
                self.require_new_task_finished(db, key, values, actor)
            if values['status'] == 'blocked':
                self.record_blocking_dependency(db, key, values['blocker'], actor)
            body_text = '\n'.join(
                part
                for part in (values['description'], values['acceptance'], values['result'])
                if part and part.strip()
            )
            index_search_item(
                db, 'tasks', key, project, key, '', '', actor, now, values['title'].strip(), body_text
            )
            self.event(
                db,
                key,
                project,
                'created',
                actor,
                json.dumps(
                    {
                        **{
                            k: values[k]
                            for k in (
                                'title',
                                'description',
                                'acceptance',
                                'context',
                                'links',
                                'status',
                                'priority',
                                'labels',
                                'result',
                                'work_type',
                                'work_category',
                                'complexity',
                                'impact',
                                'confidence',
                            )
                        },
                        'depends_on': data.get('depends_on', []),
                        'blocker': values['blocker'],
                        'model_selection': values['model_selection'],
                        'cancellation': values['cancellation'],
                        **scope,
                    }
                ),
            )
            park_filed_task(db, key, actor, self)
            return ticket_format.warned(
                with_warnings(self.task(db,key), wait_warnings(data.get('blocker'), values['blocker'])),
                self.record_warnings(db, (key, project), actor, ('create_task', warnings)))

    def batch_create_tasks(self, data: dict, actor: str, token: str = '', authenticated: bool = False) -> dict:
        warnings = self.gate('batch_create_tasks', None, data, actor)
        require(isinstance(data, dict), 'Batch payload must be a JSON object')
        tasks_input = data.get('tasks')
        require(isinstance(tasks_input, list) and 1 <= len(tasks_input) <= MAX_BATCH_TASKS,
                'tasks must be a non-empty list of up to 100 task definitions')
        default_project = string(data, 'project_id', required=False, limit=32) if data.get('project_id') else None
        default_milestone = string(data, 'milestone_id', required=False, limit=64) if data.get('milestone_id') else None
        batch_idem = string(data, 'idempotency_key', required=False, limit=180) if data.get('idempotency_key') else None

        with self.transaction() as db:
            if default_project:
                self.project(db, default_project)
            state = BatchState(default_project, batch_idem)
            for idx, raw_item in enumerate(tasks_input):
                with batch_item(idx, raw_item):
                    self._batch_prepare_item(db, idx, raw_item, state)
            prepared = state.prepared
            if state.existing_hits == len(prepared):
                return {'items': [self.task(db, p['key']) for p in prepared], 'count': len(prepared)}
            require(state.existing_hits == 0, 'Idempotency key conflict with a previously created task', 409)

            now = time.time()
            entries = []
            for p in prepared:
                with batch_item(p['idx'], p['raw']):
                    entry = self._batch_validate_item(p, state.ref_map, len(prepared), default_milestone, token)
                    refuse_agent_kevin_blocker(entry.values['blocker'], actor)
                    entries.append(entry)
            for entry in entries:
                with batch_item(entry.prepared['idx'], entry.prepared['raw']):
                    self._batch_insert(db, entry, actor, now, authenticated)
            for entry in entries:
                with batch_item(entry.prepared['idx'], entry.prepared['raw']):
                    self.task_scope(
                        db, entry.prepared['key'], entry.prepared['project'], entry.scope, actor, entry.token
                    )
                db.execute(
                    'UPDATE tasks SET parent_id=?, milestone_id=? WHERE id=?',
                    (entry.scope['parent_id'], entry.scope['milestone_id'], entry.prepared['key']),
                )
            for entry in entries:
                with batch_item(entry.prepared['idx'], entry.prepared['raw']):
                    self._batch_record(db, entry, actor, now)

            self.validate_work_graph(db)
            wait_graph.refuse_cycle(db, [p['key'] for p in prepared], 'Cannot create this batch: ')
            for p in prepared:
                park_filed_task(db, p['key'], actor, self)
            created_items = [self.task(db, p['key']) for p in prepared]
            self.record_warnings(db, (None, created_items[0]['project_id']), actor, ('batch_create_tasks', warnings))
            return ticket_format.warned({'items': created_items, 'count': len(prepared)}, warnings)

    def _batch_prepare_item(self, db: sqlite3.Connection, idx: int, raw_item: object, state: BatchState) -> None:
        require(isinstance(raw_item, dict), 'must be an object')
        item = status_input(priority_input(raw_item))
        project = string(item, 'project_id', required=False, limit=32) or state.default_project
        require(bool(project), 'project_id is required')
        self.project(db, project)

        item_idem = string(item, 'idempotency_key', required=False, limit=200) or (
            f'{state.batch_idem}:{idx}' if state.batch_idem else None
        )
        if item_idem:
            require(item_idem not in state.seen_idems, f'Duplicate idempotency_key in batch: {item_idem}')
            state.seen_idems.add(item_idem)

        ref_id = batch_ref_id(item)
        if ref_id:
            require(
                ref_id not in state.ref_map and ref_id.upper() not in state.ref_map,
                f'Duplicate ref_id in batch: {ref_id}',
            )

        existing_id = self._batch_existing_id(db, item_idem, project)
        if existing_id:
            state.existing_hits += 1
            key = existing_id
            number = int(key.split('-')[-1])
        else:
            if project not in state.next_numbers:
                state.next_numbers[project] = db.execute(
                    'SELECT coalesce(max(number),0)+1 FROM tasks WHERE project_id=?', (project,)
                ).fetchone()[0]
            number = state.next_numbers[project]
            state.next_numbers[project] += 1
            key = f'{project.upper()}-{number}'

        state.ref_map[f'#{idx}'] = key
        state.ref_map[f'${idx}'] = key
        if ref_id:
            state.ref_map[ref_id] = key
            state.ref_map[ref_id.upper()] = key
            state.ref_map[f'${ref_id}'] = key

        state.prepared.append({
            'idx': idx,
            'raw': item,
            'project': project,
            'key': key,
            'number': number,
            'idem': item_idem,
            'existing': bool(existing_id),
        })

    def _batch_existing_id(self, db: sqlite3.Connection, item_idem: str | None, project: str) -> str | None:
        if not item_idem:
            return None
        old = db.execute('SELECT id FROM tasks WHERE idempotency_key=?', (item_idem,)).fetchone()
        if not old:
            return None
        require(
            self.task(db, old[0])['project_id'] == project,
            'Idempotency key already used in a different project',
            409,
        )
        return old[0]

    def _batch_validate_item(
        self, prepared: dict, ref_map: dict, count: int, default_milestone: str | None, token: str
    ) -> BatchEntry:
        item = prepared['raw']
        raw_parent = item.get('parent_id')
        resolved_parent = (
            resolve_batch_ref(raw_parent, ref_map, count, 'parent_id')
            if raw_parent is not None and raw_parent != ''
            else None
        )
        raw_milestone = (
            item.get('milestone_id')
            if 'milestone_id' in item and item.get('milestone_id') is not None
            else default_milestone
        )
        raw_blocker = resolve_batch_blocker(item.get('blocker'), ref_map, count)
        values = {
            **dict(
                title='',
                description='',
                acceptance='',
                status=default_new_status(item.get('source')),
                priority=2,
                labels=[],
                result='',
                work_type='planned',
                model_selection=None,
                cancellation=None,
                complexity=None,
                impact=None,
                confidence=None,
            ),
            **item,
            'blocker': raw_blocker,
        }
        require_choice(values['status'], NEW_TASK_STATES, 'new task status')
        self.validate_task(values)
        self.require_blocker_to_block(values)
        source = item.get('source', {})
        require(
            isinstance(source, dict) and len(json.dumps(source)) <= MAX_SOURCE_JSON_CHARS,
            'source must be a small metadata object',
        )
        raw_depends = item.get('depends_on', [])
        require(
            isinstance(raw_depends, list) and len(raw_depends) <= MAX_LIST_ITEMS,
            'depends_on must be a list of task IDs',
        )
        deps = list(dict.fromkeys(resolve_batch_ref(d, ref_map, count, 'depends_on') for d in raw_depends))
        scope = {'parent_id': resolved_parent, 'milestone_id': raw_milestone}
        item_token = string(item, 'claim_token', required=False, limit=200) or token
        return BatchEntry(prepared, values, source, item_token, scope, deps)

    def _batch_insert(
        self, db: sqlite3.Connection, entry: BatchEntry, actor: str, now: float, authenticated: bool
    ) -> None:
        p, values = entry.prepared, entry.values
        key = p['key']
        db.execute(
            '''INSERT INTO \
tasks(id,project_id,number,title,description,acceptance,status,priority,labels,result,created_by,created_at,updated_at,idempotency_key,work_type,source,parent_id,milestone_id)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (
                key,
                p['project'],
                p['number'],
                values['title'].strip(),
                values['description'],
                values['acceptance'],
                values['status'],
                values['priority'],
                json.dumps(values['labels']),
                values['result'],
                actor,
                now,
                now,
                p['idem'],
                values['work_type'],
                json.dumps(entry.source),
                None,
                None,
            ),
        )
        db.execute(
            'UPDATE tasks SET created_by_authenticated=?, updated_by=?, text_edited_by=?, '
            'text_edited_by_authenticated=? WHERE id=?',
            (1 if authenticated else 0, actor, actor, 1 if authenticated else 0, key),
        )
        self.store_context(db, key, values)
        self.store_new_task_fields(db, key, values, actor)
        db.execute(
            'UPDATE tasks SET completed_at=? WHERE id=?', (now if values['status'] == 'done' else None, key)
        )

    def _batch_record(self, db: sqlite3.Connection, entry: BatchEntry, actor: str, now: float) -> None:
        values = entry.values
        key = entry.prepared['key']
        project = entry.prepared['project']
        if values['blocker'] and values['blocker']['resolution']['task_id']:
            self.task(db, values['blocker']['resolution']['task_id'])
        self.dependencies(db, key, project, entry.deps, validate_graph=False)
        self.require_new_task_finished(db, key, values, actor)
        if values['status'] == 'blocked':
            self.record_blocking_dependency(db, key, values['blocker'], actor)
        body_text = '\n'.join(
            part for part in (values['description'], values['acceptance'], values['result']) if part and part.strip()
        )
        index_search_item(db, 'tasks', key, project, key, '', '', actor, now, values['title'].strip(), body_text)
        created_fields = (
            'title', 'description', 'acceptance', 'status', 'priority', 'labels', 'result', 'work_type', 'complexity',
            'work_category', 'impact', 'confidence',
        )
        self.event(
            db,
            key,
            project,
            'created',
            actor,
            json.dumps(
                {
                    **{k: values[k] for k in created_fields},
                    'depends_on': entry.deps,
                    'blocker': values['blocker'],
                    'model_selection': values['model_selection'],
                    'cancellation': values['cancellation'],
                    **entry.scope,
                }
            ),
        )

    def guard_claim(
            self, db: sqlite3.Connection, key: str, actor: str, token: str, required: bool = False
    ) -> None:
        self._check_claim(db, key, (actor, token), required, False)

    def guard_heartbeat(self, db: sqlite3.Connection, key: str, actor: str, token: str) -> None:
        self._check_claim(db, key, (actor, token), True, True)

    def _check_claim(
            self, db: sqlite3.Connection, key: str, claimant: tuple[str, str], required: bool,
            allow_expired_owner: bool
    ) -> None:
        actor, token = claimant
        row = db.execute('SELECT status,claim_owner,claim_token,claim_until FROM tasks WHERE id=?',(key,)).fetchone()
        active = bool(row['claim_until'] and row['claim_until'] > time.time())
        if not (required or active):
            return
        token_matches = bool(row['claim_token']) and secrets.compare_digest(
            (row['claim_token'] or '').encode(), (token or '').encode()
        )
        details = {'claim_owner': row['claim_owner'], 'claim_until': row['claim_until']}
        if row['status'] in TERMINAL:
            raise Problem(
                409,
                f"Active claim and its token required; {key} is {row['status']} and its claim has ended",
                'not_claimed',
                {'task_status': row['status'], 'next_action': f"stop: {key} is {row['status']}; nothing to renew"},
            )
        if not row['claim_owner']:
            raise Problem(
                409,
                'Active claim and its token required; this task is not claimed. Claim it first.',
                'not_claimed',
                {'next_action': f'claim {key}, then retry'},
            )
        if row['claim_owner'] != actor:
            raise Problem(
                409,
                f"Active claim and its token required; another worker ({row['claim_owner']}) owns this task",
                'owner_mismatch',
                {**details, 'next_action': f"stop: {row['claim_owner']} owns {key}; comment on it instead"},
            )
        if not token_matches:
            raise Problem(
                409,
                'Active claim and its token required; the claim token does not match your claim',
                'token_mismatch',
                {**details, 'next_action': own_claim_next_action(key, row['claim_until']) if active
                 else f'claim {key} again for a fresh token, then retry'},
            )
        if not active and not (allow_expired_owner and row['status'] == 'in_progress'):
            raise Problem(
                409,
                'Active claim and its token required; your lease expired. Heartbeat or claim again to resume it.',
                'lease_expired',
                {**details, 'next_action': f'heartbeat {key} (or claim it again), then retry'},
            )

    @staticmethod
    def require_no_human_hold(db: sqlite3.Connection, task: dict, actor: str) -> None:
        if actor==HUMAN_ACTOR:
            return
        require_no_security_label(task, actor, security_labels(task))
        held=human_hold_labels(task)
        decisions=task_decisions(db, task['id']) if held else []
        require(
            not held or bool(decisions and decisions[-1]['closes'] and not decision_spent(db, decisions[-1])),
            f"Label {', '.join(held)} keeps this ticket waiting on Kevin: it closes only once his answer to close it "
            'is recorded',
            403,
            HELD_CLOSE_NEXT_ACTION,
        )

    def require_may_cancel(
            self, db: sqlite3.Connection, change: TaskChange, actor: str, authenticated: bool
    ) -> None:
        if actor==HUMAN_ACTOR:
            return
        task, outcome = change.old, change.values['cancellation'] or {}
        if outcome.get('resolution')=='duplicate' and security_marked(task['labels']):
            problem=duplicate_close_problem(db, task, outcome['reason'], actor, authenticated)
            if not problem:
                return
            require(
                not security_labels(task),
                f"Label {', '.join(security_labels(task))} keeps this ticket with a human: only Kevin closes a "
                f'security ticket, and you cannot cancel it as your own duplicate because {problem}',
                403,
                'leave it open for Kevin; the conditions are under "Your own duplicate security ticket" in '
                'docs/agent-loop.md',
            )
        self.require_no_human_hold(db, task, actor)

    def require_completion_authority(
            self, db: sqlite3.Connection, key: str, actor: str, token: str, retroactive_reason: str | None
    ) -> None:
        task = self.task(db,key)
        self.require_no_human_hold(db,task,actor)
        if actor==HUMAN_ACTOR or retroactive_reason or (not token and self.parker_delivered(db,task,actor)):
            return
        try:
            self.guard_claim(db,key,actor,token,required=True)
        except Problem as error:
            raise Problem(
                409,
                'Marking a task done needs your active claim on it (claim, work, then complete). For work already '
                'finished elsewhere, send retroactive_reason explaining why it is being closed without a claim. '
                + error.message,
                error.code or 'claim_required_for_done',
                {
                    **error.details,
                    'next_action': error.details.get('next_action', f'claim {key}, then retry')
                    + '; or complete with retroactive_reason if the work was finished without a claim',
                },
            ) from error

    def require_no_draft_documents(self, db: sqlite3.Connection, key: str, actor: str) -> None:
        drafts = [
            row['id']
            for row in db.execute(
                f"SELECT id FROM documents WHERE task_id=? AND status='draft' AND (id NOT IN ({SPARE_DRAFTS_SQL}) "
                'OR id IN (SELECT document_id FROM document_revisions WHERE actor=?)) ORDER BY id',
                (key, actor),
            )
        ]
        require(
            not drafts,
            'Submit every attached draft document for review before moving this task to review: call submit_document '
            'on '
            + ', '.join(drafts),
            409,
            'submit_document ' + ', '.join(drafts) + ', then retry',
        )

    def refuse_while_question_open(self, db: sqlite3.Connection, task_id: str) -> None:
        question_id = open_question_id(db, task_id)
        require(question_id is None, f'Ticket waits on question {question_id}; Kevin answers it in Telegram', 409)

    def change_status(self, db: sqlite3.Connection, key: str, change: StatusChange) -> None:
        old = db.execute(
            'SELECT status,completed_at,cancellation,kevin_hold,blocker FROM tasks WHERE id=?', (key,),
        ).fetchone()
        require_kevins_block_answered(db, key, old, change)
        columns = status_columns(old['status'], old['completed_at'], change)
        if old['kevin_hold']:
            if change.status != 'blocked' or 'blocker' in change.columns:
                refuse_held_change(change.actor)
            if change.status != 'blocked':
                columns['kevin_hold'] = None
        assignments = ','.join(f'{name}=?' for name in columns)
        db.execute(
            f'UPDATE tasks SET {assignments},version=version+? WHERE id=?',
            (*columns.values(), change.version_step, key),
        )
        moved = old['status'] != change.status
        if moved and change.status in TERMINAL and change.actor != HUMAN_ACTOR:
            require_not_sent_back(db, key)
            require_decision_review_closed(db, key)
        if moved or 'result' in columns:
            self.reindex_task(db, key, change.now)
        if moved and change.status in TERMINAL:
            cancelled = json.loads(old['cancellation']) if old['cancellation'] else None
            self.reroute_held_dependants(db, key, change.actor, cancelled)
            self.release_dependants(db, key, change.actor)

    def keep_on_kevins_list(self, db: sqlite3.Connection, before: dict, actor: str, reason: object) -> None:
        if actor == HUMAN_ACTOR:
            return
        task = self.task(db, before['id'])
        if before['status'] == 'review' or not left_kevins_list(db, before, task):
            return
        claim_owners = self.claim_owners(db, task['id'], task['claim_owner'])
        recorded = recorded_reason(db, task, reason, (actor, claim_owners))
        self.event(db, task['id'], task['project_id'], WAIT_LIFTED, actor, lifted_body(recorded, before))

    def update_task(self, key: str, data: dict, actor: str, token: str, authenticated: bool = False) -> dict:
        settle = bool(data.get(SETTLE_OPEN_QUESTION, False))
        warnings = self.gate('update_task', key, data, actor)
        data = status_input(priority_input({k: v for k, v in data.items() if k != SETTLE_OPEN_QUESTION}))
        review_reason = review_reason_input(data)
        retroactive_reason = (
            string(data, 'retroactive_reason', limit=2000).strip() if data.get('retroactive_reason') is not None else ''
        )
        with self.transaction() as db:
            old = self.task(db,key)
            key = old['id']
            require_current_version(data.get('version'), old['version'])
            listed = old
            settled_question = open_question_id(db, key)
            old = self.settle_open_question(db, key, actor, settle, old)
            if settled_question is not None:
                data = without_question_block(data, settled_question)
            values = self._update_values(db, old, data, actor, review_reason)
            change=TaskChange(old,values,data)
            outcome = self._update_review_outcome(db, change, actor, review_reason, authenticated)
            self._update_guard_claim(db, change, actor, token)
            self._update_transition_rules(db, change, outcome, (actor, token, retroactive_reason, authenticated))
            now=time.time()
            self._update_write_columns(db, change, actor, now, retroactive_reason)
            self._record_text_author(db, change, actor, authenticated)
            self.store_review_reason(db,key,change,review_reason)
            if values['blocker'] and values['blocker']['resolution']['task_id']:
                self.task(db,values['blocker']['resolution']['task_id'])
            if values['status'] == 'blocked' and ('blocker' in data or old['status'] != 'blocked'):
                waited_on = old['blocker'] if old['status'] == 'blocked' else None
                self.record_blocking_dependency(db, key, values['blocker'], actor, waited_on)
                wait_graph.refuse_cycle(db, [key], f'Cannot block {key}: ')
            if any(k in data for k in ('parent_id','depends_on')):
                self.validate_work_graph(db)
            if 'inferred_dependencies' in data:
                ticket_format.label_inferred(db, old, data['inferred_dependencies'], actor)
            self._update_events(db, change, actor, now, outcome)
            if not settle:
                self.keep_on_kevins_list(db, listed, actor, data.get(OFF_KEVIN_LIST))
            result = self._update_result(db, change, actor, outcome)
            ticket_format.write_now(db, key, data, actor)
            self.record_warnings(db, (key, old['project_id']), actor, ('update_task', warnings))
        return ticket_format.warned(result, warnings)

    def _update_values(
        self, db: sqlite3.Connection, old: dict, data: dict, actor: str, review_reason: str | None
    ) -> dict:
        key = old['id']
        values = {**old, **{k:v for k,v in data.items() if k in UPDATE_FIELDS}}
        if values['status'] != 'cancelled' and 'cancellation' not in data:
            values['cancellation'] = None
        stored_blocker = None if 'blocker' in data else old['blocker']
        values['blocker'] = None if stored_blocker else values['blocker']
        self.validate_task(values)
        values['blocker'] = None if values['status'] == WAITING_STATUS else stored_blocker or values['blocker']
        enters_blocked = values['status'] == 'blocked' and old['status'] != 'blocked'
        if enters_blocked or values['blocker'] != old['blocker']:
            refuse_agent_kevin_blocker(values['blocker'], actor)
        if old['kevin_hold'] and (values['status'] != 'blocked' or values['blocker'] != old['blocker']):
            refuse_held_change(actor)
        if not stored_blocker:
            claim_holder = old['claim_owner'] == actor and old['claim_active']
            waiting_as = old['blocker'] if old['status'] == 'blocked' else None
            with_wait_author(values['blocker'], actor, actor == HUMAN_ACTOR or claim_holder, waiting_as)
        values['waiting'] = waiting_for_update(old, data, values['status'], actor)
        self.require_blocker_to_block(values,old)
        require(
            values['status'] != 'review' or old['status'] == 'review' or bool(values['result'].strip()),
            'Submitting a task for review requires result (summary and evidence)',
        )
        entering_review = values['status'] == 'review' and old['status'] != 'review'
        require(
            review_reason is None or entering_review or review_reason == old['review_reason'],
            'review_reason applies only when a task moves to review',
        )
        if entering_review:
            self.require_no_draft_documents(db,key,actor)
        self.require_human_to_loosen_review(old,values,actor)
        require(
            actor==HUMAN_ACTOR or is_investigation(old) or not is_investigation(values),
            'Only a human turns a ticket into an investigation (work_type research or proposal, or a title '
            'starting "Investigate:")',
            403,
            'keep work_type and title as they are; comment on the ticket to ask Kevin',
        )
        self.require_proof_block(db,old,values)
        self.require_valid_superseding(db,old,values,actor)
        return values

    def _update_review_outcome(
        self, db: sqlite3.Connection, change: TaskChange, actor: str, review_reason: str | None,
        authenticated: bool
    ) -> ReviewOutcome:
        review_exit=self.check_review_exit(db,change,actor,authenticated)
        auto_done_via=''
        submit_problems=None
        entering_review = change.values['status'] == 'review' and change.old['status'] != 'review'
        if review_exit in ('auto_done','proposal_done'):
            auto_done_via='review' if review_exit=='auto_done' else PROPOSAL_REVIEW
        elif entering_review:
            auto_done_via,submit_problems=self.review_submission(db,change,actor,review_reason)
        return ReviewOutcome(review_exit, auto_done_via, submit_problems)

    @staticmethod
    def _refuse_parking_another_claim(old: dict, new_status: str, actor: str) -> None:
        parking = old['status'] == 'in_progress' and new_status not in ('in_progress', 'ready', 'review', 'done')
        if not parking or actor == HUMAN_ACTOR or old['claim_owner'] in (None, actor):
            return
        raise Problem(
            409,
            f"Another worker ({old['claim_owner']}) holds this task's claim; re-queue it with status=ready or "
            'claim it with a reason instead',
            'owner_mismatch',
            {'claim_owner': old['claim_owner'], 'next_action': f"set {old['id']} to ready, or claim it"},
        )

    def _update_guard_claim(self, db: sqlite3.Connection, change: TaskChange, actor: str, token: str) -> None:
        old, values, data = change.old, change.values, change.data
        key = old['id']
        human_edits_lapsed = (
            actor == HUMAN_ACTOR
            and old['status'] == 'in_progress'
            and not old['claim_active']
            and 'status' not in data
        )
        keeps_claim = old['status'] == 'in_progress' and values['status'] in ('in_progress', 'review', 'done')
        self.guard_claim(db, key, actor, token, required=bool(token) or (keeps_claim and not human_edits_lapsed))
        self._refuse_parking_another_claim(old, values['status'], actor)
        require(
            values['status'] != 'in_progress' or old['claim_active'] or human_edits_lapsed,
            'Claim this task before starting it',
            409,
            f'claim {key}',
        )
        if any(k in data and data[k]!=old[k] for k in ('parent_id','milestone_id')):
            self.task_scope(db,key,old['project_id'],values,actor,token)

    def _update_transition_rules(
        self, db: sqlite3.Connection, change: TaskChange, outcome: ReviewOutcome,
        authority: tuple[str, str, str, bool]
    ) -> None:
        actor, token, retroactive_reason, authenticated = authority
        old, values, data = change.old, change.values, change.data
        key = old['id']
        if values['status'] in TERMINAL:
            require(not self.gating_children(db,values),
                    'Finish or cancel all subtickets before closing the parent',409,
                    f'finish or cancel the open subtickets of {key} (tasks parent_id={key}), then retry')
        if values['status'] == 'cancelled' and old['status'] != 'cancelled':
            self.require_may_cancel(db, change, actor, authenticated)
        if values['status'] == old['status'] == 'cancelled' and values['cancellation'] != old['cancellation']:
            require(
                actor == HUMAN_ACTOR or not cancellation_is_kevins(old),
                f'Only Kevin changes the cancellation of {key}: it is held or was closed as a duplicate',
                403,
                'leave the cancellation as it is; comment on the ticket if it is wrong',
            )
        if values['status'] not in TERMINAL and old['status'] in TERMINAL:
            self._require_reopen_allowed(db, values)
        if 'depends_on' in data:
            self.dependencies(db,key,old['project_id'],data['depends_on'],validate_graph=False)
        if values['status'] in ('in_progress','review','done'):
            require(
                not self.task(db,key)['blocked_by'],
                'Unfinished dependencies block this transition',
                409,
                'finish the tasks in blocked_by first, or release with to_status=blocked and a dependency blocker',
            )
        if values['status']=='done' and outcome.auto_done_via!=PROPOSAL_REVIEW:
            require(
                not has_unreviewed_review_documents(db, key),
                'Finish document reviews before completing this task (proposal, research and decision documents '
                'need a review decision)',
                409,
                'submit_for_review with review_reason proposal_review or decision so Kevin decides on the documents',
            )
            if old['status']!='done' and not outcome.auto_done_via:
                self.require_completion_authority(db,key,actor,token,retroactive_reason)

    def _require_reopen_allowed(self, db: sqlite3.Connection, values: dict) -> None:
        ancestor=values.get('parent_id')
        while ancestor:
            parent=self.task(db,ancestor)
            if parent['status'] in TERMINAL:
                raise ReopenRefused('Reopen the parent hierarchy before reopening a subticket', values['id'])
            ancestor=parent['parent_id']
        milestone = values.get('milestone_id') or (
            self.task(db, values['parent_id'])['effective_milestone_id'] if values.get('parent_id') else None
        )
        if milestone and self.milestone(db, milestone)['status'] in TERMINAL:
            raise ReopenRefused('Reopen the milestone before reopening its work', values['id'])

    def _record_text_author(self, db: sqlite3.Connection, change: TaskChange, actor: str, authenticated: bool) -> None:
        old, values = change.old, change.values
        key = old['id']
        if any(values[field] != old[field] for field in TEXT_AUTHOR_FIELDS):
            chain_intact = old['text_edited_by_authenticated'] == 1 and old['text_edited_by'] == old['created_by']
            trusted_change = chain_intact and authenticated and actor == old['created_by']
            db.execute(
                'UPDATE tasks SET text_edited_by=?, text_edited_by_authenticated=? WHERE id=?',
                (actor, 1 if trusted_change else 0, key),
            )

    def _update_write_columns(
        self, db: sqlite3.Connection, change: TaskChange, actor: str, now: float, retroactive_reason: str
    ) -> None:
        old, values = change.old, change.values
        key = old['id']
        db.execute(
            '''UPDATE tasks SET title=?,description=?,acceptance=?,priority=?,labels=?,result=?,\
work_type=?,parent_id=?,milestone_id=? WHERE id=?''',
            (
                values['title'].strip(),
                values['description'],
                values['acceptance'],
                values['priority'],
                json.dumps(values['labels']),
                values['result'],
                values['work_type'],
                values['parent_id'],
                values['milestone_id'],
                key,
            ),
        )
        self.store_context(db, key, values)
        if retroactive_reason and values['status']=='done' and old['status']!='done':
            self.event(db,key,old['project_id'],'completed_retroactively',actor,json.dumps({'reason':retroactive_reason}))
        db.execute(
            'UPDATE tasks SET model_selection=? WHERE id=?',
            (json.dumps(values['model_selection']) if values['model_selection'] is not None else None, key),
        )
        db.execute(
            'UPDATE tasks SET cancellation=? WHERE id=?',
            (json.dumps(values['cancellation']) if values['cancellation'] is not None else None, key),
        )
        db.execute(
            'UPDATE tasks SET complexity=?,work_category=?,impact=?,confidence=? WHERE id=?',
            (values['complexity'], values['work_category'], values['impact'], values['confidence'], key),
        )
        rewritten = {
            name: json.dumps(values[name]) if values[name] else None
            for name in ('blocker', 'waiting')
            if values[name] != old[name]
        }
        self.change_status(db, key, StatusChange(values['status'], actor, now, rewritten))

    def _classify_block(self, db: sqlite3.Connection, task: dict, actor: str, blocker: dict) -> None:
        if actor == HUMAN_ACTOR or task['claim_owner'] != actor:
            return
        category = restrictions.classification(blocker['reason'])
        self.event(db, task['id'], task['project_id'], 'agent_block_classified', actor, category)

    def test_restriction_report(self, now: datetime | None = None) -> dict:
        with self.connect() as db:
            return restrictions.restriction_report(db, now or datetime.now(UTC))

    def _update_events(
        self, db: sqlite3.Connection, change: TaskChange, actor: str, now: float, outcome: ReviewOutcome
    ) -> None:
        old, values, data = change.old, change.values, change.data
        key = old['id']
        changes = {k:values[k] for k in UPDATE_FIELDS if values[k] != old[k]}
        if old['blocker'] and values['status'] != 'blocked':
            changes['blocker'] = None
        for name in ('depends_on', 'inferred_dependencies'):
            if name in data:
                changes[name] = data[name]
        if changes.get('status') == 'review' and data.get('review_reason'):
            changes['review_reason'] = data['review_reason']
        if actor == HUMAN_ACTOR:
            changes |= {f'previous_{name}': old[name] for name in ('blocker', 'labels') if name in changes}
        body_text = '\n'.join(
            part
            for part in (values['description'], values['acceptance'], values['result'])
            if part and part.strip()
        )
        index_search_item(
            db,
            'tasks',
            key,
            old['project_id'],
            key,
            '',
            '',
            old['created_by'],
            now,
            values['title'].strip(),
            body_text,
        )
        if 'title' in changes:
            retitle_task_comments(db, key)
        if changes.get('status') == 'blocked' and values['blocker']:
            self._classify_block(db, old, actor, values['blocker'])
        self.event(db,key,old['project_id'],'updated',actor,json.dumps(changes))
        if outcome.review_exit=='withdrawn':
            self.event(db,key,old['project_id'],'review_withdrawn',actor,json.dumps({'actor':actor,'reason':string(data,'reason',required=True),'from':'review','to':values['status']}))
        if outcome.auto_done_via:
            self.event(db,key,old['project_id'],'auto_done',actor,json.dumps({'note':AUTO_DONE_NOTE,'via':outcome.auto_done_via,'actor':actor}))

    def _update_result(self, db: sqlite3.Connection, change: TaskChange, actor: str, outcome: ReviewOutcome) -> dict:
        old, values = change.old, change.values
        key = old['id']
        result_task=self.task(db,key)
        if outcome.submit_problems is not None:
            result_task['auto_done']=not outcome.submit_problems
            result_task['auto_done_problems']=outcome.submit_problems
        if values['status']=='cancelled' and old['status']!='cancelled':
            warning=self.cancelled_dependants_warning(db,key)
            if warning:
                result_task['warnings']=[warning]
        if 'blocker' in change.data and values['status'] == 'blocked':
            with_warnings(result_task, wait_warnings(change.data['blocker'], values['blocker']))
        return result_task

    def require_proof_block(self, db: sqlite3.Connection, old: dict, values: dict) -> None:
        if (
            values['status'] not in ('review', 'done')
            or old['status'] == values['status']
            or old['work_type'] in PROOF_EXEMPT_WORK_TYPES
        ):
            return
        if not self.project(db,old['project_id'])['require_proof']:
            return
        problems=proof_block_problems(values['result'])
        require(
            not problems,
            f"Project {old['project_id']} requires a valid Proof block before a ticket moves to {values['status']}: "
            + '; '.join(problems)
            + '. '
            + PROOF_COMMAND_HINT,
            400,
        )

    def check_review_exit(
            self, db: sqlite3.Connection, change: TaskChange, actor: str, authenticated: bool = False
    ) -> str | None:
        old,values,data=change.old,change.values,change.data
        if old['status']!='review' or values['status']=='review':
            return None
        target=values['status']
        require(
            actor != HUMAN_ACTOR or target in ('ready', 'blocked'),
            'Use the explicit human review decision actions to approve, reject or request changes',
            403,
            f'POST /api/tasks/{old["id"]}/review with action approve, reject or request_changes',
        )
        self.require_review_exit_authority(db,old,actor,authenticated)
        if target=='cancelled' and (values['cancellation'] or {}).get('resolution')=='superseded':
            require(
                authenticated,
                'Cancelling a task in review as superseded needs an authenticated agent (a bearer token)',
                403,
                'retry with your agent token (WORKBENCH_TOKEN_FILE), or leave the ticket in review',
            )
            require(
                old['review_reason']!=SECURITY_CLOSE,
                'A security_close ticket is closed by the human',
                403,
                LEAVE_FOR_KEVIN,
            )
            return 'superseded'
        if target in ('ready','blocked'):
            require(
                isinstance(data.get('reason'), str) and data['reason'].strip(),
                'Withdrawing a task from review needs a reason (what is missing, for example the PR is not merged '
                'yet). If your update_task tool has no reason field, reconnect your Workbench MCP: the adapter is out '
                'of date',
                400,
                'resend with reason saying what is missing',
            )
            return 'withdrawn'
        if target=='done':
            completion = self.review_completion(db,old,values)
            require_decision_answered(db,old)
            return completion
        raise Problem(
            403,
            'From review an agent can only withdraw to ready or blocked (with a reason), complete a verified task, '
            'or cancel it as superseded naming the superseding ticket. Approving, rejecting or requesting changes is '
            'a human decision',
            None,
            {'next_action': REVIEW_EXIT_ACTIONS},
        )

    def require_review_exit_authority(
            self, db: sqlite3.Connection, old: dict, actor: str, authenticated: bool
    ) -> None:
        if actor==HUMAN_ACTOR:
            return
        held=human_hold_labels(old)
        require(
            not held,
            f"Label {', '.join(held)} keeps this ticket with a human: only Kevin moves it out of review",
            403,
            LEAVE_FOR_KEVIN,
        )
        submitter=self.review_submitter(db,old['id'])
        if actor==submitter:
            return
        stale=authenticated and old['review_reason']!=SECURITY_CLOSE and submitter_is_stale(db,submitter,time.time())
        require(
            stale,
            f'Only the agent that submitted this task for review ({submitter or "unknown"}) or a human can move it '
            'out of review. Any authenticated agent may once the submitter is unknown or has had no Workbench '
            'activity for 24 hours; a security_close ticket stays with the human',
            403,
            f'leave it to {submitter or "the submitter"} or Kevin; comment on the ticket if something is missing',
        )

    def review_completion(self, db: sqlite3.Connection, old: dict, values: dict) -> str:
        changed=[key for key in ('title','work_type','labels','result') if values[key]!=old[key]]
        require(
            not changed,
            "Auto-done is judged on the stored task; this request also changes "
            f"{', '.join(changed)}. Save those first, then complete.",
            403,
            f"withdraw to ready with a reason, claim, update {', '.join(changed)}, then complete",
        )
        if not proposal_close_problems(db,old):
            return 'proposal_done'
        problems=verification_problems(db,old)
        if problems:
            raise Problem(
                403,
                'Not verified for auto-done, so a human must approve it: ' + '; '.join(problems),
                'not_verified',
                {
                    'problems': problems,
                    'next_action': 'leave it in review for Kevin, or withdraw to ready with a reason, claim, fix the '
                    'result (check it with validate_proof) and complete again',
                },
            )
        return 'auto_done'

    def review_submission(
            self, db: sqlite3.Connection, change: TaskChange, actor: str, reason: str | None
    ) -> tuple[str, list[str] | None]:
        old,values,data=change.old,change.values,change.data
        if reason is None:
            return self.reasonless_submission(db,old,values,actor)
        question=string(data,'reason',limit=10000) if data.get('reason') is not None else ''
        require_reason_fits(old,reason,question)
        require(
            reason!=SECURITY_CLOSE or actor not in CLOSER_AGENTS,
            'This agent closes security tickets itself; they do not wait in Kevin\'s review queue',
            403,
            CLOSER_NEXT_ACTION,
        )
        if reason!=PROPOSAL_REVIEW:
            return '', [f'review_reason {reason} waits for a human']
        changed=[key for key in ('title','work_type','labels') if values[key]!=old[key]]
        require(
            not changed,
            f"proposal_review is judged on the stored task; this request also changes {', '.join(changed)}. "
            'Save those first, then submit.',
            403,
            f"update_task {', '.join(changed)} first, then submit_for_review",
        )
        problems=proposal_close_problems(db,old)
        require(
            not problems,
            'This investigation cannot close on its document yet: '+'; '.join(problems),
            409,
            'fix the problems listed (submit_document for the ticket\'s document), then submit_for_review again',
        )
        values['status']='done'
        return PROPOSAL_REVIEW, None

    def reasonless_submission(
            self, db: sqlite3.Connection, old: dict, values: dict, actor: str
    ) -> tuple[str, list[str] | None]:
        if actor==HUMAN_ACTOR:
            return '', (self.submit_auto_done_problems(db,old,values,actor) if old['status']=='in_progress' else None)
        if old['status']!='in_progress':
            raise refuse_reasonless_submission(['only a claimed, in-progress task completes on submission'])
        problems=self.submit_auto_done_problems(db,old,values,actor)
        if problems:
            raise refuse_reasonless_submission(problems)
        values['status']='done'
        return 'submit', []

    def store_review_reason(self, db: sqlite3.Connection, key: str, change: TaskChange, reason: str | None) -> None:
        old,values,data=change.old,change.values,change.data
        if values['status']!='review':
            db.execute('UPDATE tasks SET review_reason=NULL,review_question=NULL WHERE id=?',(key,))
            return
        if old['status']=='review':
            return
        question=string(data,'reason',limit=10000) if reason=='decision' and data.get('reason') is not None else ''
        db.execute('UPDATE tasks SET review_reason=?,review_question=? WHERE id=?',(reason,question or None,key))

    def require_valid_superseding(self, db: sqlite3.Connection, old: dict, values: dict, actor: str) -> None:
        outcome=values['cancellation']
        if actor==HUMAN_ACTOR or not outcome or outcome['resolution']!='superseded' or old['status']=='cancelled':
            return
        problem=superseding_task_problem(db,old,outcome['reason'])
        require(not problem,'Cancelling as superseded: '+problem)

    def review_load(self) -> dict:
        with self.connect() as db:
            return review_load(db)

    def your_actions(self, filters: dict | None = None) -> dict:
        project=(filters or {}).get('project_id')
        owners=','.join('?' * len(USER_OWNERS))
        with self.connect() as db:
            self.require_project(db,project)
            rows=db.execute(
                f"SELECT id FROM tasks WHERE status='blocked' AND json_extract(blocker,'$.resolution.owner') IN "
                f"({owners}) AND (? IS NULL OR project_id=?){visible_task_sql(filters)} AND NOT EXISTS ("
                "SELECT 1 FROM dependencies d JOIN tasks t ON t.id=d.task_id JOIN tasks dep ON dep.id=d.depends_on "
                f"WHERE d.task_id=tasks.id AND {OPEN_PREREQUISITE_SQL}) ORDER BY updated_at,id",
                (*USER_OWNERS, project, project),
            ).fetchall()
            items=[action_item(self.task(db,row['id'],lean=True)) for row in rows]
            requeued=db.execute(
                'SELECT count(*) FROM events WHERE kind=? AND created_at>? AND (? IS NULL OR project_id=?)',
                (CLAIM_EXPIRED_REQUEUED, time.time() - 86400, project, project),
            ).fetchone()[0]
        return {'items': items, 'count': len(items), 'requeued_last_day': requeued}

    def probably_finished(self, filters: dict | None = None) -> dict:
        project=(filters or {}).get('project_id') or None
        with self.connect() as db:
            self.require_project(db,project)
            now=time.time()
            items=finished.find(db,project,now)
        return {'items': items, 'count': len(items), 'checked_at': now}

    def stuck_chains(self, filters: dict | None = None) -> dict:
        project=(filters or {}).get('project_id') or None
        with self.connect() as db:
            self.require_project(db,project)
            items=wait_graph.stuck(db,project)
        return {'items': items, 'count': len(items)}

    def complete_user_action(self, key: str, data: dict, actor: str, human: bool = False) -> dict:
        require(human,'Only Kevin, signed in to the web UI, can mark a manual action done',403)
        note=string(data,'note',limit=2000)
        with self.transaction() as db:
            old=self.task(db,key)
            key=old['id']
            self.refuse_while_question_open(db, key)
            require_current_version(data.get('version'),old['version'])
            owner=old['blocker']['resolution']['owner'] if old['blocker'] else None
            require(
                old['status']=='blocked' and owner in USER_OWNERS,
                'Only a blocked task waiting on your action can be marked done',
                409,
            )
            now=time.time()
            self.change_status(db, key, StatusChange('ready', actor, now))
            self.event(db,key,old['project_id'],'updated',actor,json.dumps({'status':'ready','blocker':None}))
            self.event(db,key,old['project_id'],'comment',actor,'Kevin: done'+(f'. {note}' if note else ''))
            return self.task(db,key)

    def review_submitter(self, db: sqlite3.Connection, key: str) -> str:
        for event in db.execute(
            "SELECT kind,actor,body FROM events WHERE task_id=? AND kind IN ('updated','review_decided') "
            'ORDER BY id DESC',
            (key,),
        ):
            try:
                body=json.loads(event['body'])
            except ValueError:
                continue
            if not isinstance(body,dict):
                continue
            status=body.get('status') if event['kind']=='updated' else body.get('to')
            if status:
                return event['actor'] if status=='review' else ''
        return ''

    def require_human_to_loosen_review(self, old: dict, values: dict, actor: str) -> None:
        if actor==HUMAN_ACTOR:
            return
        require_held_labels_kept(old, values['labels'], actor)
        require(
            old['status'] != 'review' or values['work_type'] == old['work_type'],
            'A task waiting in review cannot be retyped by an agent',
            403,
            'keep work_type; withdraw to ready with a reason first if the type is wrong',
        )

    def submit_auto_done_problems(self, db: sqlite3.Connection, old: dict, values: dict, actor: str) -> list[str]:
        if actor==HUMAN_ACTOR:
            return ['a human submission always waits for a human decision']
        if values['work_type']!=old['work_type'] or values['labels']!=old['labels']:
            return ['this update also changes work_type or labels; save those first, then submit']
        return verification_problems(db,values)

    def validate_proof(self, key: str, data: dict) -> dict:
        with self.connect() as db:
            task=self.task(db,key)
            result=data.get('result',task['result'])
            require(isinstance(result,str),'result must be text')
            problems=verification_problems(db,{**task,'result':result})
            return {'id':task['id'],'would_auto_done':not problems,'problems':problems,'proof_format':PROOF_FORMAT}

    def recently_auto_done(self, project: str | None = None, days: int = 14, limit: int = 20) -> list[dict]:
        since=time.time()-days*86400
        with self.connect() as db:
            rows = db.execute(
                """SELECT e.id,e.task_id,e.actor,e.body,e.created_at,t.title,
                t.project_id,t.version FROM events e JOIN tasks t ON t.id=e.task_id
                WHERE e.kind='auto_done' AND t.status='done' AND e.created_at>=? AND (? IS NULL OR e.project_id=?) \
ORDER BY e.id DESC LIMIT ?""",
                (since, project, project, limit),
            ).fetchall()
            return [
                {'event_id': row['id'], 'task_id': row['task_id'], 'title': row['title'],
                 'project_id': row['project_id'], 'version': row['version'], 'actor': row['actor'],
                 'note': json.loads(row['body']).get('note', AUTO_DONE_NOTE), 'auto_done_at': row['created_at']}
                for row in rows
            ]

    def reevaluate_reviews(self, actor: str, dry_run: bool = False) -> list[str]:
        with self.transaction() as db:
            return self.reevaluate_reviews_in(db,actor,dry_run)

    def reevaluate_reviews_in(self, db: sqlite3.Connection, actor: str, dry_run: bool = False) -> list[str]:
        moved=[]
        for row in db.execute("SELECT id FROM tasks WHERE status='review' ORDER BY id").fetchall():
            task=self.task(db,row['id'])
            waits = task['review_reason']==DECISION or unanswered_decision_review_at(db, task['id'])
            if waits or task['claim_active'] or verification_problems(db,task):
                continue
            moved.append(task['id'])
            if dry_run:
                continue
            now=time.time()
            self.change_status(db, task['id'], StatusChange('done', actor, now, {'claim_owner': None}))
            self.event(db,task['id'],task['project_id'],'auto_done',actor,json.dumps({'note':AUTO_DONE_NOTE,'via':'reevaluation','actor':actor}))
        return moved

    def migrate_reevaluate_reviews(self, db: sqlite3.Connection) -> None:
        db.execute(
            'CREATE TABLE IF NOT EXISTS one_off_migrations (name TEXT PRIMARY KEY, ran_at REAL NOT NULL, detail TEXT '
            'NOT NULL)'
        )
        name='BENCH-115-reevaluate-reviews'
        if db.execute('SELECT 1 FROM one_off_migrations WHERE name=?',(name,)).fetchone():
            return
        moved=self.reevaluate_reviews_in(db,'schema-migration')
        db.execute(
            'INSERT INTO one_off_migrations(name,ran_at,detail) VALUES(?,?,?)',
            (name, time.time(), json.dumps({'moved': moved})),
        )
        LOG.info('BENCH-115: auto-done %d reviewed tasks: %s',len(moved),', '.join(moved))

    def settle_restored_wait(self, db: sqlite3.Connection, key: str, parked_at: float, actor: str) -> None:
        finished = db.execute(
            "SELECT id FROM tasks WHERE status IN ('done','cancelled') AND coalesce(completed_at,updated_at)>=? "
            'AND (id IN (SELECT depends_on FROM dependencies WHERE task_id=?) '
            "OR id=(SELECT json_extract(blocker,'$.resolution.task_id') FROM tasks WHERE id=?)) ORDER BY id",
            (parked_at, key, key),
        ).fetchall()
        for row in finished:
            self.release_dependants(db, row['id'], actor, key)
        waiting = self._still_blocked_row(db, key)
        condition = wait_condition(json.loads(waiting['blocker'] or '{}')) if waiting else {}
        if condition.get('project'):
            self._release_waits_on_new_release(db, condition['project'], time.time())

    def release_dependants(
        self, db: sqlite3.Connection, key: str, actor: str, only: str | None = None,
    ) -> list[str]:
        rows = db.execute(
            "SELECT id FROM tasks WHERE status='blocked' AND kevin_hold IS NULL AND (id IN (SELECT task_id FROM "
            "dependencies WHERE depends_on=?) OR json_extract(blocker,'$.resolution.task_id')=?) AND id=coalesce(?,id)",
            (key, key, only),
        ).fetchall()
        released=[]
        for candidate in rows:
            row = self._still_blocked_row(db, candidate['id'])
            if row is None:
                continue
            blocker=json.loads(row['blocker']) if row['blocker'] else None
            named=(blocker or {}).get('resolution',{}).get('task_id') or ''
            owner=(blocker or {}).get('resolution',{}).get('owner')
            if not blocker or owner in USER_OWNERS:
                continue
            if blocker['cause'] not in PREREQUISITE_CAUSES and not named:
                continue
            if (blocker.get('resolution') or {}).get('condition') and not self._condition_met(db, row['id'], blocker):
                continue
            if db.execute(
                "SELECT 1 FROM dependencies d JOIN tasks dep ON dep.id=d.depends_on WHERE d.task_id=? AND "
                f"(dep.status NOT IN ('done','cancelled') OR {HELD_PREREQUISITE_SQL})",
                (row['id'],),
            ).fetchone():
                continue
            if ((blocker.get('resolution') or {}).get('condition') or {}).get('kind') == 'finished_live':
                released.append(row['id'])
                self._reassess_expired_block(db, row, time.time())
                continue
            if named and named!=key and self.task(db,named)['status'] not in TERMINAL:
                continue
            self.change_status(db, row['id'], StatusChange('ready', actor, time.time()))
            reason = f'{key} is finished and was the last ticket this one was waiting on'
            self.event(db, row['id'], row['project_id'], 'dependencies_released', actor,
                       json.dumps({'trigger': key, 'from': 'blocked', 'to': 'ready', 'reason': reason}))
            released.append(row['id'])
        return released

    def cancelled_dependants_warning(self, db: sqlite3.Connection, key: str) -> str:
        open_dependants = [
            r[0]
            for r in db.execute(
                "SELECT t.id FROM dependencies d JOIN tasks t ON t.id=d.task_id WHERE d.depends_on=? AND t.status NOT "
                "IN ('done','cancelled') ORDER BY t.id",
                (key,),
            )
        ]
        if not open_dependants:
            return ''
        return (
            f"{key} was cancelled, which counts as finished for its dependants: "
            f"{', '.join(open_dependants)}. Review whether they still make sense."
        )

    def review_task(self, key: str, data: dict, actor: str, human: bool = False) -> dict:
        require(human,'Task review decisions require a signed-in human in the web UI',403)
        action=string(data,'action',required=True)
        require_choice(action, ('approve', 'reject', 'request_changes'), 'task review action')
        feedback=string(data,'feedback',required=action in ('reject','request_changes'))
        with self.transaction() as db:
            old=self.task(db,key)
            key=old['id']
            self.refuse_while_question_open(db, key)
            require(
                type(data.get('version')) is int and data['version'] == old['version'],
                'Task changed; refresh it before deciding',
                409,
            )
            require(old['status']=='review','Only a task awaiting review can receive a decision',409)
            require(not old['claim_active'],'Wait for the active agent claim to finish before reviewing',409)
            if action in ('approve','reject'):
                children=self.gating_children(db,old)
                require(
                    not children,
                    f"Cannot close this task: {len(children)} subtickets open: "
                    f"{listed_ids(child['id'] for child in children)}",
                    409,
                )
            if action=='approve':
                require(
                    not old['blocked_by'],
                    f"Cannot approve this task: waiting on unfinished dependencies: {listed_ids(old['blocked_by'])}",
                    409,
                )
                require(
                    not db.execute(
                        "SELECT 1 FROM documents WHERE task_id=? AND status IN ('draft','in_review',"
                        f"'changes_requested') AND id NOT IN ({ASIDE_DRAFTS_SQL})",
                        (key,),
                    ).fetchone(),
                    'Review or request changes on every attached document first',
                    409,
                )
                status='done'
                result=old['result'] if old['result'].strip() else APPROVAL_RESULT
            elif action=='reject':
                status='cancelled'
                result=old['result'] if old['result'].strip() else 'Rejected by human review: '+feedback
            else:
                status='ready'
                result=old['result']
            left_out=[
                dict(row) for row in db.execute(
                    f'SELECT id AS document_id,revision FROM documents WHERE task_id=? AND id IN ({ASIDE_DRAFTS_SQL})',
                    (key,),
                )
            ]
            now=time.time()
            self.change_status(db, key, StatusChange(status, actor, now, {'result': result, 'claim_owner': None}))
            decided={'action':action,'feedback':feedback,'from':'review','to':status}
            if left_out:
                decided['drafts_not_covered']=left_out
            self.event(db,key,old['project_id'],'review_decided',actor,json.dumps(decided))
            return self.task(db,key)

    def record_recovery(self, db: sqlite3.Connection, task: dict, actor: str, reason: str) -> None:
        self.event(db,task['id'],task['project_id'],'claim',actor,'recovered')
        self.event(db,task['id'],task['project_id'],'claim_recovered',actor,json.dumps({'old_owner':task['claim_owner'],'new_owner':actor,'reason':reason}))

    def record_next_task_claim(self, db: sqlite3.Connection, previous: dict, actor: str) -> None:
        if previous['status'] != 'in_progress':
            self.event(db,previous['id'],previous['project_id'],'claim',actor,'claim')
        elif previous['claim_owner'] == actor:
            self.event(db,previous['id'],previous['project_id'],'claim_resumed',actor,json.dumps({'owner':actor,'via':'next_task','reason':NEXT_TASK_RECOVERY_REASON}))
        else:
            self.record_recovery(db,previous,actor,NEXT_TASK_RECOVERY_REASON)

    def claim(
            self, data: dict, actor: str, key: str | None = None, token: str | None = None, action: str = 'claim'
    ) -> dict:
        work_type = data.get('work_type')
        require_optional_choice(work_type, WORK_TYPES, 'work_type')
        authenticated = data.get(CLAIM_AUTHENTICATED) is True
        data = {name: value for name, value in data.items() if name != CLAIM_AUTHENTICATED}
        ttl = data.get('lease_seconds',1800)
        require(type(ttl) is int and MIN_LEASE_SECONDS <= ttl <= MAX_LEASE_SECONDS, 'lease_seconds must be 60–86400')
        warnings = self.gate('release', key, data, actor) if action == 'release' else []
        with self.transaction() as db:
            req = ClaimRequest(data, actor, token, action, time.time(), ttl)
            req.authenticated = authenticated
            if not key:
                key = self._claim_next_key(db, req, work_type)
            task = self.task(db,key)
            key = task['id']
            self.refuse_while_question_open(db, key)
            reason, resumed = self._claim_authorize(db, task, req)
            req.new_owner = actor
            if action=='transfer':
                req.new_owner=agent_name(string(data,'to_owner',required=True,limit=120))
                require(req.new_owner!=actor,'to_owner must differ from the current owner')
            self._claim_write(db, task, req)
            self._claim_record(db, task, req, (reason, resumed))
            self.keep_on_kevins_list(db, task, actor, data.get(OFF_KEVIN_LIST))
            if action == 'release':
                ticket_format.write_now(db, key, data, actor)
                self.record_warnings(db, (key, task['project_id']), actor, ('release', warnings))
            result = self.task(db,key)
            if req.skipped_claim:
                with_warnings(result, f'{req.skipped_claim} {SKIPPED_CLAIM_NOTE}')
            if action == 'heartbeat':
                return lease_receipt(result, req.token)
            if action != 'release':
                result['claim_token'] = req.token
            result['documents'] = self.document_summaries(db,key)
            result['project'] = self.project(db,task['project_id'])
            if action == 'release' and result['status'] == 'blocked':
                with_warnings(result, wait_warnings(data.get('blocker'), result['blocker']))
            if action == 'claim':
                result['now'] = ticket_format.now_block(db, result)
        if action == 'claim' and data.get('view') == 'brief':
            return self.started_brief(result)
        return ticket_format.warned(result, warnings)

    def started_brief(self, started: dict) -> dict:
        try:
            brief = self.brief(started['id'])
        except Exception:
            LOG.exception('Short read failed after claiming %s', started['id'])
            brief = {name: started[name] for name in ('id', 'version', 'title')}
            brief['brief_error'] = 'The claim holds. The short read failed; call task to read the ticket.'
        project = started['project']
        brief.update({name: started[name] for name in ('claim_token', 'claim_until', 'lease_seconds', 'warnings')
                      if name in started})
        brief['project'] = {name: project[name] for name in ('id', 'repo_url', 'locations') if project[name]}
        return brief

    def brief(self, key: str, options: ticket_brief.ReadOptions | None = None) -> dict:
        task = self.detail(key, related=False)
        with self.connect() as db:
            return ticket_brief.render(db, task, options or ticket_brief.ReadOptions())

    def _claim_next_key(self, db: sqlite3.Connection, req: ClaimRequest, work_type: str | None) -> str:
        data = req.data
        require(req.action=='claim', 'Task ID required')
        require(
            data.get('project_id'),
            'claim needs either a task id (claim that task) or project_id (claim the next ready task in that '
            'project)',
        )
        project = string(data,'project_id',required=True)
        self.project(db,project)
        self.require_project_open(db,project)
        row = self._candidate_rows(db, project, work_type, req, recovery=bool(data.get('reason')))
        if row is None:
            raise Problem(404, 'No ready tasks available' + self._skipped_note(db, project, work_type, req),
                          'no_ready_tasks')
        if not data.get('reason'):
            stalled = self._stalled_candidate(db, project, work_type, req)
            req.skipped_claim = '' if stalled == row[0] else stalled
        return row[0]

    def _candidate_rows(self, db: sqlite3.Connection, project: str, work_type: str | None,
                        req: ClaimRequest, recovery: bool) -> tuple[str, str] | None:
        stale_after = req.now - 300
        return db.execute(
            '''SELECT t.id, t.status FROM tasks t WHERE project_id=? AND (? IS NULL OR work_type=?) AND
            ((status='ready' AND (claim_until IS NULL OR claim_until<=?)) OR (status='in_progress' AND \
(? OR claim_owner=?) AND \
(claim_until IS NULL OR claim_until<=? OR (priority<=1 AND
                max(t.updated_at,coalesce((SELECT max(e.created_at) FROM events e WHERE e.task_id=t.id AND \
e.kind IN \
('comment','activity','checkpoint','updated','claim','claim_recovered','claim_resumed','claim_transferred')),t.updated_at))<?))))
            AND NOT EXISTS (SELECT 1 FROM tasks child WHERE child.parent_id=t.id AND child.status NOT IN \
('done','cancelled'))
            AND NOT EXISTS (SELECT 1 FROM dependencies d JOIN tasks dep ON dep.id=d.depends_on WHERE \
d.task_id=t.id AND '''
            + OPEN_PREREQUISITE_SQL + ')' + DISPATCHABLE_SQL + f' AND {not_open_question_sql("t.id")}'
            f' ORDER BY priority,{SCORE_ORDER_SQL},created_at,id LIMIT 1',
            (project, work_type, work_type, req.now, recovery, req.actor, req.now, stale_after),
        ).fetchone()

    def _stalled_candidate(self, db: sqlite3.Connection, project: str, work_type: str | None,
                           req: ClaimRequest) -> str:
        row = self._candidate_rows(db, project, work_type, req, recovery=True)
        if row is None or row[1] != 'in_progress':
            return ''
        priority = db.execute('SELECT priority FROM tasks WHERE id=?', (row[0],)).fetchone()[0]
        return row[0] if priority <= 1 else ''

    def _skipped_note(self, db: sqlite3.Connection, project: str, work_type: str | None, req: ClaimRequest) -> str:
        if req.data.get('reason'):
            return ''
        stalled = self._stalled_candidate(db, project, work_type, req)
        return f'; {stalled} {SKIPPED_CLAIM_NOTE}' if stalled else ''

    def require_no_open_subtickets(self, db: sqlite3.Connection, key: str) -> None:
        require(
            not any(child['status'] not in TERMINAL for child in self.descendants(db, key)),
            'Work on unfinished subtickets before claiming their parent',
            409,
        )

    def parker_may_finish(self, db: sqlite3.Connection, task: dict, actor: str) -> bool:
        if task['status'] != 'blocked' or task['claim_active'] or task['blocked_by'] or task['kevin_hold']:
            return False
        if (task['blocker'] or {}).get('resolution', {}).get('owner') != 'agent':
            return False
        if security_marked(task['labels']) or human_hold_labels(task):
            return False
        if not self.parked_by(db, task['id'], actor):
            return False
        self.require_project_open(db, task['project_id'])
        self.require_no_open_subtickets(db, task['id'])
        refuse_held(db, task)
        return True

    def parker_delivered(self, db: sqlite3.Connection, task: dict, actor: str) -> bool:
        if not self.parker_may_finish(db, task, actor):
            return False
        receipt = db.execute(
            "SELECT body FROM events WHERE task_id=? AND kind='task_delivered' AND id>? ORDER BY id DESC LIMIT 1",
            (task['id'], last_claim_event(db, task['id'])['id']),
        ).fetchone()
        return receipt is not None and json.loads(receipt['body'])['health_status'] == 'healthy'

    def _claim_authorize(self, db: sqlite3.Connection, task: dict, req: ClaimRequest) -> tuple[str, bool]:
        if req.action in ('heartbeat','release','transfer'):
            resumed=req.action=='heartbeat' and not task['claim_active']
            if req.action=='heartbeat':
                self.guard_heartbeat(db,task['id'],req.actor,req.token)
            else:
                self.guard_claim(db,task['id'],req.actor,req.token,True)
            return '', resumed
        key = task['id']
        self.require_project_open(db,task['project_id'])
        self.require_no_open_subtickets(db, key)
        unblocking = (
            task['status'] == 'blocked' and not task['blocked_by'] and self.parked_by(db, key, req.actor)
        )
        if task['blocked_by']:
            blocking = [
                {'id': r[0], 'status': r[1]}
                for r in db.execute(
                    f"SELECT id,status FROM tasks WHERE id IN ({','.join('?' * len(task['blocked_by']))}) ORDER BY id",
                    task['blocked_by'],
                )
            ]
            raise Problem(
                409,
                f"Task {key} waits on unfinished dependencies: "
                + ', '.join(f"{b['id']} ({b['status']})" for b in blocking)
                + '. Finish them (re-point or remove a cancelled one) or pick from ready_queue with claimable=true.',
                'unfinished_dependencies',
                {'task_status': task['status'], 'blocking': blocking},
            )
        if not (task['status'] in ('ready', 'in_progress') or unblocking):
            raise Problem(
                409,
                f"Task {key} is {task['status']}, not ready. Pick a task from ready_queue with claimable=true.",
                'task_not_ready',
                {'task_status': task['status']},
            )
        if not (task['status'] == 'in_progress' and task['claim_owner'] == req.actor):
            refuse_held(db, task)
        if task['status']=='in_progress':
            return self._claim_recovery(db, task, req)
        if unblocking:
            return string(req.data, 'reason', required=True, limit=2000), True
        require(not task['claim_active'],'Task already has an active claim',409)
        return '', False

    def _claim_recovery(self, db: sqlite3.Connection, task: dict, req: ClaimRequest) -> tuple[str, bool]:
        lease_expired=not task['claim_until'] or task['claim_until']<=req.now
        activity = db.execute(
            "SELECT max(?,coalesce(max(created_at),?)) FROM events WHERE task_id=? AND kind IN ('comment','activity',"
            "'checkpoint','updated','claim','claim_recovered','claim_resumed','claim_transferred')",
            (task['updated_at'], task['updated_at'], task['id']),
        ).fetchone()[0]
        stalled=task['priority']<=1 and activity<req.now-300
        if not (lease_expired or stalled):
            own = task['claim_owner'] == req.actor
            raise Problem(
                409,
                'Task has an active claim; only an expired or stalled P0/P1 claim can be recovered',
                'claim_active',
                {
                    'claim_owner': task['claim_owner'],
                    'claim_until': task['claim_until'],
                    'next_action': own_claim_next_action(task['id'], task['claim_until']) if own
                    else f"stop: {task['claim_owner']} owns {task['id']}; comment on it instead",
                },
            )
        resumed=lease_expired and task['claim_owner']==req.actor
        reason = (
            string(req.data, 'reason', required=not resumed, limit=2000)
            or 'Resumed by the same agent after lease expiry'
        )
        return reason, resumed

    def _claim_write(self, db: sqlite3.Connection, task: dict, req: ClaimRequest) -> None:
        key = task['id']
        if req.action=='release':
            self._claim_release(db, key, req)
            if (req.data.get('to_status') or 'ready') == 'blocked':
                self._classify_block(db, task, req.actor, req.data['blocker'])
                self.record_blocking_dependency(db, key, validate_blocker(req.data.get('blocker')), req.actor)
                wait_graph.refuse_cycle(db, [key], f'Cannot block {key}: ')
        elif req.action=='transfer':
            req.token = secrets.token_urlsafe(32)
            self._hold_claim(db, key, req, 1, {'claim_owner_authenticated': 0})
        else:
            req.token = req.token if req.action=='heartbeat' else secrets.token_urlsafe(32)
            version_step = 0 if req.action=='heartbeat' else 1
            keeps = req.action == 'heartbeat' and req.authenticated
            identity = {} if keeps else {'claim_owner_authenticated': int(req.authenticated)}
            self._hold_claim(db, key, req, version_step, identity)

    def _hold_claim(
        self, db: sqlite3.Connection, key: str, req: ClaimRequest, version_step: int, identity: dict[str, int]
    ) -> None:
        claim = {'claim_owner': req.new_owner, 'claim_token': req.token, 'claim_until': req.now + req.ttl, **identity}
        self.change_status(db, key, StatusChange('in_progress', req.actor, req.now, claim, version_step))

    def _claim_release(self, db: sqlite3.Connection, key: str, req: ClaimRequest) -> None:
        to_status=req.data.get('to_status') or 'ready'
        require_choice(to_status, RELEASE_STATUSES, 'to_status')
        require(
            to_status == 'blocked' or req.data.get('blocker') is None,
            'A blocker is only kept with to_status=blocked; pass to_status=blocked or drop the blocker',
        )
        if to_status=='blocked':
            blocker=with_wait_author(validate_blocker(req.data.get('blocker')), req.actor, True)
            refuse_agent_kevin_blocker(blocker, req.actor)
            require(
                blocker is not None,
                'Releasing to blocked needs a structured blocker (cause, reason, resolution)',
            )
            self.change_status(
                db, key, StatusChange('blocked', req.actor, req.now, {'blocker': json.dumps(blocker)})
            )
        else:
            require(
                req.data.get('blocker') is None,
                'A blocker is kept only with to_status=blocked: add to_status=blocked to park the task, '
                'or omit blocker to return it to ready',
            )
            self.change_status(db, key, StatusChange('ready', req.actor, req.now))

    def _claim_record(self, db: sqlite3.Connection, task: dict, req: ClaimRequest, outcome: tuple[str, bool]) -> None:
        reason, resumed = outcome
        key, actor, action = task['id'], req.actor, req.action
        if resumed:
            self.event(
                db,
                key,
                task['project_id'],
                'claim_resumed',
                actor,
                json.dumps(
                    {
                        'owner': actor,
                        'via': action,
                        'reason': reason if action == 'claim' else 'heartbeat after lease expiry',
                    }
                    | ({'from': 'blocked', 'blocker': task['blocker']} if task['status'] == 'blocked' else {})
                ),
            )
        elif action=='transfer':
            self.event(db,key,task['project_id'],'claim_transferred',actor,json.dumps({'old_owner':actor,'new_owner':req.new_owner,'reason':string(req.data,'reason',limit=2000)}))
        elif action == 'release' and (req.data.get('to_status') or 'ready') == 'blocked':
            blocker = json.loads(db.execute('SELECT blocker FROM tasks WHERE id=?', (key,)).fetchone()[0])
            body = {'status': 'blocked', 'blocker': blocker, 'reason': string(req.data, 'reason') or action}
            self.event(db, key, task['project_id'], action, actor, json.dumps(body))
        elif action != 'heartbeat':
            if action=='claim' and task['status']=='in_progress':
                self.record_recovery(db,task,actor,reason)
            else:
                self.event(db,key,task['project_id'],action,actor,string(req.data,'reason') or action)

    def next_task(self, data: dict, actor: str) -> dict:
        complete_current = data.get('complete_current')
        project_id = string(data, 'project_id') if data.get('project_id') else None
        milestone_id = string(data, 'milestone_id').upper() if data.get('milestone_id') else None
        work_type = data.get('work_type')
        require_optional_choice(work_type, WORK_TYPES, 'work_type')
        ttl = data.get('lease_seconds', 1800)
        require(type(ttl) is int and MIN_LEASE_SECONDS <= ttl <= MAX_LEASE_SECONDS, 'lease_seconds must be 60–86400')

        with self.transaction() as db:
            self.require_project(db, project_id)
            now = time.time()
            completed_task = None
            if complete_current is not None:
                completed_task = self._next_complete_current(db, complete_current, actor, now)

            if project_id:
                self.project(db, project_id)
            if milestone_id:
                self.milestone(db, milestone_id)

            sql, args = self._next_task_query(now, project_id, milestone_id, work_type)
            row = db.execute(sql, args).fetchone()

            next_task_result = None
            if row is not None:
                next_task_result = self._next_start(db, row[0], ClaimRequest(data, actor, None, 'claim', now, ttl))

        if data.get('view') == 'brief':
            completed_task = completed_task and {k: completed_task[k] for k in ('id', 'status', 'version')}
            next_task_result = next_task_result and self.started_brief(next_task_result)
        return {'completed_task': completed_task, 'next_task': next_task_result}

    def _next_complete_current(self, db: sqlite3.Connection, complete_current: object, actor: str, now: float) -> dict:
        require(isinstance(complete_current, dict), 'complete_current must be an object')
        current_id = string(complete_current, 'id', required=True)
        version = complete_current.get('version')
        require(type(version) is int, 'version must be an integer')
        require(
            complete_current.get('claim_token'),
            'complete_current.claim_token is required; send the claim_token that claim or next_task returned',
        )
        token = string(complete_current, 'claim_token', required=True)
        result = string(complete_current, 'result', required=True)
        require(bool(result.strip()), 'Completing a task requires result (summary and evidence)')

        old = self.task(db, current_id)
        key = old['id']
        require_current_version(version, old['version'])
        self.guard_claim(db, key, actor, token, required=True)
        require(old['status'] == 'in_progress', 'Only in_progress tasks can be completed', 409)
        self.require_no_human_hold(db, old, actor)
        self.require_proof_block(db, old, {**old, 'status': 'done', 'result': result})
        require(not self.gating_children(db, old),
                'Finish or cancel all subtickets before closing the parent', 409)
        require(not old['blocked_by'], 'Unfinished dependencies block this transition', 409)
        require(
            not has_unreviewed_review_documents(db, key),
            'Finish document reviews before completing this task (proposal, research and decision documents '
            'need a review decision)',
            409,
        )

        complexity = complete_current.get('complexity')
        if complexity is not None:
            require(
                type(complexity) is int
                and not isinstance(complexity, bool)
                and 1 <= complexity <= MAX_COMPLEXITY,
                'complexity must be an integer from 1 to 10 or null',
            )
            db.execute('UPDATE tasks SET complexity=? WHERE id=?', (complexity, key))

        self.change_status(db, key, StatusChange('done', actor, now, {'result': result}))
        changes = {'status': 'done', 'result': result}
        if complexity is not None:
            changes['complexity'] = complexity
        self.event(db, key, old['project_id'], 'updated', actor, json.dumps(changes))
        return self.task(db, key)

    def reindex_task(self, db: sqlite3.Connection, key: str, now: float) -> None:
        task = self.task(db, key, lean=True)
        body_text = '\n'.join(
            part for part in (task['description'], task['acceptance'], task['result']) if part and part.strip()
        )
        index_search_item(
            db, 'tasks', key, task['project_id'], key, '', '', task['created_by'], now, task['title'].strip(), body_text
        )

    @staticmethod
    def _next_task_query(
        now: float, project_id: str | None, milestone_id: str | None, work_type: str | None
    ) -> tuple[str, list]:
        sql = '''SELECT t.id FROM tasks t
            WHERE (status='ready' OR (status='in_progress' AND claim_until<=?))
              AND (claim_until IS NULL OR claim_until<=?)
              AND NOT EXISTS (SELECT 1 FROM tasks child WHERE child.parent_id=t.id AND child.status NOT IN \
('done','cancelled'))
              AND NOT EXISTS (SELECT 1 FROM dependencies d JOIN tasks dep ON dep.id=d.depends_on WHERE \
d.task_id=t.id AND ''' + OPEN_PREREQUISITE_SQL + ''')
              AND t.project_id IN (SELECT id FROM projects WHERE status='active')''' + DISPATCHABLE_SQL
        sql += f' AND {not_open_question_sql("t.id")}'
        args = [now, now]

        if project_id:
            sql += ' AND t.project_id=?'
            args.append(project_id)
        if milestone_id:
            sql += ''' AND t.id IN (WITH RECURSIVE scope(id,milestone_id) AS (
                SELECT id,milestone_id FROM tasks WHERE parent_id IS NULL UNION ALL
                SELECT c.id,coalesce(c.milestone_id,s.milestone_id) FROM tasks c JOIN scope s ON c.parent_id=s.id)
                SELECT id FROM scope WHERE milestone_id=?)'''
            args.append(milestone_id)
        if work_type:
            sql += ' AND t.work_type=?'
            args.append(work_type)

        sql += f' ORDER BY priority, {SCORE_ORDER_SQL}, created_at, id LIMIT 1'
        return sql, args

    def _next_start(self, db: sqlite3.Connection, next_id: str, req: ClaimRequest) -> dict:
        self.refuse_while_question_open(db, next_id)
        previous = self.task(db, next_id)
        token = secrets.token_urlsafe(32)
        until = req.now + req.ttl
        signed_in = int(req.data.get(CLAIM_AUTHENTICATED) is True)
        claim = {'claim_owner': req.actor, 'claim_token': token, 'claim_until': until,
                 'claim_owner_authenticated': signed_in}
        self.change_status(db, next_id, StatusChange('in_progress', req.actor, req.now, claim))
        task = self.task(db, next_id)
        self.record_next_task_claim(db, previous, req.actor)
        task['claim_token'] = token
        task['claim_until'] = until
        task['lease_seconds'] = req.ttl
        task['documents'] = self.document_summaries(db, next_id)
        task['project'] = self.project(db, task['project_id'])
        return task

    def checkpoint(self, key: str, data: dict, actor: str, token: str) -> dict:
        fields=('worktree_path','git_branch','last_commit_sha','progress_summary','step')
        require(isinstance(data,dict) and not set(data).difference(fields, ticket_schema.NOW_NAMES),
                'Unknown checkpoint fields')
        warnings = self.gate('checkpoint', key, data, actor)
        checkpoint = {
            name: string(data, name, default='', limit=4000 if name in ('progress_summary', 'step') else 1000)
            for name in fields
        }
        require(any(checkpoint.values()) or any(data.get(name) for name in ticket_schema.NOW_NAMES),
                'At least one checkpoint field is required')
        with self.transaction() as db:
            task=self.task(db,key)
            key=task['id']
            self.guard_claim(db,key,actor,token,required=True)
            checkpoint={name:value for name,value in checkpoint.items() if value}
            now=time.time()
            db.execute(
                'UPDATE tasks SET recovery_checkpoint=coalesce(?,recovery_checkpoint),version=version+1,updated_at=?,'
                'updated_by=? WHERE id=?',
                (json.dumps(checkpoint) if checkpoint else None, now, actor, key),
            )
            self.event(db,key,task['project_id'],'checkpoint',actor,json.dumps(checkpoint))
            ticket_format.write_now(db, key, data, actor)
            self.record_warnings(db, (key, task['project_id']), actor, ('checkpoint', warnings))
            saved = self.task(db,key)
        return ticket_format.warned(saved, warnings)

    def ready_queue(self, filters: dict | None = None) -> dict:
        filters=filters or {}
        limit, offset = page_numbers(filters, 100, 500)
        work_type=filters.get('work_type') or None
        require_optional_choice(work_type, WORK_TYPES, 'work_type')
        project=filters.get('project_id') or None
        sql = """SELECT t.id FROM tasks t WHERE t.status='ready' AND (t.claim_until IS NULL OR t.claim_until<=?)
            AND NOT EXISTS (SELECT 1 FROM dependencies d JOIN tasks dep ON dep.id=d.depends_on WHERE d.task_id=t.id \
AND """ + OPEN_PREREQUISITE_SQL + """)
            AND NOT EXISTS (SELECT 1 FROM tasks child WHERE child.parent_id=t.id AND child.status NOT IN \
('done','cancelled'))
            AND (? IS NULL OR t.project_id=?) AND (? IS NULL OR t.work_type=?)"""
        claimable_only=is_truthy(filters.get('claimable'))
        if claimable_only or not include_paused(filters):
            sql+=" AND t.project_id IN (SELECT id FROM projects WHERE status='active')"
        args=[time.time(),project,project,work_type,work_type]
        if filters.get('milestone_id'):
            sql+=""" AND t.id IN (WITH RECURSIVE scope(id,milestone_id) AS (
                SELECT id,milestone_id FROM tasks WHERE parent_id IS NULL UNION ALL
                SELECT c.id,coalesce(c.milestone_id,s.milestone_id) FROM tasks c JOIN scope s ON c.parent_id=s.id)
                SELECT id FROM scope WHERE milestone_id=?)"""
            args.append(str(filters['milestone_id']).upper())
        resolved_sql = """SELECT t.id FROM tasks t WHERE t.status='blocked'
            AND EXISTS (SELECT 1 FROM dependencies d WHERE d.task_id=t.id)
            AND NOT EXISTS (SELECT 1 FROM dependencies d JOIN tasks dep ON dep.id=d.depends_on WHERE d.task_id=t.id \
AND """ + OPEN_PREREQUISITE_SQL + """)
            AND (? IS NULL OR t.project_id=?) AND (? IS NULL OR t.work_type=?) ORDER BY t.priority,t.created_at,t.id"""
        with self.connect() as db:
            if project:
                self.project(db,project)
            require_known_reference(db, filters, 'milestone_id')
            sql+=dispatchable_sql(db)
            total=db.execute('SELECT count(*) FROM ('+sql+')',args).fetchone()[0]
            order = f' ORDER BY t.priority,{SCORE_ORDER_SQL},t.created_at,t.id LIMIT ? OFFSET ?'
            page = db.execute(sql + order, [*args, limit, offset])
            items = self.tasks_by_id(db, [r['id'] for r in page])
            resolved = [] if claimable_only else [
                r['id'] for r in db.execute(resolved_sql, [project, project, work_type, work_type])
            ]
            return {
                'items': items,
                'limit': limit,
                'offset': offset,
                'total': total,
                'next_offset': offset + len(items) if offset + len(items) < total else None,
                'dependencies_resolved': [task_summary(task) for task in self.tasks_by_id(db, resolved)],
            }

    def interrupted_tasks(self, filters: dict | None = None) -> dict:
        filters=filters or {}
        limit, offset = page_numbers(filters, 100, 500)
        project=filters.get('project_id') or None
        with self.connect() as db:
            self.require_project(db,project)
            now=time.time()
            stale_after=now-300
            no_progress_after=now-NO_PROGRESS_SECONDS
            progress = (
                "coalesce((SELECT max(e.created_at) FROM events e WHERE e.task_id=tasks.id AND e.kind IN ("
                + PROGRESS_EVENT_SQL
                + ")),updated_at)"
            )
            rows = db.execute(
                '''SELECT id, max(updated_at,coalesce((SELECT max(e.created_at) FROM events e WHERE \
e.task_id=tasks.id AND e.kind IN \
('comment','activity','checkpoint','updated','claim','claim_recovered',\
'claim_resumed','claim_transferred')),updated_at)) AS \
last_activity,
                '''
                + progress
                + ''' AS last_progress
                FROM tasks WHERE status='in_progress'
                AND (claim_until IS NULL OR claim_until<=? OR (priority<=1 AND max(updated_at,coalesce((SELECT \
max(e.created_at) FROM events e WHERE e.task_id=tasks.id AND e.kind IN \
('comment','activity','checkpoint','updated','claim','claim_recovered','claim_resumed','claim_transferred')),updated_at))<?)
                     OR '''
                + progress
                + '''<?)
                AND (? IS NULL OR project_id=?)
                ORDER BY priority,last_activity,id LIMIT ? OFFSET ?''',
                (now, stale_after, no_progress_after, project, project, limit, offset),
            ).fetchall()
            items=[]
            for row in rows:
                item=self.task(db,row['id'])
                item['last_activity_at']=row['last_activity']
                item['stalled_for_seconds']=max(0,int(now-row['last_activity']))
                item['last_progress_at']=row['last_progress']
                item['interruption_reason']=interruption_reason(item,row['last_activity'],row['last_progress'],now)
                items.append(item)
            return {'items':items,'limit':limit,'offset':offset}

    def requeue_expired_claims(
            self, now: float | None = None, grace_seconds: float = LEASE_REQUEUE_GRACE_SECONDS
    ) -> list[dict]:
        now = time.time() if now is None else float(now)
        requeued = []
        with self.transaction() as db:
            rows = db.execute(
                """SELECT t.id, t.project_id, t.claim_owner, t.claim_until,
                max(t.updated_at, coalesce((SELECT max(e.created_at) FROM events e WHERE e.task_id=t.id),0))
                    AS last_activity
                FROM tasks t WHERE t.status='in_progress' AND t.claim_until IS NOT NULL AND t.claim_until<=?
                AND t.updated_at<=t.claim_until
                AND NOT EXISTS (SELECT 1 FROM events e WHERE e.task_id=t.id AND e.created_at>t.claim_until)
                ORDER BY t.id""",
                (now - grace_seconds,),
            ).fetchall()
            for row in rows:
                self.change_status(db, row['id'], StatusChange('ready', SWEEP_ACTOR, now))
                body = {
                    'old_owner': row['claim_owner'],
                    'lease_expired_at': row['claim_until'],
                    'last_activity_at': row['last_activity'],
                    'grace_seconds': grace_seconds,
                }
                self.event(db, row['id'], row['project_id'], CLAIM_EXPIRED_REQUEUED, SWEEP_ACTOR, json.dumps(body))
                requeued.append({'id': row['id'], **body})
        return requeued

    def expire_blocks(self, now: float | None = None) -> list[dict]:
        now = time.time() if now is None else float(now)
        expired = []
        open_clause = not_open_question_sql('t.id')
        with self.transaction() as db:
            rows = db.execute(
                f"""SELECT t.id, t.project_id, t.blocker FROM tasks t WHERE t.status='blocked'
                AND json_valid(t.blocker) AND json_extract(t.blocker,'$.resolution.owner')='agent'
                AND json_extract(t.blocker,'$.check_after')<=?
                AND t.kevin_hold IS NULL AND {open_clause}
                AND NOT EXISTS (SELECT 1 FROM dependencies d JOIN tasks p ON p.id=d.depends_on
                    WHERE d.task_id=t.id AND p.status NOT IN ({','.join('?' * len(TERMINAL))}))
                ORDER BY t.id""",
                (now, *TERMINAL),
            ).fetchall()
            for row in rows:
                current = self._still_blocked_row(db, row['id'])
                if current is not None:
                    expired.append(self._reassess_expired_block(db, current, now))
        return expired

    @staticmethod
    def _still_blocked_row(db: sqlite3.Connection, key: str) -> sqlite3.Row | None:
        return db.execute("SELECT * FROM tasks WHERE id=? AND status='blocked'", (key,)).fetchone()

    def _last_block_expiry(self, db: sqlite3.Connection, key: str) -> dict | None:
        row = db.execute(
            'SELECT body FROM events WHERE task_id=? AND kind=? ORDER BY id DESC LIMIT 1', (key, BLOCK_EXPIRED)
        ).fetchone()
        return json.loads(row[0]) if row else None

    def _unchanged_expiries(self, db: sqlite3.Connection, key: str, blocker: dict) -> int:
        rows = db.execute(
            'SELECT body FROM events WHERE task_id=? AND kind=? AND json_valid(body) ORDER BY id DESC',
            (key, BLOCK_EXPIRED),
        ).fetchall()
        count = 0
        for row in rows:
            body = json.loads(row[0])
            if body.get('result') in ('retry_changed_evidence', 'retry_condition_met'):
                break
            if 'blocker' in body and evidence_of(body['blocker']) != evidence_of(blocker):
                break
            count += 1
        return count

    def _condition_met(self, db: sqlite3.Connection, key: str, blocker: dict) -> bool:
        condition = (blocker.get('resolution') or {}).get('condition')
        if not condition:
            return False
        if condition['kind'] == 'hold_cleared':
            return self._label_cleared(db, key, condition['label'])
        return commit_is_live(db, condition['project'], condition['commit'])

    @staticmethod
    def _label_cleared(db: sqlite3.Connection, key: str, label: str) -> bool:
        row = db.execute('SELECT labels FROM tasks WHERE id=?', (key,)).fetchone()
        return row is not None and label_key(label) not in label_keys(json.loads(row[0]))

    @staticmethod
    def _require_live_release_writer(actor: str, human: bool, verified_agent: str | None) -> None:
        require(
            human or (verified_agent is not None and verified_agent == actor and actor in LIVE_RELEASE_WRITERS),
            'Only a human session or a listed release writer may record a live release',
            403,
        )

    def void_live_release(self, release_id: int, reason: str, actor: str, human: bool = False,
                          verified_agent: str | None = None) -> dict:
        self._require_live_release_writer(actor, human, verified_agent)
        clean = reason.strip()
        require(bool(clean) and len(clean) <= RELEASE_ID_LIMIT * 5, 'reason is required and at most 1000 characters')
        with self.transaction() as db:
            row = db.execute(
                'SELECT id,project_id,commit_sha,voided_at FROM live_releases WHERE id=?', (release_id,),
            ).fetchone()
            require(row is not None, 'Live release not found', 404)
            require(row['voided_at'] is None, 'Live release is already voided', 409)
            db.execute(
                'UPDATE live_releases SET voided_at=?,voided_by=?,void_reason=? WHERE id=?',
                (time.time(), actor, clean, release_id),
            )
        return {'id': release_id, 'project_id': row['project_id'], 'commit_sha': row['commit_sha'], 'voided': True}

    def record_live_release(
        self, project_id: str, data: dict, actor: str, human: bool = False, verified_agent: str | None = None,
    ) -> dict:
        self._require_live_release_writer(actor, human, verified_agent)
        require(isinstance(data, dict), 'Live release must be a JSON object')
        unknown = sorted(set(data) - {'commit_sha', 'release_id', 'covers', 'removed', 'confirmed', 'landed'})
        require(not unknown, f"Unknown live release fields: {', '.join(unknown)}")
        commit = str(data.get('commit_sha') or '')
        release_id = str(data.get('release_id') or '').strip()
        covers = data.get('covers')
        require(COMMIT_PATTERN.match(commit) is not None, 'commit_sha must be 7 to 40 lowercase hex characters')
        require(
            bool(release_id) and len(release_id) <= RELEASE_ID_LIMIT,
            f'release_id is required and at most {RELEASE_ID_LIMIT} characters',
        )
        require(
            isinstance(covers, list) and commit in covers
            and all(isinstance(item, str) and COMMIT_PATTERN.match(item) for item in covers),
            'covers must list commit_sha and other commits, all as lowercase hex',
        )
        removed = data.get('removed', [])
        require(
            isinstance(removed, list) and commit not in removed
            and all(isinstance(item, str) and COMMIT_PATTERN.match(item) for item in removed),
            'removed must list commits this release reverted or removed, as lowercase hex, never commit_sha',
        )
        listed = sorted(set(covers))
        confirmed = self._confirmed_tickets(data.get('confirmed'), listed, verified_agent)
        landed = self._landed_tickets(data.get('landed'), verified_agent)
        with self.transaction() as db:
            self.project(db, project_id)
            now = time.time()
            db.execute(
                'INSERT INTO live_releases(project_id,commit_sha,release_id,covers,removed,landed,'
                'reported_by,reported_at) VALUES(?,?,?,?,?,?,?,?)',
                (project_id, commit, release_id, json.dumps(listed), json.dumps(sorted(set(removed))),
                 None if landed is None else json.dumps(landed), actor, now),
            )
            closed = [key for key, named in confirmed.items() if self._close_confirmed(db, key, project_id, *named)]
            self._release_waits_on_new_release(db, project_id, now)
        return {'project_id': project_id, 'commit_sha': commit, 'release_id': release_id, 'covers': listed,
                'removed': sorted(set(removed)), 'closed': closed}

    @staticmethod
    def _landed_tickets(data: object, verified_agent: str | None) -> dict | None:
        if data is None:
            return None
        require(verified_agent == RELEASE_JOB_AGENT,
                'Only the release job may report which commits on main name a ticket', 403)
        require(
            isinstance(data, dict) and all(TASK_ID_PATTERN.fullmatch(key) and readable_landed(named)
                                           for key, named in data.items()),
            f"landed must map a ticket id to a state ({', '.join(LANDED_STATES)}) and lowercase hex commits",
        )
        return {key: {'state': named['state'], 'commits': named['commits']} for key, named in data.items()}

    @staticmethod
    def _confirmed_tickets(
        data: object, listed: list[str], verified_agent: str | None,
    ) -> dict[str, tuple[list[str], str]]:
        if not data:
            return {}
        require(verified_agent == RELEASE_JOB_AGENT,
                'Only the release job may name the tickets a release delivers', 403)
        require(
            isinstance(data, dict)
            and all(isinstance(named, dict) and isinstance(named.get('commits'), list) and named['commits']
                    and all(item in listed for item in named['commits']) and readable_asked(named.get('asked'))
                    for named in data.values()),
            'confirmed must map a ticket id to the text judged and commits listed in covers',
        )
        return {key: (named['commits'], asked_fingerprint(named['asked'])) for key, named in data.items()}

    def _close_confirmed(
        self, db: sqlite3.Connection, key: str, project_id: str, commits: list[str], judged: str
    ) -> bool:
        if db.execute('SELECT 1 FROM tasks WHERE id=?', (key,)).fetchone() is None:
            return False
        if not confirmed_close_allowed(db, self.task(db, key), project_id, commits, judged):
            return False
        now = time.time()
        result = (f"Live in {project_id} at {', '.join(commits)}: Bullpen's release job shipped it and a second "
                  'agent confirmed it did what was asked.')
        self.change_status(db, key, StatusChange('done', RELEASE_JOB_AGENT, now, {'result': result}))
        self.event(db, key, project_id, 'auto_done', RELEASE_JOB_AGENT,
                   json.dumps({'note': AUTO_DONE_NOTE, 'via': 'confirmed_release', 'commits': commits}))
        return True

    def _release_waits_on_new_release(self, db: sqlite3.Connection, project_id: str, now: float) -> None:
        rows = db.execute(
            f"""SELECT t.id, t.project_id, t.blocker FROM tasks t WHERE t.status='blocked'
            AND json_valid(t.blocker) AND json_extract(t.blocker,'$.resolution.owner')='agent'
            AND json_extract(t.blocker,'$.resolution.condition.kind') IN ('commit_live','finished_live')
            AND json_extract(t.blocker,'$.resolution.condition.project')=?
            AND NOT EXISTS (SELECT 1 FROM dependencies d JOIN tasks p ON p.id=d.depends_on
                WHERE d.task_id=t.id AND p.status NOT IN ({','.join('?' * len(TERMINAL))}))
            ORDER BY t.id""",
            (project_id, *TERMINAL),
        ).fetchall()
        for row in rows:
            current = self._still_blocked_row(db, row['id'])
            if current is not None and self._condition_met(db, row['id'], json.loads(current['blocker'])):
                self._reassess_expired_block(db, current, now)

    def _close_problems(self, db: sqlite3.Connection, row: sqlite3.Row, condition: dict) -> list[str]:
        resolution = json.loads(row['blocker'] or '{}').get('resolution') or {}
        problems = wait_problems(db, {**resolution, 'condition': condition}, row['project_id'])
        problems += finished_wait_problems(db, row)
        task = self.task(db, row['id'])
        unfinished = db.execute(
            "SELECT 1 FROM dependencies d JOIN tasks dep ON dep.id=d.depends_on "
            "WHERE d.task_id=? AND dep.status!='done'",
            (row['id'],),
        ).fetchone()
        if unfinished:
            problems.append('a prerequisite is not done')
        problems += verification_problems(db, {**task, 'result': condition['proof']})
        if unanswered_decision_review_at(db, row['id']):
            problems.append('Kevin has not answered its decision review')
        return problems + self._proof_commit_problems(condition)

    @staticmethod
    def _proof_commit_problems(condition: dict) -> list[str]:
        values = proof_lines(condition['proof']) or {}
        match = CHANGE_LINE.match((values.get('change') or [''])[0])
        sha = match['sha'] if match else ''
        same = bool(re.fullmatch(r'[0-9a-f]{7,40}', sha)) and (
            sha.startswith(condition['commit']) or condition['commit'].startswith(sha))
        return [] if same else [f"the proof's change line does not name commit {condition['commit']}"]

    def _close_on_release(self, db: sqlite3.Connection, row: sqlite3.Row, blocker: dict, now: float) -> dict:
        condition = blocker['resolution']['condition']
        author = condition.get('set_by') or SWEEP_ACTOR
        problems = self._close_problems(db, row, condition)
        if not problems:
            result = f"{condition['proof']}\nLive in {condition['project']} at {condition['commit']}."
            self.change_status(db, row['id'], StatusChange('done', SWEEP_ACTOR, now, {'result': result}))
            self.event(db, row['id'], row['project_id'], 'auto_done', author,
                       json.dumps({'note': AUTO_DONE_NOTE, 'via': 'release', 'actor': author}))
            outcome, to = 'closed_on_release', 'done'
        elif stays_with_agents(db, self.task(db, row['id'])):
            held = condition['proof'].replace('## Proof', 'Proof text, not verified')
            columns = {'result': f'{LIVE_FINDING_ASK}\n{held}'}
            self.change_status(db, row['id'], StatusChange('ready', SWEEP_ACTOR, now, columns))
            outcome, to = 'ready_on_release', 'ready'
        else:
            held = condition['proof'].replace('## Proof', 'Proof text, not verified')
            columns = {'review_reason': '; '.join(problems), 'result': held}
            self.change_status(db, row['id'], StatusChange('review', SWEEP_ACTOR, now, columns))
            self.event(db, row['id'], row['project_id'], 'updated', author,
                       json.dumps({'status': 'review', 'blocker': None, 'via': 'release'}))
            outcome, to = 'review_on_release', 'review'
        body = {
            'reason': blocker['reason'],
            'check_after': blocker['check_after'],
            'expiry': 1,
            'to': to,
            'keeps_coming_back': False,
            'result': outcome,
            'next_check_after': None,
            'blocker': blocker,
        }
        self.event(db, row['id'], row['project_id'], BLOCK_EXPIRED, SWEEP_ACTOR, json.dumps(body))
        return {'id': row['id'], **body}

    def _reassess_held_block(
        self, db: sqlite3.Connection, key: str, held: bool, changed: bool, now: float,
    ) -> tuple[str, bool, float | None]:
        if held:
            return 'retry_after_hold', False, None
        retried = db.execute(
            "SELECT 1 FROM events WHERE task_id=? AND kind=? AND body LIKE '%retry_after_hold%'", (key, BLOCK_EXPIRED)
        ).fetchone()
        outcome = 'stale' if retried and not changed else 'held'
        return outcome, True, now + BLOCK_STALE_CHECK_SECONDS

    def _reassess_expired_block(self, db: sqlite3.Connection, row: sqlite3.Row, now: float) -> dict:
        blocker = json.loads(row['blocker'])
        condition = (blocker.get('resolution') or {}).get('condition') or {}
        if condition.get('kind') == 'finished_live' and self._condition_met(db, row['id'], blocker):
            return self._close_on_release(db, row, blocker, now)
        expiry = 1 + self._unchanged_expiries(db, row['id'], blocker)
        prior = self._last_block_expiry(db, row['id'])
        changed = prior is None or 'blocker' not in prior or evidence_of(prior['blocker']) != evidence_of(blocker)
        only_timed = only_time_would_retry(blocker) and not db.execute(
            'SELECT 1 FROM dependencies WHERE task_id=?', (row['id'],)).fetchone()
        held = not changed and prior.get('result') == 'held'
        if self._condition_met(db, row['id'], blocker):
            result, stays, check_after = 'retry_condition_met', False, None
        elif blocker.get('resolution', {}).get('condition') and expiry >= BLOCK_EXPIRY_LIMIT:
            result, stays, check_after = 'stale', True, now + BLOCK_STALE_CHECK_SECONDS
        elif blocker.get('resolution', {}).get('condition'):
            result, stays, check_after = 'waiting_condition', True, now + BLOCK_BACKOFF_SECONDS
        elif only_timed:
            result, stays, check_after = self._reassess_held_block(db, row['id'], held, changed, now)
        elif expiry >= BLOCK_EXPIRY_LIMIT and not changed:
            result, stays, check_after = 'stale', True, now + BLOCK_STALE_CHECK_SECONDS
        elif changed:
            result, stays, check_after = ('retry_changed_evidence' if prior else 'retry_first'), False, None
        else:
            result, stays = 'backed_off', True
            check_after = now + BLOCK_BACKOFF_SECONDS * 2 ** (expiry - 1)
        if stays:
            db.execute(
                'UPDATE tasks SET blocker=?,version=version+1,updated_at=?,updated_by=? WHERE id=?',
                (json.dumps({**blocker, 'check_after': check_after, 'keeps_coming_back': result == 'stale'}),
                 now, SWEEP_ACTOR, row['id']),
            )
        else:
            self.change_status(db, row['id'], StatusChange('ready', SWEEP_ACTOR, now))
        body = {
            'reason': blocker['reason'],
            'check_after': blocker['check_after'],
            'expiry': expiry,
            'to': 'blocked' if stays else 'ready',
            'keeps_coming_back': result == 'stale',
            'result': result,
            'next_check_after': check_after,
            'blocker': blocker,
        }
        self.event(db, row['id'], row['project_id'], BLOCK_EXPIRED, SWEEP_ACTOR, json.dumps(body))
        return {'id': row['id'], **body}

    def report_stale_waits(self, now: float | None = None) -> list[dict]:
        now = time.time() if now is None else float(now)
        reported = []
        with self.transaction() as db:
            rows = db.execute(
                "SELECT id, project_id, blocker FROM tasks WHERE status='blocked' AND json_valid(blocker) "
                "AND json_extract(blocker,'$.keeps_coming_back')=1 ORDER BY id"
            ).fetchall()
            for row in rows:
                if db.execute(
                    'SELECT 1 FROM events WHERE task_id=? AND kind=? AND created_at>?',
                    (row['id'], BLOCK_STALE_REPORTED, now - BLOCK_BACKOFF_SECONDS),
                ).fetchone():
                    continue
                blocker = json.loads(row['blocker'])
                body = {'reason': blocker['reason'], 'action': blocker['resolution']['action'], 'reported_at': now}
                self.event(db, row['id'], row['project_id'], BLOCK_STALE_REPORTED, SWEEP_ACTOR, json.dumps(body))
                reported.append({'id': row['id'], **body})
        return reported

    def reroute_held_dependants(self, db: sqlite3.Connection, key: str, actor: str, cancellation: dict | None) -> None:
        if not cancellation or cancellation.get('resolution') not in HELD_CANCELLATIONS:
            return
        successor = self._successor_id(db, key, cancellation)
        dependants = db.execute(
            "SELECT t.id, t.project_id, t.blocker FROM dependencies d JOIN tasks t ON t.id=d.task_id "
            "WHERE d.depends_on=? AND t.status IN ('blocked','ready') ORDER BY t.id",
            (key,),
        ).fetchall()
        for row in dependants:
            if successor and self._repoint_dependant(db, row, key, successor, actor):
                if self.task(db, successor)['status'] in TERMINAL:
                    self.release_dependants(db, successor, actor)
                continue
            self.event(db, row['id'], row['project_id'], PREREQUISITE_HELD, actor, json.dumps({
                'prerequisite': key,
                'resolution': cancellation['resolution'],
                'reason': f"{key} was cancelled as {cancellation['resolution']} with no successor named; "
                          're-point this ticket to its successor or cancel it.',
            }))

    @staticmethod
    def _successor_id(db: sqlite3.Connection, key: str, cancellation: dict) -> str:
        for found in TASK_ID_PATTERN.findall((cancellation.get('reason') or '').upper()):
            if found != key and db.execute('SELECT 1 FROM tasks WHERE id=?', (found,)).fetchone():
                return found
        return ''

    def _repoint_dependant(
            self, db: sqlite3.Connection, row: sqlite3.Row, key: str, successor: str, actor: str
    ) -> bool:
        graph = wait_graph.edges(db)
        graph[row['id']].discard(key)
        if successor == row['id'] or wait_graph.reaches(graph, successor, row['id']):
            return False
        db.execute('INSERT OR IGNORE INTO dependencies VALUES(?,?)', (row['id'], successor))
        db.execute('DELETE FROM dependencies WHERE task_id=? AND depends_on=?', (row['id'], key))
        blocker = json.loads(row['blocker']) if row['blocker'] else None
        if blocker and (blocker.get('resolution') or {}).get('task_id') == key:
            blocker['resolution']['task_id'] = successor
            db.execute(
                'UPDATE tasks SET blocker=?,version=version+1,updated_at=?,updated_by=? WHERE id=?',
                (json.dumps(blocker), time.time(), actor, row['id']),
            )
        self.event(db, row['id'], row['project_id'], PREREQUISITE_REPOINTED, actor, json.dumps({
            'from': key,
            'to': successor,
            'reason': f"{key} was cancelled; re-pointed to {successor}",
        }))
        return True

    def return_due_results(self, now: float | None = None) -> list[dict]:
        now = time.time() if now is None else float(now)
        returned = []
        with self.transaction() as db:
            rows = db.execute(
                "SELECT id, project_id, waiting FROM tasks WHERE status=? AND json_valid(waiting) "
                "AND json_extract(waiting,'$.check_after')<=? ORDER BY id",
                (WAITING_STATUS, now),
            ).fetchall()
            for row in rows:
                waiting = json.loads(row['waiting'])
                status, blocker = due_handoff(waiting)
                columns = {
                    'blocker': json.dumps(blocker) if blocker else None,
                    'waiting': json.dumps({**waiting, 'due_at': now}),
                }
                self.change_status(db, row['id'], StatusChange(status, SWEEP_ACTOR, now, columns))
                body = {'owner': waiting['owner'], 'check_after': waiting['check_after'], 'metric': waiting['metric'],
                        'from': WAITING_STATUS, 'to': status}
                self.event(db, row['id'], row['project_id'], RESULTS_DUE, SWEEP_ACTOR, json.dumps(body))
                returned.append({'id': row['id'], **body})
        return returned

    def detail(self, key: str, events: str = 'full', related: bool = True) -> dict:
        require_choice(events, ('full', 'summary'), 'events')
        with self.connect() as db:
            task = self.task(db,key)
            if related:
                task.update(self.related_records(db, task))
            task['children'] = self.tasks_by_id(db,task['child_ids'])
            task['documents'] = self.document_summaries(db,task['id'])
            rows = db.execute('SELECT * FROM events WHERE task_id=? ORDER BY id', (task['id'],))
            task['events'] = [event_row(r) if events == 'full' else event_summary(r) for r in rows]
            task['decisions'] = task_decisions(db, task['id'])
            task['now'] = ticket_format.now_block(db, task)
            task['inferred_depends_on'] = ticket_format.inferred_edges(db, task['id'])
            cutover = db.execute('SELECT authenticated_since FROM auth_cutover WHERE id=1').fetchone()
            task['authenticated_since'] = cutover['authenticated_since'] if cutover is not None else None
            return task

    def related_records(self, db: sqlite3.Connection, task: dict) -> dict:
        milestone = task['effective_milestone_id']
        return {
            'parent': self.task(db, task['parent_id']) if task['parent_id'] else None,
            'milestone': self.milestone(db, milestone) if milestone else None,
            'project': self.project(db, task['project_id']),
        }

    def comment(
            self, key: str, data: dict, actor: str, system: bool = False, *, authenticated: bool = False
    ) -> dict:
        require(isinstance(data, dict), 'Comment payload must be a JSON object')
        warnings = [] if system else self.gate('comment', key, data, actor)
        entry = ticket_format.parse_comment(data, actor)
        reply = data.get('reply_to')
        with self.transaction() as db:
            task = self.task(db,key)
            if reply is not None:
                require(
                    type(reply) is int
                    and SQLITE_MIN_INTEGER <= reply <= SQLITE_MAX_INTEGER
                    and db.execute(
                        "SELECT 1 FROM events WHERE id=? AND task_id=? AND kind='comment'", (reply, task['id'])
                    ).fetchone(),
                    'reply_to must reference a comment on this task',
                )
            kind = ticket_schema.ACTIVITY if entry.kind == ticket_schema.ACTIVITY else 'comment'
            event = self.event(db,task['id'],task['project_id'],kind,actor,entry.text,reply=reply)
            db.execute(f'UPDATE events SET {AUTHOR_SIGNED_IN}=? WHERE id=?', (int(authenticated), event))
            if entry.kind or entry.links:
                ticket_format.save_details(db, (event, task['id']), entry.kind,
                                           (entry.fields, entry.links, not warnings))
            ticket_format.write_now(db, task['id'], data, actor)
            self.record_warnings(db, (task['id'], task['project_id']), actor, ('comment', warnings))
            saved = event_row(db.execute('SELECT * FROM events WHERE id=?',(event,)).fetchone())
        return ticket_format.warned(saved, warnings)

    def record_dispatch(self, key: str, data: dict, actor: str) -> dict:
        metadata={k:string(data,k,required=True,limit=200) for k in ('machine','coordinator','model')}
        metadata['effort']=string(data,'effort',required=True,limit=30)
        require_choice(metadata['effort'], ('medium',), 'dispatch effort')
        if 'phase' in data:
            phase=string(data,'phase',required=True,limit=30)
            require_choice(phase, ('planning', 'implementation'), 'dispatch phase')
            metadata['phase']=phase
        for field in ('run_id','directive'):
            if data.get(field):
                metadata[field]=string(data,field,limit=200)
        if data.get('trigger'):
            metadata['trigger']=string(data,'trigger',limit=10)
            require_choice(metadata['trigger'], ('auto', 'tap'), 'dispatch trigger')
        outcome=data.get('outcome','started')
        require_choice(outcome, ('started', 'failed'), 'dispatch outcome')
        if outcome=='failed':
            metadata['reason']=string(data,'reason',required=True,limit=500)
        with self.transaction() as db:
            task=self.task(db,key)
            require(task['status'] not in TERMINAL,'Cannot dispatch a closed task',409)
            if outcome == 'started' and task['status'] != 'in_progress':
                refuse_held(db, task)
            if outcome == 'started' and task.get('effective_category'):
                metadata['work_category'] = work_categories.snapshot(task['effective_category'])
            event = self.event(
                db,
                task['id'],
                task['project_id'],
                'dispatch' if outcome == 'started' else 'dispatch_failed',
                actor,
                json.dumps(metadata),
            )
            return event_row(db.execute('SELECT * FROM events WHERE id=?',(event,)).fetchone())

    def require_delivery_author(self, db: sqlite3.Connection, task: dict, actor: str, token: str) -> None:
        claim = db.execute(
            'SELECT claim_owner,claim_token,claim_until FROM tasks WHERE id=?', (task['id'],)
        ).fetchone()
        active = claim['claim_until'] and claim['claim_until'] > time.time()
        holds_claim = (
            active
            and claim['claim_owner'] == actor
            and secrets.compare_digest((claim['claim_token'] or '').encode(), (token or '').encode())
        )
        if holds_claim or self.parker_may_finish(db, task, actor):
            return
        if task['status'] in DELIVERY_AMEND_STATUSES and not active:
            require(
                self.last_claim_holder(db, task['id'], claim['claim_owner']) == actor,
                f"Only the agent that last held this {task['status']} task, or a human, can amend its delivery record",
                409,
            )
            return
        raise Problem(409, 'Active claim and its token required to record delivery')

    def last_claim_holder(self, db: sqlite3.Connection, task_id: str, claim_owner: str | None) -> str | None:
        if claim_owner:
            return claim_owner
        last_claim = last_claim_event(db, task_id)
        return claim_event_owner(last_claim) if last_claim else None

    def parked_by(self, db: sqlite3.Connection, task_id: str, actor: str) -> bool:
        last_claim = last_claim_event(db, task_id)
        if not last_claim or claim_event_owner(last_claim) != actor:
            return False
        return db.execute(
            "SELECT 1 FROM events WHERE task_id=? AND id>? AND actor!=? AND (kind IN ('release','review_decided',"
            "'dependencies_released','auto_done') OR (kind='updated' AND json_valid(body) AND "
            "json_type(body,'$.status') IS NOT NULL))",
            (task_id, last_claim['id'], actor),
        ).fetchone() is None

    def record_delivery(self, key: str, data: dict, actor: str, token: str = '', human: bool = False) -> dict:
        allowed={'commit_sha','branch','worktree','keg_job_id','release_id','live_url','health_status','summary','evidence','non_default_branch_reason'}
        require(isinstance(data,dict),'Delivery receipt must be a JSON object')
        unknown=sorted(set(data).difference(allowed))
        require(
            not unknown,
            f"Unknown delivery receipt fields: {', '.join(unknown)}. Accepted: {', '.join(sorted(allowed))}",
        )
        missing=[field for field in DELIVERY_REQUIRED if not str(data.get(field) or '').strip()]
        require(
            not missing,
            f"Missing required delivery receipt field(s): {', '.join(missing)}. "
            f"health_status must be one of {', '.join(HEALTH_STATUSES)}.",
        )
        receipt={}
        for field in (
            'commit_sha',
            'branch',
            'worktree',
            'keg_job_id',
            'release_id',
            'live_url',
            'health_status',
            'summary',
            'evidence',
        ):
            value=data.get(field)
            if field in DELIVERY_REQUIRED:
                receipt[field]=string(data,field,required=True,limit=500)
            elif field=='live_url' and value:
                receipt[field]=string(data,field,limit=2000)
                require(receipt[field].startswith(('https://','http://')),'live_url must be an absolute HTTP(S) URL')
            elif value is None:
                receipt[field]=None
            else:
                receipt[field]=string(data,field,limit=5000 if field in ('summary','evidence') else 2000) or None
        require(
            receipt['health_status'] in HEALTH_STATUSES,
            f"health_status '{receipt['health_status']}' is not valid: use one of {', '.join(HEALTH_STATUSES)}",
        )
        receipt['default_branch']=is_default_branch(receipt['branch'])
        receipt['non_default_branch_reason']=string(data,'non_default_branch_reason',limit=2000) or None
        require(
            receipt['default_branch'] or receipt['non_default_branch_reason'],
            f"branch '{receipt['branch']}' is not the default branch ({' or '.join(DEFAULT_BRANCHES)}). "
            'Merge and push the commit to origin/<default branch> and deploy that, or send non_default_branch_reason '
            'explaining why this release is intentionally off the default branch.',
        )
        with self.transaction() as db:
            task=self.task(db,key)
            if not human:
                self.require_delivery_author(db, task, actor, token)
            previous = db.execute(
                "SELECT id FROM events WHERE task_id=? AND kind='task_delivered' ORDER BY id DESC LIMIT 1",
                (task['id'],),
            ).fetchone()
            if previous and task['status'] in DELIVERY_AMEND_STATUSES:
                receipt['amends_event_id'] = previous['id']
            event=self.event(db,task['id'],task['project_id'],'task_delivered',actor,json.dumps(receipt,sort_keys=True))
            return {
                'id': event,
                'task_id': task['id'],
                'project_id': task['project_id'],
                'kind': 'task_delivered',
                'actor': actor,
                'metadata': receipt,
                'created_at': time.time(),
            }

    def record_slate(self, data: dict, actor: str) -> dict:
        require(isinstance(data, dict), 'Slate payload must be a JSON object')
        task_ids = data.get('task_ids')
        require(isinstance(task_ids, list) and task_ids, 'task_ids must be a non-empty list of task IDs')
        require(len(task_ids) <= MAX_TASK_IDS, 'task_ids list cannot exceed 50 tasks')
        for tid in task_ids:
            require(isinstance(tid, str) and tid.strip(), 'Each task_id must be a non-empty string')
        clean_task_ids = [tid.strip().upper() for tid in task_ids]

        total_complexity = data.get('total_complexity')
        require(
            type(total_complexity) is int and total_complexity >= 0, 'total_complexity must be a non-negative integer'
        )

        time_budget = data.get('time_budget_hours', 3.0)
        require(
            isinstance(time_budget, (int, float)) and time_budget > 0, 'time_budget_hours must be a positive number'
        )
        time_budget = round(float(time_budget), 2)

        rationale = (
            string(data, 'rationale', required=False, limit=2000)
            if 'rationale' in data and data['rationale'] is not None
            else None
        )
        project_id = (
            string(data, 'project_id', required=False, limit=32)
            if 'project_id' in data and data['project_id'] is not None
            else None
        )

        with self.transaction() as db:
            resolved_projects = set()
            for tid in clean_task_ids:
                row = db.execute('SELECT project_id FROM tasks WHERE id=?', (tid,)).fetchone()
                require(row is not None, f'Task not found: {tid}', 404)
                resolved_projects.add(row['project_id'])

            require(len(resolved_projects) == 1, 'A slate must contain tasks from exactly one project', 400)
            task_project = next(iter(resolved_projects))
            require(
                project_id is None or project_id == task_project,
                f'project_id {project_id} does not match the slate tasks project {task_project}',
                400,
            )
            project_id = task_project

            payload = {
                'task_ids': clean_task_ids,
                'total_complexity': total_complexity,
                'time_budget_hours': time_budget,
                'rationale': rationale,
            }
            primary_task_id = clean_task_ids[0] if clean_task_ids else None
            event_id = self.event(db, primary_task_id, project_id, 'slate', actor, json.dumps(payload, sort_keys=True))
            return {
                'id': event_id,
                'kind': 'slate',
                'actor': actor,
                'task_id': primary_task_id,
                'project_id': project_id,
                'metadata': payload,
                'created_at': time.time()
            }

    def audit(self, query: dict) -> dict:
        event_type=query.get('event_type','')
        filters = {
            '': "+e.kind!='schema_warning'",
            'schema_warning': "e.kind='schema_warning'",
            'dispatch': "e.kind IN ('dispatch','dispatch_failed')",
            'activity': (
                "e.kind IN ('comment','checkpoint') AND NOT EXISTS (SELECT 1 FROM events n WHERE n.task_id=e.task_id "
                "AND n.kind IN ('comment','checkpoint') AND n.id>e.id)"
            ),
            'claim': (
                "e.kind IN ('claim','claim_recovered','claim_resumed','claim_transferred',"
                "'claim_expired_requeued')"
            ),
            'release': "e.kind='release'",
            'created': "e.kind='created'",
            'status': "+e.kind IN ('updated','review_decided','block_expired')",
            'completed': (
                "json_valid(e.body) AND ((+e.kind='updated' AND json_extract(e.body,'$.status')='done') OR "
                "(+e.kind='review_decided' AND json_extract(e.body,'$.to')='done'))"
            ),
            'review': (
                "e.kind IN ('review_decided','document_approve','document_answer','document_reject',"
                "'document_request_changes')"
            ),
            'delivery': "e.kind='task_delivered'",
            'slate': "e.kind='slate'",
            'schedule': "e.kind='schedule_triggered'",
        }
        if event_type != '':
            require_choice(event_type, [name for name in filters if name], 'audit event_type')
        limit, _offset = page_numbers(query, 50, 100)
        try:
            before=int(query.get('before',0))
            require_sqlite_integer(before, 'before')
        except (TypeError,ValueError) as parse_error:
            raise Problem(400,'before must be an integer') from parse_error
        require(before>=0,'before must be a nonnegative event ID')
        project_id = query.get('project_id')
        scope, params = '', []
        if before:
            scope, params = ' AND e.id<?', [before]
        if project_id is not None:
            scope += ' AND +e.project_id=?' if event_type in RARE_AUDIT_TYPES else ' AND e.project_id=?'
            params.append(project_id)
        with self.connect() as db:
            self.require_project(db, project_id)
            rows = db.execute(
                """SELECT e.*,t.title AS task_title FROM events e LEFT JOIN tasks t ON t.id=e.task_id
                WHERE (+e.kind IN \
('dispatch','dispatch_failed','comment','checkpoint','claim','claim_recovered','claim_resumed','claim_transferred',\
'claim_expired_requeued','block_expired','release','created','review_decided','document_approve','document_answer','document_reject',\
'document_request_changes','task_delivered','slate','schedule_triggered',\
'schema_warning') OR
                     (+e.kind='updated' AND json_valid(e.body) AND (json_type(e.body,'$.status') IS NOT NULL OR \
json_type(e.body,'$.cancellation') IS NOT NULL)))
                AND ("""
                + filters[event_type]
                + ')' + scope + ' ORDER BY e.id DESC LIMIT ?',
                (*params, limit + 1),
            ).fetchall()
            items=[self._audit_item(db, row) for row in rows[:limit]]
            return {'items':items,'next_before':items[-1]['id'] if len(rows)>limit else None}

    @staticmethod
    def _audit_item(db: sqlite3.Connection, row: sqlite3.Row) -> dict:
        item=event_row(row)
        try:
            metadata=json.loads(item['body'])
        except (ValueError,TypeError):
            metadata={}
        if not isinstance(metadata,dict):
            metadata={}
        item['metadata'] = {k: metadata[k] for k in AUDIT_METADATA_FIELDS if k in metadata}
        if item['kind']=='comment':
            item['metadata']['summary']=(item['body'] or '')[:ACTIVITY_SUMMARY_CHARS]
        elif item['kind']=='checkpoint':
            item['metadata']['summary']=json.dumps(metadata)[:ACTIVITY_SUMMARY_CHARS]
        if (
            item['kind'] == 'updated'
            and item['metadata'].get('cancellation')
            and 'status' not in item['metadata']
        ):
            item['metadata']['status']='cancelled'
        item.pop('body')
        if item['kind'] == ticket_format.WARNING_EVENT:
            item['task_id'] = metadata.get('task_id')
        item['elapsed_seconds']=None
        if item['kind']=='updated' and metadata.get('status')=='done':
            start = db.execute(
                """SELECT created_at FROM events WHERE task_id=? AND id<? AND kind IN \
('claim','claim_recovered','claim_resumed','claim_transferred')
                AND id>coalesce((SELECT max(id) FROM events WHERE task_id=? AND id<? AND kind='updated'
                AND json_valid(body) AND json_extract(body,'$.status')='done'),0)
                ORDER BY id DESC LIMIT 1""",
                (item['task_id'], item['id'], item['task_id'], item['id']),
            ).fetchone()
            if start:
                item['elapsed_seconds']=max(0,item['created_at']-start['created_at'])
        return item

    def stats(self, filters: dict | None = None) -> dict:
        filters = filters or {}
        project_id = string(filters, 'project_id', required=False, limit=32) if filters.get('project_id') else None
        now = time.time()
        with self.connect() as db:
            if project_id:
                self.project(db, project_id)
            where = 'WHERE project_id=?' if project_id else ''
            params = (project_id,) if project_id else ()
            scope = (where, params)

            by_status = self._stats_counts(db, 'status', scope, STATES)
            by_priority = self._stats_counts(db, 'priority', scope, ('P0', 'P1', 'P2', 'P3'), 'P')
            by_work_type = self._stats_counts(db, 'work_type', scope, WORK_TYPES)

            total_tasks = sum(by_status.values())
            completed_tasks = by_status['done']
            cancelled_tasks = by_status['cancelled']
            active_tasks = total_tasks - completed_tasks - cancelled_tasks
            actionable_tasks = total_tasks - cancelled_tasks
            completion_percent = round(100 * completed_tasks / actionable_tasks, 1) if actionable_tasks > 0 else 0.0

            return {
                'project_id': project_id,
                'total_tasks': total_tasks,
                'completed_tasks': completed_tasks,
                'active_tasks': active_tasks,
                'cancelled_tasks': cancelled_tasks,
                'completion_percent': completion_percent,
                'by_status': by_status,
                'by_priority': by_priority,
                'by_work_type': by_work_type,
                'turnaround': self._stats_turnaround(db, project_id, params, now),
                'blockers': {
                    'total_blocked': by_status['blocked'],
                    'by_cause': self._stats_blocker_causes(db, project_id, params),
                },
                'dispatches': self._stats_dispatches(db, project_id, params),
            }

    def dashboard(self, filters: dict | None = None) -> dict:
        filters = filters or {}
        project_id = string(filters, 'project_id', required=False, limit=32) if filters.get('project_id') else None
        offset = dashboard.offset_minutes(filters.get('tz'))
        unit = filters.get('unit') or None
        require(unit is None or unit in burndown.UNITS, 'unit must be one of ' + ', '.join(burndown.UNITS))
        now = time.time()
        with self.connect() as db:
            self.require_project(db, project_id)
            marker = db.execute('SELECT coalesce(max(id),0) FROM events').fetchone()[0]
            key = (project_id, offset, unit)
            cached = self.dashboard_cache.get(key, marker, now)
            if cached is not None:
                return cached
            value = dashboard.build(db, project_id, now, offset)
            value['burndown'] = burndown.build(db, project_id, now, offset, burndown.BY_UNIT.get(unit))
        self.dashboard_cache.put(key, marker, now, value)
        return value

    def roadmap(self, filters: dict) -> dict:
        offset = dashboard.offset_minutes(filters.get('tz'))
        now = time.time()
        with self.connect() as db:
            marker = db.execute('SELECT coalesce(max(id),0) FROM events').fetchone()[0]
            key = ('roadmap', offset)
            cached = self.dashboard_cache.get(key, marker, now)
            if cached is not None:
                return cached
            ids = [row[0] for row in db.execute('SELECT id FROM milestones')]
            value = roadmap.build(db, self.milestone_members(db, ids), now, offset)
        self.dashboard_cache.put(key, marker, now, value)
        return value

    def upcoming(self, filters: dict) -> dict:
        with self.connect() as db:
            return upcoming.report(db, filters, time.time())

    def save_follow_up(self, data: dict, actor: str) -> dict:
        key = string(data, 'key', required=True, limit=follow_ups.KEY_LIMIT)
        with self.transaction() as db:
            old = follow_ups.find(db, key)
            fields = follow_ups.merged(old, data)
            self.project(db, fields['project_id'])
            if old and all(old[name] == value for name, value in fields.items()):
                return old
            follow_ups.write(db, key, fields, actor, time.time())
            self.event(db, None, fields['project_id'], 'follow_up_saved', actor, follow_ups.event_body(key, fields))
            return follow_ups.find(db, key)

    def save_incident(self, data: dict, actor: str) -> dict:
        key = string(data, 'id').upper() or None
        with self.connect() as db:
            old = self.document(db, key) if key else None
            require(not old or old['kind'] == incidents.KIND, f'{key} is not an incident')
            fields = incidents.incident_fields(db, old['source'][incidents.KIND] if old else {}, data)
        written = incidents.as_document(fields)
        written.update({name: data[name] for name in ('project_id', 'version') if data.get(name) is not None})
        return self.write_document(written, actor, key, '', False)

    @staticmethod
    def _stats_counts(
        db: sqlite3.Connection, column: str, scope: tuple[str, tuple], keys: Iterable[str], prefix: str = ''
    ) -> dict:
        where, params = scope
        counts = {key: 0 for key in keys}
        for row in db.execute(f'SELECT {column}, count(*) AS c FROM tasks {where} GROUP BY {column}', params):
            key = f'{prefix}{row[column]}'
            if key in counts:
                counts[key] = row['c']
        return counts

    @staticmethod
    def _stats_turnaround(db: sqlite3.Connection, project_id: str | None, params: tuple, now: float) -> dict:
        done_where = "WHERE status='done'" + (' AND project_id=?' if project_id else '')
        done_rows = db.execute(
            f'SELECT id, created_at, completed_at, updated_at FROM tasks {done_where}', params
        ).fetchall()
        durations = []
        completed_last_24h = 0
        completed_last_7d = 0
        for drow in done_rows:
            comp_ts = drow['completed_at'] if drow['completed_at'] is not None else drow['updated_at']
            if comp_ts is not None:
                if comp_ts >= now - 86400:
                    completed_last_24h += 1
                if comp_ts >= now - 7 * 86400:
                    completed_last_7d += 1
            claim_row = db.execute(
                "SELECT created_at FROM events WHERE task_id=? AND kind IN ('claim','claim_recovered',"
                "'claim_resumed','claim_transferred') ORDER BY id DESC LIMIT 1",
                (drow['id'],),
            ).fetchone()
            if claim_row and comp_ts is not None and comp_ts >= claim_row['created_at']:
                durations.append(max(0.0, float(comp_ts - claim_row['created_at'])))
            elif (
                drow['completed_at'] is not None
                and drow['created_at'] is not None
                and drow['completed_at'] >= drow['created_at']
            ):
                durations.append(max(0.0, float(drow['completed_at'] - drow['created_at'])))

        durations.sort()
        avg_seconds = round(sum(durations) / len(durations), 1) if durations else None
        med_seconds = None
        if durations:
            mid = len(durations) // 2
            med_seconds = round(
                durations[mid] if len(durations) % 2 == 1 else (durations[mid - 1] + durations[mid]) / 2.0, 1
            )
        return {
            'completed_with_duration': len(durations),
            'average_seconds': avg_seconds,
            'median_seconds': med_seconds,
            'completed_last_24h': completed_last_24h,
            'completed_last_7d': completed_last_7d,
        }

    @staticmethod
    def _stats_blocker_causes(db: sqlite3.Connection, project_id: str | None, params: tuple) -> dict:
        blocked_where = "WHERE status='blocked'" + (' AND project_id=?' if project_id else '')
        blocked_rows = db.execute(f'SELECT id, blocker FROM tasks {blocked_where}', params).fetchall()
        blocker_by_cause = {}
        for brow in blocked_rows:
            cause = 'unspecified'
            if brow['blocker']:
                try:
                    bdata = json.loads(brow['blocker'])
                except (ValueError, TypeError):
                    bdata = None
                if isinstance(bdata, dict) and bdata.get('cause'):
                    cause = str(bdata['cause'])
            elif db.execute(
                "SELECT 1 FROM dependencies d JOIN tasks dep ON dep.id=d.depends_on WHERE d.task_id=? AND "
                "dep.status NOT IN ('done','cancelled') LIMIT 1",
                (brow['id'],),
            ).fetchone():
                cause = 'task_dependency'
            blocker_by_cause[cause] = blocker_by_cause.get(cause, 0) + 1
        return blocker_by_cause

    @staticmethod
    def _stats_dispatches(db: sqlite3.Connection, project_id: str | None, params: tuple) -> dict:
        dispatch_where = "WHERE kind='dispatch'" + (' AND project_id=?' if project_id else '')
        dispatch_rows = db.execute(f'SELECT body FROM events {dispatch_where}', params).fetchall()
        by_model = {}
        by_coordinator = {}
        by_phase = {}
        for erow in dispatch_rows:
            try:
                meta = json.loads(erow['body'])
            except (ValueError, TypeError):
                continue
            if not isinstance(meta, dict):
                continue
            model = meta.get('model') or 'unknown'
            coord = meta.get('coordinator') or 'unknown'
            phase = meta.get('phase') or 'unspecified'
            by_model[model] = by_model.get(model, 0) + 1
            by_coordinator[coord] = by_coordinator.get(coord, 0) + 1
            by_phase[phase] = by_phase.get(phase, 0) + 1
        return {
            'total_dispatches': len(dispatch_rows),
            'by_model': by_model,
            'by_coordinator': by_coordinator,
            'by_phase': by_phase,
        }

    def events(self, after: int | str, project: str | None = None, limit: int = 500) -> list[dict]:
        try:
            after = int(after)
            require_sqlite_integer(after, 'after')
        except (TypeError,ValueError) as parse_error:
            raise Problem(400,'after must be an event ID') from parse_error
        with self.connect() as db:
            self.require_project(db,project)
            return [
                event_row(r)
                for r in db.execute(
                    'SELECT * FROM events WHERE id>? AND (? IS NULL OR project_id=?) ORDER BY id LIMIT ?',
                    (after, project, project, limit),
                )
            ]

    def export(self) -> dict:
        with self.connect() as db:
            db.execute('BEGIN')
            artifacts=[]
            for row in db.execute('SELECT * FROM artifacts ORDER BY id'):
                value = artifact_value(row)
                value['content_base64']=base64.b64encode(value.pop('content')).decode()
                artifacts.append(value)
            ids = {
                table: [r[0] for r in db.execute(f'SELECT id FROM {table} ORDER BY id')]
                for table in ('projects', 'tasks', 'documents')
            }
            return {
                'schema_version': self.schema_version,
                'exported_at': time.time(),
                'projects': self.projects_by_id(db, ids['projects'], self.project_activity(db)),
                'tasks': self.tasks_by_id(db, ids['tasks']),
                'documents': self.documents_by_id(db, ids['documents'], True),
                'milestones': self.every_milestone(db) if self.schema_version >= MILESTONES_SCHEMA_VERSION else [],
                'schedules': self.every_schedule(db) if self.schema_version >= SCHEDULES_SCHEMA_VERSION else [],
                'artifacts': artifacts,
                'follow_ups': follow_ups.every_follow_up(db),
                'events': [event_row(r) for r in db.execute('SELECT * FROM events ORDER BY id')],
            }

    def backup(self, destination: str | Path) -> str:
        destination = Path(destination)
        destination.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as src, sqlite3.connect(destination) as dst:
            src.backup(dst)
            require(dst.execute('PRAGMA integrity_check').fetchone()[0]=='ok','Backup integrity check failed',500)
        destination.chmod(0o600)
        return str(destination)
