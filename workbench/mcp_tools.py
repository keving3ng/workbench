from collections.abc import Sequence

from workbench import ticket_schema
from workbench.blockers import BLOCKER_SHAPE, QUESTION_EFFECTS, QUESTION_KINDS, QUESTION_OPTIONS_LIMIT
from workbench.delivery_receipt import DELIVERY_REQUIRED, HEALTH_STATUSES
from workbench.result_waits import WAITING_SHAPE, WAITING_STATUS
from workbench.schema_version import MCP_SCHEMA_VERSION
from workbench.upcoming import KINDS, MAX_LIMIT
from workbench.verified_done import PROOF_FORMAT

TEXT = {'type':'string'}
OBJECT = {'type':'object'}
MCP_LIST_LIMIT = 10
LIST_TOOLS = (
    'tasks', 'ready_queue', 'your_actions', 'interrupted_tasks', 'milestones', 'documents', 'artifacts', 'schedules',
    'audit', 'search_content', 'events',
)
LIST_PAGE = {
    'compact': {'type': 'boolean', 'description': 'BENCH-192: short rows by default; compact=false returns full rows'},
    'limit': {'type': 'integer', 'minimum': 1, 'description': f'BENCH-192: rows per page, default {MCP_LIST_LIMIT}'},
}
INCLUDE_PAUSED = {'type': 'boolean', 'description': 'BENCH-185: also list tickets held by paused and archived projects'}
BLOCKER = {
    'type': ['object', 'null'],
    'description': BLOCKER_SHAPE,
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
        'check_after': {
            'type': ['number', 'string', 'null'],
            'description': 'When to check again (epoch seconds or ISO 8601). Send this or one of resolution.task_id, '
            'condition, user_action, options or url. An agent-owned block with neither this nor task_id is set to '
            '24 hours later. Unchanged waits back off.',
        },
        'resolution': {
            'type': 'object',
            'additionalProperties': False,
            'required': ['owner', 'action'],
            'properties': {
                'owner': {
                    'type': 'string', 'enum': ['agent', 'user', 'dependency_owner', 'external_party', 'shared'],
                    'description': 'user and shared are refused for agents: ask Kevin with file_question',
                },
                'action': TEXT,
                'user_action': TEXT,
                'task_id': TEXT,
                'url': TEXT,
                'kind': {'type': 'string', 'enum': list(QUESTION_KINDS)},
                'recommendation': TEXT,
                'options': {'type': 'array', 'items': TEXT, 'maxItems': QUESTION_OPTIONS_LIMIT},
                'condition': {
                    'type': 'object',
                    'additionalProperties': False,
                    'required': ['kind'],
                    'properties': {
                        'kind': {'type': 'string', 'enum': ['commit_live', 'finished_live', 'hold_cleared']},
                        'project': TEXT,
                        'commit': TEXT,
                        'label': TEXT,
                        'proof': TEXT,
                        'open_check': {'type': 'boolean'},
                    },
                },
            },
        },
    },
}
OFF_KEVIN_LIST = {
    'type': 'object',
    'additionalProperties': False,
    'description': 'Send when this call takes a ticket off the list of things waiting on Kevin (blocked with '
    'resolution.owner user or shared, his results wait, or a review decision): exactly one of answer, live or '
    'withdrawn. It is recorded on the ticket; a call without it is still accepted and recorded as without reason.',
    'properties': {
        'answer': {
            'type': 'object',
            'additionalProperties': False,
            'description': "Kevin's answer, word for word, with its chat (cmsg_...) or Telegram message id",
            'required': ['message_id', 'words'],
            'properties': {'message_id': {'type': ['string', 'integer']}, 'words': TEXT},
        },
        'live': {
            'type': 'object',
            'additionalProperties': False,
            'description': 'The work is live and reviewed by an agent that did not claim the ticket; the ticket must '
            'name the commit and a live release or healthy delivery must record it',
            'required': ['commit', 'live', 'review'],
            'properties': {
                'commit': TEXT,
                'live': TEXT,
                'review': {
                    'type': 'object',
                    'additionalProperties': False,
                    'required': ['reviewer', 'verdict', 'reference', 'commit'],
                    'properties': {
                        'reviewer': TEXT,
                        'verdict': {'type': 'string', 'enum': ['pass']},
                        'reference': TEXT,
                        'commit': TEXT,
                    },
                },
            },
        },
        'withdrawn': {'type': 'string', 'description': 'Why nobody needs to answer any more'},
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
WAITING = {
    'type': ['object', 'null'],
    'additionalProperties': False,
    'required': ['check_after', 'reason', 'metric'],
    'description': (
        f'Required with status {WAITING_STATUS}: an experiment or measurement that is running, not blocked. '
        + WAITING_SHAPE + ' It stays out of the blocked, ready and your_actions queues; at check_after it returns '
        'to ready (to you to evaluate) or, when a human set it, to their your_actions list.'
    ),
    'properties': {'check_after': {'type': ['number', 'string']}, 'reason': TEXT, 'metric': TEXT, 'closes_when': TEXT},
}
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
CONTEXT_SECTIONS = ['project', 'page', 'milestones', 'memories', 'documents', 'tasks']

def field_argument(item: ticket_schema.Field) -> dict:
    if item.kind == ticket_schema.COMMENT_ID:
        return {'type': 'integer'}
    if item.kind == ticket_schema.ENUM:
        return {'type': 'string', 'enum': list(item.choices)}
    return {'type': 'string'}


def field_arguments(fields: Sequence[ticket_schema.Field]) -> dict:
    return {item.name: field_argument(item) for item in fields}


def object_list(fields: Sequence[ticket_schema.Field], description: str) -> dict:
    return {
        'type': 'array',
        'description': description,
        'items': {
            'type': 'object',
            'properties': field_arguments(fields),
            'required': [item.name for item in fields if item.required],
            'additionalProperties': False,
        },
    }


def comment_arguments() -> dict:
    found = {}
    for fields in ticket_schema.COMMENT_SHAPES.values():
        found.update(field_arguments(fields))
    activity = field_arguments(ticket_schema.ACTIVITY_FIELDS)
    return {**found, **activity}


def comment_guide() -> str:
    shapes = [
        f"{kind} ({', '.join(item.name + ('' if item.required else '?') for item in fields)})"
        for kind, fields in ticket_schema.COMMENT_SHAPES.items()
    ]
    return '; '.join(shapes) + '; activity (kind, text: progress or automatic notes, hidden from default reads)'


LINKS = object_list(
    ticket_schema.LINK_FIELDS,
    'target is a ticket id, DOC id, URL or path; when says when to read it; summary is required for a URL or path',
)
NOW = field_arguments(ticket_schema.NOW_FIELDS)
FIELDS = {
    'context': {'type': 'string', 'description': 'What the next agent must know that is not the goal'},
    'links': LINKS,
    'blocker': BLOCKER,
    'model_selection': MODEL_SELECTION,
    'cancellation': CANCELLATION,
    'complexity': {
        'type': ['integer', 'null'],
        'minimum': 1,
        'maximum': 10,
        'description': 'Estimated ticket complexity score from 1 to 10 points.',
    },
    'impact': {
        'type': ['integer', 'null'],
        'enum': [1, 2, 3, None],
        'description': 'How much the ticket matters within its priority level: 1 small, 2 medium, 3 large.',
    },
    'confidence': {
        'type': ['integer', 'null'],
        'enum': [50, 80, 100, None],
        'description': 'Percent confidence in the impact. Score is impact x confidence / complexity and orders '
        'tickets only within a priority level.',
    },
    'work_type': {'type': 'string', 'enum': ['planned', 'experimental', 'research', 'proposal']},
    'work_category': {
        'type': ['string', 'null'],
        'enum': ['product', 'factory', 'evaluation', 'emergency', None],
        'description': 'Ticket intent override for the work category. Null inherits from the effective milestone, '
        'then the project default. Priority never sets it. task shows effective_category {category, source, '
        'source_id, issues}.',
    },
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


def default_category(owner: str) -> dict:
    return {**FIELDS['work_category'], 'description': f'Default work category for {owner}; only Kevin sets it.'}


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
        'description': 'Recurrence rule object (interval, daily, or cron) or shorthand string. Daily and cron '
        'rules take an IANA timezone (for example America/Toronto) so runs keep their wall-clock time across DST; '
        'the default is UTC.',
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
        'check_permission',
        'Ask before asking Kevin: may this action be done on this exact target? Answers yes, no or ask, with the '
        'one rule that decides it. ask, or a failed call, means ask Kevin. A yes with conditions holds only when '
        'they are met. A permission never covers a step only Kevin can do by hand, such as an install.',
        {'action': TEXT, 'target': TEXT},
        ('action', 'target'),
        read=True,
    ),
    tool(
        'draft_permission',
        'Draft a permission from something Kevin said, with his exact words and the full question. It stays pending '
        'and answers ask until Kevin confirms it himself.',
        {'action': TEXT, 'target': TEXT, 'effect': TEXT, 'question': TEXT, 'words': TEXT, 'source': TEXT,
         'said_at': {'type': 'number'}, 'conditions': TEXT, 'contradicts': TEXT},
        ('action', 'target', 'effect', 'question', 'words', 'source', 'said_at'),
    ),
    tool(
        'report_answer',
        "Record an answer Kevin typed in the project chat, with his exact words, the message id and the question it "
        'answers. It is marked as reported by an agent: it approves no start, release, merge or access change. Only '
        'the claude-mac token may call it.',
        {'id': TEXT, 'message_id': TEXT, 'words': TEXT, 'question': TEXT},
        ('id', 'message_id', 'words', 'question'),
    ),
    tool(
        'agent_close',
        'Close a ticket for Kevin, held labels included. outcome done needs proof {commit, live, review: {reviewer, '
        "verdict: 'pass', reference, commit}} and a live release or healthy default-branch delivery recording that "
        "commit. outcome wont_do needs answer_id from report_answer. Only the claude-mac token may call it.",
        {
            'id': TEXT,
            'version': {'type': 'integer'},
            'outcome': {'type': 'string', 'enum': ['done', 'wont_do']},
            'proof': {
                'type': 'object',
                'properties': {
                    'commit': TEXT,
                    'live': TEXT,
                    'review': {
                        'type': 'object',
                        'properties': {
                            'reviewer': TEXT, 'verdict': {'type': 'string', 'enum': ['pass']}, 'reference': TEXT,
                            'commit': TEXT,
                        },
                        'required': ['reviewer', 'verdict', 'reference', 'commit'],
                        'additionalProperties': False,
                    },
                },
                'required': ['commit', 'live', 'review'],
                'additionalProperties': False,
            },
            'answer_id': {'type': 'integer'},
            'claim_token': TEXT,
        },
        ('id', 'version', 'outcome'),
    ),
    tool(
        'agent_closes',
        'List tickets agents closed and Kevin answers agents reported, newest first, for a summary. Reopen one with '
        'update_task status=ready.',
        {'days': {'type': 'integer', 'minimum': 1, 'maximum': 90}},
        read=True,
    ),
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
        'Load project context. Omit sections: a project with a page returns project, page and memories, else '
        'everything. Read the page first and ask for other sections only when the work needs them. id takes the '
        'project id, '
        'name or repository name; the response project.id is the id to use elsewhere.',
        {
            'id': TEXT,
            'sections': {
                'type': 'array',
                'items': {'type': 'string', 'enum': CONTEXT_SECTIONS},
            },
        },
        ['id'],
        True,
    ),
    tool(
        'save_project',
        'Create or update a project. id is a 2–16 character lowercase key; locations maps machine names to paths. Set '
        'update=true to update. status active, paused or archived puts a project on hold (agents and dispatch skip it,'
        ' claims return 409 project_paused, and its ready and blocked tickets are parked as needs_spec with label '
        'paused-project until it is active again, when they return to ready); give status_reason and an optional '
        'resume_on date (YYYY-MM-DD). '
        'require_proof=true makes planned and experimental tickets need a valid `## Proof` block to move to review or '
        'done. page_id names the document (kind document, no task) shown as the project page; empty clears it.',
        {
            'page_id': TEXT,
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
            'work_category': default_category('the project\'s tickets'),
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
        'work without double-counting parent tickets. dispatch_hold=true keeps its own and inherited tickets out of '
        'ready_queue, next_task and claims while it is planned (P0 exempt); only Kevin can lift a hold. '
        'major_initiative=true marks sustained, coordinated multi-ticket factory work (work_category factory); at '
        'most two can be active, only Kevin designates or activates one, and swap_with names an active one to pause '
        'in the same change. Product milestones and small independent fixes stay ordinary and take no slot.',
        {
            'id': TEXT,
            'project_id': TEXT,
            'project_ids': {'type': 'array', 'items': TEXT},
            'title': TEXT,
            'description': TEXT,
            'outcome': TEXT,
            'status': {'type': 'string', 'enum': ['planned', 'active', 'done', 'cancelled']},
            'target_date': {'type': ['string', 'null']},
            'dispatch_hold': {'type': 'boolean'},
            'major_initiative': {'type': 'boolean'},
            'swap_with': {'type': ['string', 'null']},
            'version': {'type': 'integer'},
            'work_category': default_category('tickets under this milestone'),
            'idempotency_key': TEXT,
        },
        ['title'],
    ),
    tool(
        'tasks',
        'Find tasks. Returns compact summaries by default (pass compact=false for full descriptions; read one task '
        'with task). Results are paginated; use offset to fetch more. Priorities are P0 critical, P1 high, P2 '
        'normal/default, P3 low/deferred; lower numbers are more urgent. status=blocked or review leaves out '
        'paused and archived projects unless project_id names one or include_paused=true.',
        {
            'compact': {'type': 'boolean'},
            'include_paused': INCLUDE_PAUSED,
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
        'Read a ticket, short by default: now (state, next, waiting_for), goal, done_when, context, links, result, '
        'open_question, decisions (recorded human decisions only), findings, handoff, and the version to write with. '
        'Read this first; open a link only when its "when" applies. omitted lists each left-out part with the '
        'argument that returns it.',
        {
            'id': TEXT,
            'comments': {'type': 'string', 'enum': ['recent', 'all']},
            'events': {'type': 'string', 'enum': ['summary', 'full']},
            'full': {'type': 'boolean'},
        },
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
        'for retry safety. project_id also accepts the project name or repository name. For anything you noticed '
        'yourself, agent_loop "What earns a new ticket" applies: a small follow-up that is part of what you are '
        'already changing is fixed there, a duplicate goes on the open ticket, and new tickets are for real bugs, '
        'security findings (always filed, never downgraded), the user\'s asks, steps of approved plans and what '
        'another rule calls for.',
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
        'Edit a task with its current version. Without version the call is refused with a 409 whose current_version '
        'field holds the version to send; a stale version gets the same 409. Include claim_token for claimed tasks. '
        'done requires result with evidence (prefer complete and submit_for_review). review or blocked releases the '
        'claim. Submitting to review with a valid '
        '`## Proof` result (see '
        'docs/agents.md) on a planned or experimental ticket is verified by the server and lands in done (auto-done). '
        'Review is only for human decisions: a submission that does not auto-complete needs review_reason (decision, '
        'with the question and options in reason; security_close for security-labelled tickets; proposal_review when '
        'the ticket\'s document is submitted, which completes research, proposal and "Investigate:" tickets). '
        'Otherwise use blocked (owner agent while awaiting release; file_question when Kevin is needed) or done. '
        'From review an agent may withdraw to ready or blocked with a required reason, or cancel with cancellation '
        'resolution superseded naming the superseding ticket id in its reason. When a submission stays in review the '
        'response has auto_done false and auto_done_problems. Check a result first with validate_proof. '
        + PROOF_FORMAT,
        {
            **{k: v for k, v in FIELDS.items() if k not in ('idempotency_key', 'project_id')},
            'status': {'type': 'string', 'enum': [*FIELDS['status']['enum'], WAITING_STATUS]},
            'waiting': WAITING,
            **NOW,
            'inferred_dependencies': object_list(
                ticket_schema.INFERRED_FIELDS,
                'Label dependencies this call adds as inferred ordering, not real prerequisites',
            ),
            'id': TEXT,
            'claim_token': TEXT,
            'retroactive_reason': TEXT,
            'reason': TEXT,
            'review_reason': {'type': 'string', 'enum': ['decision', 'security_close', 'proposal_review']},
            'off_kevin_list': OFF_KEVIN_LIST,
        },
        ['id'],
    ),
    tool(
        'submit_for_review',
        'BENCH-195: hand finished work over. Moves your claimed in_progress task to review with result in one call; '
        'the cached claim token is sent for you. A planned or experimental ticket whose result holds a valid Proof '
        'is verified by the server and lands in done (auto-done). Otherwise send review_reason (decision with the '
        'question and options in reason, security_close, or proposal_review once the document is submitted). '
        'Without version the 409 names current_version. Every refusal names next_action.',
        {
            'id': TEXT,
            'version': FIELDS['version'],
            'result': TEXT,
            'review_reason': {'type': 'string', 'enum': ['decision', 'security_close', 'proposal_review']},
            'reason': TEXT,
            **NOW,
            'off_kevin_list': OFF_KEVIN_LIST,
        },
        ['id', 'result'],
    ),
    tool(
        'complete',
        'BENCH-195: mark a task done. Needs your active claim (the cached claim token is sent for you) and result '
        'with evidence; for work finished without a claim send retroactive_reason instead. A ticket you parked and '
        'recorded a healthy delivery for needs neither: see record_delivery. On any ticket but '
        'research and proposal work, result needs a `## Proof` block (format in validate_proof). On a task you '
        'submitted that waits in review, omit result: it completes once the server verifies the stored result. '
        'Agents never approve; that is Kevin\'s decision. Without version the 409 names current_version. Every 403 '
        'or 409 names '
        'next_action.',
        {
            'id': TEXT,
            'version': FIELDS['version'],
            'result': TEXT,
            'retroactive_reason': TEXT,
            **NOW,
            'off_kevin_list': OFF_KEVIN_LIST,
        },
        ['id'],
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
        'minutes of inactivity. Recovery requires a reason; the new claim includes any saved checkpoint. The agent '
        'that moved its claimed ticket to blocked may claim it back with a reason once the blocker is resolved, plus '
        'off_kevin_list when that blocker waited on Kevin. Do not claim it back only to record its release and '
        'close it: see record_delivery. '
        'Returns claim_token and project checkout context.',
        {
            'id': TEXT,
            'project_id': TEXT,
            'work_type': FIELDS['work_type'],
            'lease_seconds': {'type': 'integer', 'minimum': 60, 'maximum': 86400},
            'reason': TEXT,
            'off_kevin_list': OFF_KEVIN_LIST,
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
                'required': ['id', 'version', 'result'],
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
        'Ordered P0 first; within a level by score (highest first, unscored last), then oldest. '
        'claim without an id draws from this same dependency-safe queue. '
        'Paused and archived projects are left out unless include_paused=true (their tickets cannot be claimed). '
        'claimable=true returns only tasks claim accepts right now: it ignores include_paused and empties '
        'dependencies_resolved, whose blocked tickets are not claimable. Tickets under an initiative on dispatch hold '
        'are left out (P0 exempt); task shows dispatch_hold {code, initiative_id, reason, remedy}. A refused claim '
        'answers 409 with code unfinished_dependencies and blocking [{id, status}], task_not_ready, or '
        'initiative_hold.',
        {
            'project_id': TEXT,
            'include_paused': INCLUDE_PAUSED,
            'claimable': {'type': 'boolean'},
            'milestone_id': TEXT,
            'work_type': FIELDS['work_type'],
            'limit': {'type': 'integer'},
            'offset': {'type': 'integer'},
        },
        read=True,
    ),
    tool(
        'your_actions',
        'Older tickets only (agents now ask with file_question). List blocked tickets waiting on the user\'s own '
        'hands (blocker resolution owner user or shared), oldest '
        'first, with user_action as the exact steps and a count. Read-only; only the user marks one done, in the web '
        'UI. Paused and archived projects are left out unless project_id names one or include_paused=true.',
        {'project_id': TEXT, 'include_paused': INCLUDE_PAUSED, 'offset': {'type': 'integer'}},
        read=True,
    ),
    tool(
        'file_question',
        'File a question for Kevin about a ticket you hold a claim on. It starts unconfirmed and reaches no one until '
        'another token confirms it. This is the only way an agent puts something on Kevin. hands_on needs why to say '
        'what stops every agent and tool doing it; ask him to paste a command only for the Jonas, Manta and login '
        'exceptions. kind: money_or_player_data, access_or_login, destructive_or_first_publish, '
        'hands_on or product_direction. Only product_direction has a time limit: unanswered 3 days after Kevin was '
        'shown it on the web, its recommendation (which must be one of the option labels) is '
        'taken. Never use it for anything '
        'involving the other four. options: 2 to 4 objects {label, next, effect}; next is done or agent (the '
        'default). effect is proceed when choosing that option lets the work go ahead, else refuse (the default): '
        'refuse puts the ticket on Kevin\'s hold; proceed, a decline, a withdrawal or expiry send it to needs_spec, '
        'a lapsed recommendation counts as that answer, '
        'never straight to ready. Every surface shows the effect beside the label. Check each '
        'effect matches its label before confirming. claim_token is '
        'the claim on task_id. Send action and target (as in check_permission) with every question they fit; one a '
        'confirmed permission already answers is refused. An option may state rule allow or deny so that Kevin '
        'tapping it also sets that standing permission; the button and why then say so.',
        {
            'task_id': TEXT,
            'action': TEXT,
            'target': TEXT,
            'claim_token': TEXT,
            'what': TEXT,
            'why': TEXT,
            'recommendation': TEXT,
            'kind': {'type': 'string', 'enum': list(QUESTION_KINDS)},
            'options': {
                'type': 'array',
                'maxItems': QUESTION_OPTIONS_LIMIT,
                'items': {
                    'type': 'object',
                    'additionalProperties': False,
                    'required': ['label'],
                    'properties': {
                        'label': TEXT,
                        'next': {'type': 'string', 'enum': ['done', 'agent']},
                        'effect': {'type': 'string', 'enum': list(QUESTION_EFFECTS)},
                        'rule': {'type': 'string', 'enum': ['allow', 'deny']},
                    },
                },
            },
        },
        ['task_id', 'claim_token', 'what', 'why', 'recommendation', 'kind', 'options'],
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
            **NOW,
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
        'instead. Leave a handoff comment first and set next.',
        {
            'id': TEXT,
            'claim_token': TEXT,
            'reason': TEXT,
            'to_status': {'type': 'string', 'enum': ['ready', 'blocked']},
            'blocker': BLOCKER,
            **NOW,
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
        'Add a typed comment. Required fields by type: ' + comment_guide() + '. Each field is short; long material '
        'goes in a linked document. Questions for Kevin go in a blocker, not a comment. body is the old untyped '
        'form and is refused in strict mode.',
        {
            'id': TEXT,
            'type': {'type': 'string', 'enum': list(ticket_schema.COMMENT_TYPES)},
            **comment_arguments(),
            'body': TEXT,
            'reply_to': {'type': 'integer'},
            'links': LINKS,
            **NOW,
        },
        ['id'],
    ),
    tool(
        'documents',
        'List project/task documents or pending reviews. Filter status=in_review for the human review inbox.',
        {
            'project_id': TEXT,
            'task_id': TEXT,
            'kind': {
                'type': 'string', 'enum': ['document', 'memory', 'proposal', 'research', 'decision', 'incident']},
            'work_type': FIELDS['work_type'],
            'status': TEXT,
            'q': TEXT,
            'limit': {'type': 'integer'},
            'offset': {'type': 'integer'},
        },
        read=True,
    ),
    tool(
        'document',
        'Read a document: current content, review feedback and revision numbers. revisions="all" adds the text of '
        'every revision; diff_document compares two.',
        {'id': TEXT, 'revisions': {'type': 'string', 'enum': ['summary', 'all']}},
        ['id'],
        True,
    ),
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
        'stores durable project context. Provide title and Markdown content; open with a one-paragraph summary, which '
        'links show. Include claim_token when the task is claimed; without the claim a kind=document can still be '
        'attached and is saved as published. New revisions reset approval to draft.',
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
        'this revision. Read the human answers from the document tool (answers, reviews[].answers). Set routine true '
        'for a research or proposal document that asks Kevin nothing: it is published without review. Use it only when '
        'the document holds no decision and touches no money, security, access, public or launch matter; security '
        'and held tickets always go to review. Without routine, the document goes to review.',
        {
            'id': TEXT,
            'version': {'type': 'integer'},
            'revision': {'type': 'integer'},
            'feedback': TEXT,
            'claim_token': TEXT,
            'decision': DECISION,
            'routine': {'type': 'boolean'},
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
        'browser session may also record a receipt. If you parked the ticket as blocked with resolution owner '
        'agent and only recording and closing remain, do not claim it back: record the delivery, then call '
        'complete with result, both without a token. This does not apply to security or held tickets or waits on '
        'Kevin. If work remains, claim it. On a done or review task the agent that last held the claim may '
        'send a corrected receipt without a token: it is appended with amends_event_id and earlier receipts stay in '
        'the audit log. Required: id, '
        f"{', '.join(DELIVERY_REQUIRED)}; health_status is one of {', '.join(HEALTH_STATUSES)}.",
        {
            'id': TEXT,
            'claim_token': TEXT,
            'commit_sha': TEXT,
            'branch': TEXT,
            'worktree': TEXT,
            'keg_job_id': TEXT,
            'release_id': TEXT,
            'live_url': TEXT,
            'health_status': {
                'type': 'string',
                'enum': list(HEALTH_STATUSES),
                'description': f"Live health of the release: {', '.join(HEALTH_STATUSES)}",
            },
            'summary': TEXT,
            'evidence': TEXT,
            'non_default_branch_reason': TEXT,
        },
        ['id', *DELIVERY_REQUIRED],
    ),
    tool(
        'record_live_release',
        'Record that a project commit is live, with the release id and the commits it covers. Only a human session '
        'or a listed release writer may record one. Waits on a commit_live condition are met by a covering record.',
        {
            'project_id': TEXT,
            'commit_sha': TEXT,
            'release_id': TEXT,
            'covers': {'type': 'array', 'items': {'type': 'string'}},
        },
        ['project_id', 'commit_sha', 'release_id', 'covers'],
    ),
    tool(
        'void_live_release',
        'Void a live release record that was wrong. The row stays as history but no longer meets waits. Only a listed '
        'release writer or a human session may void one.',
        {'id': {'type': 'integer'}, 'reason': TEXT},
        ['id', 'reason'],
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
        'unknown. activity lists the latest comment or checkpoint per task; dispatch includes failed starts. '
        'schema_warning lists agent writes that strict mode would refuse; it is left out of the unfiltered list.',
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
                    'schema_warning',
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
            'project_id': TEXT,
            'kind': {
                'type': ['string', 'array'],
                'description': (
                    'Filter by content kind: comments, documents (every document kind), memory (only documents '
                    'whose kind is memory), tasks, or all.'
                ),
            },
            'limit': {'type': 'integer', 'minimum': 1, 'maximum': 200},
            'offset': {'type': 'integer', 'minimum': 0},
        },
        read=True,
    ),
    tool(
        'upcoming',
        'List dates coming up in active projects, overdue first, then earliest: milestone target dates, ticket '
        'check-backs (blocked or waiting_for_results), paused projects due to resume, schedule next runs and open '
        'follow-ups. Each row has kind, id and due (a Toronto day, or a time when one is stored). counts covers every '
        'page. Routine agent check-backs (24-hour default, Leon reviews, repeat or automatic waits) are only counted, '
        'in routine_check_backs_hidden. 50 rows by default.',
        {
            'kind': {'type': 'string', 'enum': list(KINDS)},
            'from': {'type': 'string', 'description': 'First day, YYYY-MM-DD; drops anything earlier, overdue too'},
            'to': {'type': 'string', 'description': 'Last day, YYYY-MM-DD, included'},
            'include_routine': {'type': 'boolean', 'description': 'List routine agent check-backs as rows'},
            'limit': {'type': 'integer', 'minimum': 1, 'maximum': MAX_LIMIT},
            'offset': {'type': 'integer', 'minimum': 0},
        },
        read=True,
    ),
    tool(
        'save_follow_up',
        'Add, change or complete a dated follow-up ("check this on 3 Jan", or a job that runs outside Workbench). '
        'upcoming lists open ones. key is a stable name you choose: the same key updates the same follow-up. A new '
        'one needs project_id, title, due and source (link or id of where it came from); later calls send only what '
        'changes. done=true completes it and takes it off the list.',
        {
            'key': TEXT,
            'project_id': TEXT,
            'title': TEXT,
            'due': {'type': 'string', 'description': 'Day, YYYY-MM-DD'},
            'source': TEXT,
            'done': {'type': 'boolean'},
        },
        ['key'],
    ),
    tool(
        'save_incident',
        'File an incident after a rollback or outage, or update one with id and version. A new one needs '
        'project_id, happened_at, broke (one line) and cause; prevention lists ticket ids and replaces the old list. '
        'List with documents kind=incident; find with search_content.',
        {
            'id': TEXT,
            'version': {'type': 'integer'},
            'project_id': TEXT,
            'happened_at': {'type': 'string', 'description': 'Date or ISO 8601 time'},
            'broke': TEXT,
            'cause': TEXT,
            'prevention': {'type': 'array', 'items': TEXT},
        },
    ),
    tool(
        'events',
        'Poll the event stream for agent coordination. Use next_cursor as after on the next request; more=true means '
        'another page is waiting. Empty results preserve the cursor. Compact rows name the changed fields and the '
        'first 200 characters of a comment; read one ticket with task for whole bodies.',
        {'after': {'type': 'integer'}, 'project_id': TEXT},
        read=True,
    ),
]

next(t for t in TOOLS if t['name']=='process_intake')['annotations']['openWorldHint']=True
for listed in TOOLS:
    if listed['name'] in LIST_TOOLS:
        listed['inputSchema']['properties'].update(LIST_PAGE)


def route(method: str, path: str, claim_token: str | None = None, query: dict | None = None) -> dict:
    spec = {'method': method, 'path': path}
    if query:
        spec['query'] = query
    if claim_token:
        spec['claim_token'] = claim_token
    return spec


ROUTES = {
    'check_permission': route('GET', '/api/permissions/check'),
    'draft_permission': route('POST', '/api/permissions'),
    'agent_close': route('POST', '/api/tasks/{id}/agent-close', 'id'),
    'agent_closes': route('GET', '/api/agent-closes'),
    'report_answer': route('POST', '/api/tasks/{id}/reported-answer', 'id'),
    'artifacts': route('GET', '/api/artifacts'),
    'audit': route('GET', '/api/audit'),
    'batch_create_tasks': route('POST', '/api/tasks/batch'),
    'checkpoint': route('POST', '/api/tasks/{id}/checkpoint', 'id'),
    'complete': route('POST', '/api/tasks/{id}/complete', 'id'),
    'comment': route('POST', '/api/tasks/{id}/comments'),
    'create_schedule': route('POST', '/api/schedules'),
    'create_task': route('POST', '/api/tasks'),
    'document': route('GET', '/api/documents/{id}', query={'revisions': 'summary'}),
    'documents': route('GET', '/api/documents'),
    'events': route('GET', '/api/events'),
    'heartbeat': route('POST', '/api/tasks/{id}/heartbeat', 'id'),
    'interrupted_tasks': route('GET', '/api/tasks/interrupted'),
    'milestone': route('GET', '/api/milestones/{id}'),
    'milestones': route('GET', '/api/milestones'),
    'record_delivery': route('POST', '/api/tasks/{id}/delivery', 'id'),
    'record_live_release': route('POST', '/api/live-releases'),
    'void_live_release': route('POST', '/api/live-releases/{id}/void'),
    'record_dispatch': route('POST', '/api/tasks/{id}/dispatches'),
    'record_slate': route('POST', '/api/slates'),
    'release': route('POST', '/api/tasks/{id}/release', 'id'),
    'save_artifact': route('POST', '/api/artifacts', 'task_id'),
    'submit_for_review': route('POST', '/api/tasks/{id}/submit', 'id'),
    'task': route('GET', '/api/tasks/{id}', query={'view': 'brief'}),
    'transfer_claim': route('POST', '/api/tasks/{id}/transfer', 'id'),
    'upcoming': route('GET', '/api/upcoming'),
    'save_follow_up': route('POST', '/api/follow-ups'),
    'save_incident': route('POST', '/api/incidents'),
    'update_task': route('PATCH', '/api/tasks/{id}', 'id'),
    'validate_proof': route('POST', '/api/tasks/{id}/validate-proof'),
    'your_actions': route('GET', '/api/your-actions'),
    'file_question': route('POST', '/api/boardroom/questions'),
}


def catalog() -> dict:
    return {'mcp_schema_version': MCP_SCHEMA_VERSION, 'tools': TOOLS, 'routes': ROUTES}
