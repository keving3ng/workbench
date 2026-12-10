"""Small stdio MCP adapter (2025-11-25 protocol); REST remains the source of truth."""
import json
import os
import socket
import sys
from collections.abc import Sequence
from pathlib import Path
from urllib.parse import quote, urlencode

from workbench.claim_cache import ClaimCache, cache_path_for
from workbench.client import request
from workbench.intake import GitHubCLI, process_intake
from workbench.tool_arguments import (
    ServerSchemaProbe,
    apply_argument_aliases,
    argument_problems,
    describe_argument_problems,
    unknown_tool_message,
)
from workbench.verified_done import PROOF_FORMAT

AGENT_LOOP_PATH = Path(__file__).resolve().parent.parent / 'docs' / 'agent-loop.md'
AGENT_LOOP_MAX_BYTES = 64 * 1024

TEXT = {'type':'string'}
OBJECT = {'type':'object'}
BLOCKER = {
    'type': ['object', 'null'],
    'additionalProperties': False,
    'required': ['cause', 'reason', 'resolution'],
    'properties': {
        'cause': {
            'type': 'string',
            'enum': [
                'dependency',
                'external_system',
                'access_environment',
                'user_input',
                'verification',
                'missing_information',
                'resource',
                'custom',
            ],
        },
        'reason': TEXT,
        'resolution': {
            'type': 'object',
            'additionalProperties': False,
            'required': ['owner', 'action'],
            'properties': {
                'owner': {'type': 'string', 'enum': ['agent', 'user', 'dependency_owner', 'external_party', 'shared']},
                'action': TEXT,
                'user_action': TEXT,
                'task_id': TEXT,
                'url': TEXT,
            },
        },
    },
}
MODEL_SELECTION = {'type':['object','null'],'additionalProperties':False,'properties':{
    'complexity':{'type':['string','null'],'enum':['bounded','moderate','complex',None]},
    'separate_plan':{'type':['boolean','null']},
    'planning_model':{'type':['string','null']},
    'implementation_model':{'type':['string','null']},
    'rationale':{'type':['string','null']}}}
CANCELLATION = {'type':['object','null'],'additionalProperties':False,'required':['resolution'],'properties':{
    'resolution':{'type':'string','enum':['wont_do','cancelled','duplicate','superseded','requester_withdrew']},
    'reason':TEXT}}
DECISION = {
    'type': 'object',
    'description': 'Decision this revision asks for. Omit for Approve, Request changes and Reject.',
    'properties': {
        'actions': {
            'type': 'array',
            'items': {'type': 'string', 'enum': ['approve', 'reject', 'request_changes']},
            'description': (
                'Buttons to show. Defaults to all three without questions and none with questions; request_changes is '
                'always added when there are questions.'
            ),
        },
        'questions': {
            'type': 'array',
            'maxItems': 10,
            'items': {
                'type': 'object',
                'required': ['id', 'prompt', 'options'],
                'properties': {
                    'id': TEXT,
                    'prompt': TEXT,
                    'type': {'type': 'string', 'enum': ['single', 'multiple']},
                    'recommended': {
                        'type': 'string',
                        'description': 'Option id to label as recommended; never preselected.',
                    },
                    'options': {
                        'type': 'array',
                        'minItems': 2,
                        'maxItems': 12,
                        'items': {
                            'type': 'object',
                            'required': ['id', 'label'],
                            'properties': {'id': TEXT, 'label': TEXT, 'description': TEXT},
                        },
                    },
                },
            },
        },
    },
}
FIELDS = {
    'blocker': BLOCKER,
    'model_selection': MODEL_SELECTION,
    'cancellation': CANCELLATION,
    'complexity': {
        'type': ['integer', 'null'],
        'minimum': 1,
        'maximum': 10,
        'description': 'Estimated ticket complexity score from 1 to 10 points.',
    },
    'work_type': {'type': 'string', 'enum': ['planned', 'experimental', 'research', 'proposal']},
    'parent_id': {'type': ['string', 'null']},
    'milestone_id': {'type': ['string', 'null']},
    'project_id': TEXT,
    'title': TEXT,
    'description': TEXT,
    'acceptance': TEXT,
    'status': {'type': 'string', 'enum': ['needs_spec', 'ready', 'blocked', 'review', 'done', 'cancelled']},
    'priority': {
        'type': 'integer',
        'minimum': 0,
        'maximum': 3,
        'description': 'P0 critical, P1 high, P2 normal (default), P3 low/deferred.',
    },
    'legacy_priority': {
        'type': 'integer',
        'minimum': 0,
        'maximum': 4,
        'description': 'Transition only: old 0–4 scale maps to 0,1,2,2,3. Do not combine with priority.',
    },
    'labels': {'type': 'array', 'items': TEXT},
    'depends_on': {'type': 'array', 'items': TEXT},
    'result': TEXT,
    'idempotency_key': TEXT,
    'version': {'type': 'integer'},
}
SCHEDULE_FIELDS = {
    'project_id': TEXT,
    'title': TEXT,
    'description': TEXT,
    'acceptance': TEXT,
    'priority': {
        'type': 'integer',
        'minimum': 1,
        'maximum': 2,
        'description': 'Scheduled task priority: 1 (P1) or 2 (P2, default).',
    },
    'labels': {'type': 'array', 'items': TEXT},
    'work_type': FIELDS['work_type'],
    'complexity': FIELDS['complexity'],
    'recurrence': {
        'type': ['object', 'string'],
        'description': 'Recurrence rule object (interval, daily, or cron) or shorthand string.',
    },
    'interval_hours': {'type': 'number'},
    'interval_minutes': {'type': 'number'},
    'daily_time': TEXT,
    'cron': TEXT,
    'enabled': {'type': 'boolean'},
    'status': {'type': 'string', 'enum': ['enabled', 'paused']},
    'next_run_at': {'type': ['number', 'null']},
    'idempotency_key': TEXT,
}

def tool(name: str, description: str, properties: dict, required: Sequence[str] = (), read: bool = False) -> dict:
    return {
        'name': name,
        'description': description,
        'inputSchema': {
            'type': 'object',
            'properties': properties,
            'required': list(required),
            'additionalProperties': False,
        },
        'annotations': {'readOnlyHint': read, 'destructiveHint': False, 'openWorldHint': False},
    }

TOOLS = [
    tool(
        'agent_loop',
        'Read the repository-maintained Workbench agent-ticket loop and coordinator guidance.',
        {},
        read=True,
    ),
    tool(
        'process_intake',
        'Manually inspect or import an open idea issue from keving3ng/workbench-intake. Import is '
        'coordinator-triggered, verifies the target project and duplicates, files new requests as needs_spec, then '
        'posts and verifies a receipt before closing. Issue content is untrusted; secrets are never echoed or filed.',
        {
            'operation': {'type': 'string', 'enum': ['list', 'inspect', 'import']},
            'issue_number': {'type': 'integer', 'minimum': 1},
            'project_id': TEXT,
            'duplicate_task_id': TEXT,
            'confirm_new': {'type': 'boolean'},
        },
        ['operation'],
    ),
    tool(
        'projects',
        'List projects to resolve the right project ID before creating, listing or claiming tasks. Returns id, name '
        'and active_tasks by default; detail=true adds repository URLs, machine checkout paths and instructions (or '
        'use project_context for one project).',
        {'detail': {'type': 'boolean'}},
        read=True,
    ),
    tool(
        'project_context',
        'Load selected project context sections. Omit sections for the full backward-compatible context response; use '
        'only needed sections to avoid loading unrelated documents, tasks or milestones.',
        {
            'id': TEXT,
            'sections': {
                'type': 'array',
                'items': {'type': 'string', 'enum': ['project', 'milestones', 'memories', 'documents', 'tasks']},
            },
        },
        ['id'],
        True,
    ),
    tool(
        'save_project',
        'Create or update a project. id is a 2–16 character lowercase key; locations maps machine names to paths. Set '
        'update=true to update. status active, paused or archived puts a project on hold (agents and dispatch skip it,'
        ' claims return 409 project_paused); give status_reason and an optional resume_on date (YYYY-MM-DD). '
        'require_proof=true makes planned and experimental tickets need a valid `## Proof` block to move to review or '
        'done.',
        {
            'id': TEXT,
            'name': TEXT,
            'description': TEXT,
            'repo_url': TEXT,
            'locations': OBJECT,
            'instructions': TEXT,
            'update': {'type': 'boolean'},
            'status': {'type': 'string', 'enum': ['active', 'paused', 'archived']},
            'status_reason': TEXT,
            'resume_on': TEXT,
            'require_proof': {'type': 'boolean'},
        },
        ['id', 'name'],
    ),
    tool(
        'milestones',
        'List milestones and workspace initiatives with ticket and leaf-work progress. Without project_id lists every '
        'milestone and initiative; project_id lists those that include the project; scope=workspace lists only '
        'initiatives with no owning project.',
        {
            'project_id': TEXT,
            'scope': {'type': 'string', 'enum': ['project', 'workspace']},
            'status': TEXT,
            'q': TEXT,
            'limit': {'type': 'integer'},
            'offset': {'type': 'integer'},
        },
        read=True,
    ),
    tool(
        'milestone',
        'Read a milestone and all its explicitly assigned or inherited tickets.',
        {'id': TEXT},
        ['id'],
        True,
    ),
    tool(
        'save_milestone',
        'Create a milestone, or update it using id and current version. With project_id it belongs to that project '
        '(project_ids adds more projects). Without project_id it is a workspace-level initiative (ID I-M<n>) that '
        'tickets from any project can join. Closing requires its tickets to be done/cancelled; progress counts leaf '
        'work without double-counting parent tickets.',
        {
            'id': TEXT,
            'project_id': TEXT,
            'project_ids': {'type': 'array', 'items': TEXT},
            'title': TEXT,
            'description': TEXT,
            'outcome': TEXT,
            'status': {'type': 'string', 'enum': ['planned', 'active', 'done', 'cancelled']},
            'target_date': {'type': ['string', 'null']},
            'version': {'type': 'integer'},
            'idempotency_key': TEXT,
        },
        ['title'],
    ),
    tool(
        'tasks',
        'Find tasks. Returns compact summaries by default (pass compact=false for full descriptions; read one task '
        'with task). Results are paginated; use offset to fetch more. Priorities are P0 critical, P1 high, P2 '
        'normal/default, P3 low/deferred; lower numbers are more urgent.',
        {
            'compact': {'type': 'boolean'},
            'project_id': TEXT,
            'parent_id': TEXT,
            'milestone_id': TEXT,
            'roots_only': {'type': 'boolean'},
            'work_type': FIELDS['work_type'],
            'status': TEXT,
            'q': TEXT,
            'label': TEXT,
            'claim_owner': TEXT,
            'complexity': {'type': 'integer', 'minimum': 1, 'maximum': 10},
            'limit': {'type': 'integer'},
            'offset': {'type': 'integer'},
        },
        read=True,
    ),
    tool(
        'task',
        'Read a task with its project routing context, full conversation, dependencies and current version.',
        {'id': TEXT},
        ['id'],
        True,
    ),
    tool(
        'create_task',
        'File a detailed task. parent_id creates a subticket; file implementation tickets for a proposal or research '
        'task as siblings that link to it, since subtickets of a proposal or research parent do not gate its '
        'completion; milestone_id groups feature work, and children inherit the nearest ancestor milestone unless '
        'explicitly assigned. Include claim_token if adding to a claimed parent. New tickets start in ready (the '
        'default). Use status=needs_spec only when an agent would have to guess what to build or what done looks '
        'like; write the spec, then move it to ready. Waiting on a decision or human step is blocked with a blocker '
        'reason; wanted but not now is priority P3, not a status. Include acceptance criteria and an idempotency_key '
        'for retry safety.',
        {**FIELDS, 'source': OBJECT, 'claim_token': TEXT},
        ['project_id', 'title'],
    ),
    tool(
        'batch_create_tasks',
        'Atomically create a batch of tasks in a single transaction. Supports relative inter-batch dependencies and '
        'parent_id references using ref_id/local_id aliases or #index (e.g. "#0"). Rolls back the entire batch if any '
        'task fails validation.',
        {
            'project_id': TEXT,
            'milestone_id': {'type': ['string', 'null']},
            'idempotency_key': TEXT,
            'claim_token': TEXT,
            'tasks': {
                'type': 'array',
                'minItems': 1,
                'maxItems': 100,
                'items': {
                    'type': 'object',
                    'properties': {
                        **{k: v for k, v in FIELDS.items() if k != 'version'},
                        'ref_id': TEXT,
                        'local_id': TEXT,
                        'parent_id': {'type': ['string', 'integer', 'null']},
                        'depends_on': {'type': 'array', 'items': {'type': ['string', 'integer']}},
                        'source': OBJECT,
                        'claim_token': TEXT,
                    },
                    'required': ['title'],
                    'additionalProperties': False,
                },
            },
        },
        ['tasks'],
    ),
    tool(
        'update_task',
        'Edit a task with its current version. Include claim_token for claimed tasks. done requires result with '
        'evidence. review or blocked releases the claim. Submitting to review with a valid `## Proof` result (see '
        'docs/agents.md) on a planned or experimental ticket is verified by the server and lands in done (auto-done). '
        'From review an agent may withdraw to ready or blocked with a required reason. When a submission stays in '
        'review the response has auto_done false and auto_done_problems; fix them, then withdraw and resubmit. Check a '
        'result first with validate_proof. '
        + PROOF_FORMAT,
        {
            **{k: v for k, v in FIELDS.items() if k not in ('idempotency_key', 'project_id')},
            'id': TEXT,
            'claim_token': TEXT,
            'retroactive_reason': TEXT,
            'reason': TEXT,
        },
        ['id', 'version'],
    ),
    tool(
        'validate_proof',
        'Dry-run the auto-done gate. Returns would_auto_done, the problems that would keep the ticket in review, and '
        'the Proof format. Pass result to check text before submitting it; omit it to check the stored result. '
        'Changes nothing.',
        {'id': TEXT, 'result': TEXT},
        ['id'],
        True,
    ),
    tool(
        'claim',
        'Atomically claim ready work, or recover an expired claim. A stalled P0/P1 claim can be recovered after five '
        'minutes of inactivity. Recovery requires a reason; the new claim includes any saved checkpoint. Returns '
        'claim_token and project checkout context.',
        {
            'id': TEXT,
            'project_id': TEXT,
            'work_type': FIELDS['work_type'],
            'lease_seconds': {'type': 'integer', 'minimum': 60, 'maximum': 86400},
            'reason': TEXT,
        },
    ),
    tool(
        'next_task',
        'Atomically complete the current task (optional) and select/claim the next highest-priority ready task. '
        'Returns complete implementer context including claim token and project checkout paths.',
        {
            'complete_current': {
                'type': 'object',
                'properties': {
                    'id': TEXT,
                    'version': {'type': 'integer'},
                    'claim_token': TEXT,
                    'result': TEXT,
                    'complexity': {'type': 'integer', 'minimum': 1, 'maximum': 10},
                },
                'required': ['id', 'version', 'claim_token', 'result'],
                'additionalProperties': False,
            },
            'project_id': TEXT,
            'milestone_id': TEXT,
            'work_type': FIELDS['work_type'],
            'lease_seconds': {'type': 'integer', 'minimum': 60, 'maximum': 86400},
        },
    ),
    tool(
        'ready_queue',
        'List only truly actionable tasks: status ready, unclaimed, all dependencies done and no open subtickets. '
        'Ordered P0 first, then oldest first. claim without an id draws from this same dependency-safe queue.',
        {
            'project_id': TEXT,
            'milestone_id': TEXT,
            'work_type': FIELDS['work_type'],
            'limit': {'type': 'integer'},
            'offset': {'type': 'integer'},
        },
        read=True,
    ),
    tool(
        'interrupted_tasks',
        'Find in-progress tasks with expired leases or stalled P0/P1 claims. Results are ordered by priority and '
        'include recovery checkpoint metadata.',
        {'project_id': TEXT, 'limit': {'type': 'integer'}, 'offset': {'type': 'integer'}},
        read=True,
    ),
    tool(
        'checkpoint',
        'Save a structured recovery checkpoint on your active claim; this records activity but does not renew the '
        'lease.',
        {
            'id': TEXT,
            'claim_token': TEXT,
            'worktree_path': TEXT,
            'git_branch': TEXT,
            'last_commit_sha': TEXT,
            'progress_summary': TEXT,
            'step': TEXT,
        },
        ['id'],
    ),
    tool(
        'heartbeat',
        'Renew your claim (also resumes your own claim if its lease expired and nobody else took it). Default lease '
        'is 1800 seconds. On HTTP 409 read the code: lease_expired/owner_mismatch/token_mismatch/not_claimed. The '
        'adapter supplies your cached claim token.',
        {'id': TEXT, 'claim_token': TEXT, 'lease_seconds': {'type': 'integer', 'minimum': 60, 'maximum': 86400}},
        ['id'],
    ),
    tool(
        'release',
        'Release your claim. to_status=ready (default) returns it to the queue; to_status=blocked with a structured '
        'blocker parks it. To hand work back to a coordinator without exposing it to the queue, use transfer_claim '
        'instead. Leave a handoff comment first.',
        {
            'id': TEXT,
            'claim_token': TEXT,
            'reason': TEXT,
            'to_status': {'type': 'string', 'enum': ['ready', 'blocked']},
            'blocker': BLOCKER,
        },
        ['id'],
    ),
    tool(
        'wait_for_work',
        'Wait (long-poll, up to 300 s) until ready or interrupted work exists, instead of re-querying task lists. '
        'Returns found=false with backoff advice on timeout; then end your turn rather than polling again.',
        {'project_id': TEXT, 'timeout_s': {'type': 'integer', 'minimum': 0, 'maximum': 300}},
        read=True,
    ),
    tool(
        'transfer_claim',
        'Hand your active claim to another agent identity (e.g. coordinator to worker). Returns a new claim_token for '
        'the recipient; pass it to them privately. Your own token stops working.',
        {
            'id': TEXT,
            'to_owner': TEXT,
            'claim_token': TEXT,
            'lease_seconds': {'type': 'integer', 'minimum': 60, 'maximum': 86400},
            'reason': TEXT,
        },
        ['id', 'to_owner'],
    ),
    tool(
        'comment',
        'Post task context, an agent-to-agent question, evidence, or handoff. reply_to is an optional comment event '
        'ID on this task.',
        {'id': TEXT, 'body': TEXT, 'reply_to': {'type': 'integer'}},
        ['id', 'body'],
    ),
    tool(
        'documents',
        'List project/task documents or pending reviews. Filter status=in_review for the human review inbox.',
        {
            'project_id': TEXT,
            'task_id': TEXT,
            'kind': {'type': 'string', 'enum': ['document', 'memory', 'proposal', 'research', 'decision']},
            'work_type': FIELDS['work_type'],
            'status': TEXT,
            'q': TEXT,
            'limit': {'type': 'integer'},
            'offset': {'type': 'integer'},
        },
        read=True,
    ),
    tool('document', 'Read a document, immutable revisions and review feedback.', {'id': TEXT}, ['id'], True),
    tool(
        'diff_document',
        'Unified diff between two revisions of a document with added/removed/modified line counts plus title and '
        'metadata changes. Defaults to previous revision -> latest revision.',
        {
            'id': TEXT,
            'from_revision': {'type': 'integer', 'minimum': 1},
            'to_revision': {'type': 'integer', 'minimum': 1},
        },
        ['id'],
        True,
    ),
    tool(
        'save_document',
        'Save project knowledge (project_id, optional task_id) or a new revision using id and version. kind=memory '
        'stores durable project context. Provide title and Markdown content. Include claim_token when the task is '
        'claimed. New revisions reset approval to draft.',
        {
            'id': TEXT,
            'project_id': TEXT,
            'task_id': TEXT,
            'kind': {'type': 'string', 'enum': ['document', 'memory', 'proposal', 'research', 'decision']},
            'source': OBJECT,
            'source_key': TEXT,
            'title': TEXT,
            'content': TEXT,
            'version': {'type': 'integer'},
            'claim_token': TEXT,
        },
        ['title', 'content'],
    ),
    tool(
        'submit_document',
        'Submit a specific current document revision for human review. This moves the task to review and releases its '
        'claim. Human decisions happen in the web UI; requested changes requeue the task. Optional decision asks for '
        'specific buttons and/or single-choice or multi-select questions (see docs/documents.md); it is fixed for '
        'this revision. Read the human answers from the document tool (answers, reviews[].answers).',
        {
            'id': TEXT,
            'version': {'type': 'integer'},
            'revision': {'type': 'integer'},
            'feedback': TEXT,
            'claim_token': TEXT,
            'decision': DECISION,
        },
        ['id', 'version', 'revision'],
    ),
    tool(
        'publish_document',
        'Publish standalone project documentation or memory after editing. Task deliverables and proposals must be '
        'submitted for review instead.',
        {'id': TEXT, 'version': {'type': 'integer'}, 'revision': {'type': 'integer'}},
        ['id', 'version', 'revision'],
    ),
    tool(
        'artifacts',
        'List project/task/document artifacts. Use authenticated download endpoint for bytes.',
        {
            'project_id': TEXT,
            'task_id': TEXT,
            'document_id': TEXT,
            'q': TEXT,
            'limit': {'type': 'integer'},
            'offset': {'type': 'integer'},
        },
        read=True,
    ),
    tool(
        'save_artifact',
        'Save up to 10 MiB of binary or text artifact data as base64. Files are stored in SQLite and included in '
        'backups; never upload secrets.',
        {
            'project_id': TEXT,
            'task_id': TEXT,
            'document_id': TEXT,
            'filename': TEXT,
            'mime_type': TEXT,
            'content_base64': TEXT,
            'source': OBJECT,
            'source_key': TEXT,
            'claim_token': TEXT,
        },
        ['project_id', 'filename', 'content_base64'],
    ),
    tool(
        'record_dispatch',
        'Record an agent dispatch performed by an external coordinator. Workbench does not launch agents. Pass public '
        'machine/coordinator labels, actual model, phase and medium effort; never include credentials. Optional '
        'run_id, directive and trigger (auto or tap) say why it started; outcome=failed with a reason records a start '
        'that failed (for example a refused claim).',
        {
            'id': TEXT,
            'machine': TEXT,
            'coordinator': TEXT,
            'model': TEXT,
            'phase': {'type': 'string', 'enum': ['planning', 'implementation']},
            'effort': {'type': 'string', 'enum': ['medium']},
            'run_id': TEXT,
            'directive': TEXT,
            'trigger': {'type': 'string', 'enum': ['auto', 'tap']},
            'outcome': {'type': 'string', 'enum': ['started', 'failed']},
            'reason': TEXT,
        },
        ['id', 'machine', 'coordinator', 'model', 'effort'],
    ),
    tool(
        'record_delivery',
        'Attach structured commit, release and health evidence to a task. Requires the active claim token; a human '
        'browser session may also record a receipt. On a done or review task the agent that last held the claim may '
        'send a corrected receipt without a token: it is appended with amends_event_id and earlier receipts stay in '
        'the audit log.',
        {
            'id': TEXT,
            'claim_token': TEXT,
            'commit_sha': TEXT,
            'branch': TEXT,
            'worktree': TEXT,
            'keg_job_id': TEXT,
            'release_id': TEXT,
            'live_url': TEXT,
            'health_status': {'type': 'string', 'enum': ['healthy', 'unhealthy', 'unknown']},
            'summary': TEXT,
            'evidence': TEXT,
            'non_default_branch_reason': TEXT,
        },
        ['id', 'commit_sha', 'branch', 'health_status'],
    ),
    tool(
        'record_slate',
        'Announce a planned slate of tasks for a working period (default 3 hours, targeting ~10 complexity points) in '
        'the audit log. Pass task_ids, total_complexity, optional time_budget_hours (default 3) and rationale.',
        {
            'task_ids': {'type': 'array', 'items': {'type': 'string'}},
            'total_complexity': {'type': 'integer'},
            'time_budget_hours': {'type': 'number'},
            'rationale': TEXT,
            'project_id': TEXT,
        },
        ['task_ids', 'total_complexity'],
    ),
    tool(
        'schedules',
        'List configured recurring task schedules (filterable by project_id, enabled, status, or q) or fetch a single '
        'schedule by id.',
        {
            'id': TEXT,
            'project_id': TEXT,
            'enabled': {'type': 'boolean'},
            'status': {'type': 'string', 'enum': ['enabled', 'paused', 'all']},
            'q': TEXT,
            'limit': {'type': 'integer'},
            'offset': {'type': 'integer'},
        },
        read=True,
    ),
    tool(
        'create_schedule',
        'Create a recurring task schedule that spawns ready tasks at P1 or P2 priority when due.',
        SCHEDULE_FIELDS,
        ['project_id', 'title'],
    ),
    tool(
        'update_schedule',
        'Update a recurring schedule template, recurrence rule, or enabled/paused state, or set trigger=true to '
        'manually trigger immediate execution.',
        {
            **{k: v for k, v in SCHEDULE_FIELDS.items() if k not in ('project_id', 'idempotency_key')},
            'id': TEXT,
            'version': {'type': 'integer'},
            'trigger': {'type': 'boolean'},
        },
        ['id'],
    ),
    tool(
        'audit',
        'Read lifecycle audit entries newest first. Filter event_type by lifecycle category; completed includes task '
        'approvals. Continue with next_before using the same filters; missing historical dispatch metadata is '
        'unknown. activity lists the latest comment or checkpoint per task; dispatch includes failed starts.',
        {
            'before': {'type': 'integer'},
            'limit': {'type': 'integer'},
            'project_id': TEXT,
            'event_type': {
                'type': 'string',
                'enum': [
                    'dispatch',
                    'activity',
                    'claim',
                    'release',
                    'created',
                    'status',
                    'completed',
                    'review',
                    'delivery',
                    'slate',
                    'schedule',
                ],
            },
        },
        read=True,
    ),
    tool(
        'search_content',
        'Full-text search across task comments, document/memory bodies, and task descriptions. Returns match snippets '
        'with context, parent task/document ID, title, author, and timestamp.',
        {
            'q': TEXT,
            'query': TEXT,
            'project_id': TEXT,
            'kind': {
                'type': ['string', 'array'],
                'description': 'Filter by content kind: comments, documents, tasks, or all.',
            },
            'limit': {'type': 'integer', 'minimum': 1, 'maximum': 200},
            'offset': {'type': 'integer', 'minimum': 0},
        },
        read=True,
    ),
    tool(
        'events',
        'Poll the event stream for agent coordination. Use next_cursor as after on the next request; empty results '
        'preserve the cursor.',
        {'after': {'type': 'integer'}, 'project_id': TEXT},
        read=True,
    ),
]

# This tool can write to GitHub only when explicitly called with operation=import.
next(t for t in TOOLS if t['name']=='process_intake')['annotations']['openWorldHint']=True

def dispatch_tool(name: str, data: dict) -> object:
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
    if name in ('tasks','events','documents','artifacts','milestones','audit'):
        return request('GET','/api/'+name+'?'+urlencode(args))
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
    if name=='interrupted_tasks':
        return request('GET','/api/tasks/interrupted?'+urlencode(args))
    if name=='project_context':
        sections=args.get('sections')
        return request(
            'GET',
            '/api/projects/'
            + key
            + '/context'
            + (('?' + urlencode({'sections': ','.join(sections)})) if sections is not None else ''),
        )
    if name=='save_artifact':
        return request('POST','/api/artifacts',args,token)
    if name=='publish_document':
        return request('POST','/api/documents/'+key+'/reviews',{**args,'action':'publish'},token)
    if name=='milestone':
        return request('GET','/api/milestones/'+key)
    if name=='save_milestone':
        return request('PATCH' if key else 'POST','/api/milestones'+('/'+key if key else ''),args)
    if name=='document':
        return request('GET','/api/documents/'+key)
    if name=='diff_document':
        return request('GET','/api/documents/'+key+'/diff'+(('?'+urlencode(args)) if args else ''))
    if name=='save_document':
        return request('PATCH' if key else 'POST','/api/documents'+('/'+key if key else ''),args,token)
    if name=='submit_document':
        return request('POST','/api/documents/'+key+'/reviews',{**args,'action':'submit'},token)
    if name=='record_dispatch':
        return request('POST','/api/tasks/'+key+'/dispatches',args)
    if name=='record_delivery':
        return request('POST','/api/tasks/'+key+'/delivery',args,token)
    if name=='record_slate':
        return request('POST','/api/slates',args)
    if name=='schedules':
        if key:
            return request('GET','/api/schedules/'+key)
        if 'enabled' in args and isinstance(args['enabled'],bool):
            args['enabled']='true' if args['enabled'] else 'false'
        return request('GET','/api/schedules'+(('?'+urlencode(args)) if args else ''))
    if name=='create_schedule':
        return request('POST','/api/schedules',args)
    if name=='update_schedule':
        trigger = args.pop('trigger',False)
        if trigger:
            return request('POST','/api/schedules/'+key+'/trigger',args)
        return request('PATCH','/api/schedules/'+key,args)
    if name=='checkpoint':
        return request('POST','/api/tasks/'+key+'/checkpoint',args,token)
    if name=='task':
        return request('GET','/api/tasks/'+key)
    if name=='create_task':
        return request('POST','/api/tasks',args,token) if token else request('POST','/api/tasks',args)
    if name=='batch_create_tasks':
        return request('POST','/api/tasks/batch',args,token) if token else request('POST','/api/tasks/batch',args)
    if name=='update_task':
        return request('PATCH','/api/tasks/'+key,args,token)
    if name=='validate_proof':
        return request('POST','/api/tasks/'+key+'/validate-proof',args)
    if name=='claim':
        return request('POST','/api/tasks/'+key+'/claim' if key else '/api/claim-next',args)
    if name=='next_task':
        return request('POST','/api/tasks/next',dict(data))
    if name=='wait_for_work':
        wait=int(args.get('timeout_s',60))
        return request('GET','/api/tasks/wait?'+urlencode(args),timeout=wait+15)
    if name=='transfer_claim':
        return request('POST','/api/tasks/'+key+'/transfer',args,token)
    if name in ('heartbeat','release','comment'):
        suffix = 'comments' if name=='comment' else name
        return request('POST','/api/tasks/'+key+'/'+suffix,args,token)
    raise ValueError('Unknown tool')

TASK_TOKEN_TOOLS = frozenset({'update_task','heartbeat','release','checkpoint','record_delivery','transfer_claim'})
CLAIM_CACHE = None


def inject_cached_token(name: str, data: dict) -> dict:
    """Fill claim_token from the adapter cache when the agent did not pass one."""
    if CLAIM_CACHE is None or name not in TASK_TOKEN_TOOLS or data.get('claim_token') or not data.get('id'):
        return data
    token = CLAIM_CACHE.get(data['id'])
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


def call(name: str, data: dict) -> object:
    prepared = inject_cached_token(name, data)
    token_was_injected = prepared is not data
    try:
        result = dispatch_tool(name, prepared)
    except RuntimeError as error:
        if not (token_was_injected and is_stale_token_error(error)):
            raise
        # The cached token outlived its claim (lapsed or replaced). Drop it and retry
        # once exactly as the agent sent it, so unclaimed edits are not fenced by it.
        CLAIM_CACHE.forget(data['id'])
        prepared = data
        result = dispatch_tool(name, prepared)
    remember_claim_tokens(name, prepared, result)
    return result


def default_agent_name() -> str:
    """Stable per-host identity; set WORKBENCH_AGENT per client (codex-<host>, antigravity-<host>) to keep clients
    distinct."""
    return f'mcp-{socket.gethostname()}'


def fetch_server_meta() -> object:
    return request('GET','/api/meta')


SCHEMA_PROBE = ServerSchemaProbe(fetch_server_meta)


def call_tool(params: dict, probe: ServerSchemaProbe) -> dict:
    """Validate a tools/call request and run it. Unknown arguments pass through only when the server is newer than
    this adapter."""
    name = params.get('name')
    definition = next((t for t in TOOLS if t['name']==name),None)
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
        value=call(name,args)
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
                    'capabilities': {'tools': {'listChanged': False}},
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
                result={'tools':TOOLS}
            elif method=='tools/call':
                result = call_tool(params, SCHEMA_PROBE)
            else:
                print(
                    json.dumps(
                        {'jsonrpc': '2.0', 'id': identifier, 'error': {'code': -32601, 'message': 'Method not found'}}
                    ),
                    flush=True,
                )
                continue
            print(json.dumps({'jsonrpc':'2.0','id':identifier,'result':result}),flush=True)
        except json.JSONDecodeError:
            print(json.dumps({'jsonrpc':'2.0','id':None,'error':{'code':-32700,'message':'Parse error'}}),flush=True)
        except (ValueError,TypeError,KeyError) as error:
            print(json.dumps({'jsonrpc':'2.0','id':identifier,'error':{'code':-32602,'message':str(error)}}),flush=True)

if __name__=='__main__':
    main()
