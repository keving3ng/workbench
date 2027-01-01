import json
import re
from dataclasses import dataclass

SCHEMA_VERSION = 2
CHANGE_ROUTE = 'file a ticket in project bench labelled schema-change'
TEXT = 'text'
ENUM = 'enum'
REFERENCE = 'reference'
COMMENT_ID = 'comment id'
FIELD_CHARS = 600
NAME_CHARS = 100
NOW_CHARS = 300
LINK_CHARS = 100
TARGET_CHARS = 1000
CONTEXT_CHARS = 4000
INFERRED_CHARS = 200
REJECTED_CHARS = 1_000_000


@dataclass(frozen=True)
class Field:
    name: str
    example: str
    kind: str = TEXT
    limit: int = FIELD_CHARS
    choices: tuple[str, ...] = ()
    required: bool = True

    @property
    def expected(self) -> str:
        if self.kind == ENUM:
            return 'one of ' + ', '.join(self.choices)
        if self.kind == REFERENCE:
            return 'a reference: commit sha, ticket id, DOC id, comment:<id>, release:<id>, URL, path or branch:<name>'
        if self.kind == COMMENT_ID:
            return 'the integer id of a comment on this ticket'
        return f'text of 1 to {self.limit} characters'


VERDICTS = ('pass', 'fail')
ACTIVITY = 'activity'
AGENT_ACTIVITY_KINDS = ('progress', 'automatic')
REJECTED_WRITE = 'rejected_write'
ACTIVITY_KINDS = (*AGENT_ACTIVITY_KINDS, REJECTED_WRITE)

COMMENT_SHAPES: dict[str, tuple[Field, ...]] = {
    'decision': (
        Field('what', 'Keep the cache in SQLite'),
        Field('by', 'codex', limit=NAME_CHARS),
        Field('proof', 'comment:123', REFERENCE),
    ),
    'finding': (
        Field('learned', 'The worker restarts every hour'),
        Field('evidence', 'logs show 24 starts on 27 Dec'),
        Field('changes', 'Fix the health check before the queue'),
        Field('replaces', '123', COMMENT_ID, required=False),
    ),
    'handoff': (
        Field('done', 'Parser and its tests'),
        Field('left', 'Wire the route and release'),
        Field('saved_at', 'branch:bench-1-parser', REFERENCE),
    ),
    'review': (
        Field('verdict', 'fail', ENUM, choices=VERDICTS),
        Field('fix', 'Refuse an empty title'),
    ),
    'note': (
        Field('to', 'bullpen', limit=NAME_CHARS),
        Field('do', 'Skip this ticket until BENCH-2 is done'),
    ),
}
ACTIVITY_FIELDS = (
    Field('kind', 'progress', ENUM, choices=AGENT_ACTIVITY_KINDS),
    Field('text', 'Tests pass; starting the release'),
)
COMMENT_TYPES = (*COMMENT_SHAPES, ACTIVITY)
NOW_FIELDS = (
    Field('next', 'Release and check health', limit=NOW_CHARS, required=False),
    Field('waiting_for', 'BENCH-2 to finish', limit=NOW_CHARS, required=False),
)
NOW_NAMES = tuple(item.name for item in NOW_FIELDS)
LINK_FIELDS = (
    Field('target', 'DOC-0123456789AB', limit=TARGET_CHARS),
    Field('when', 'you change the parser', limit=LINK_CHARS),
    Field('summary', 'Error codes the service returns', limit=LINK_CHARS, required=False),
)
INFERRED_FIELDS = (
    Field('id', 'BENCH-2', limit=NAME_CHARS),
    Field('reason', 'both change src/parser.py', limit=INFERRED_CHARS),
)

TRANSITIONS: dict[str, tuple[str, ...]] = {
    'needs_spec': ('ready', 'blocked', 'cancelled'),
    'ready': ('needs_spec', 'in_progress', 'blocked', 'done', 'cancelled'),
    'in_progress': ('ready', 'blocked', 'review', 'done', 'cancelled', 'waiting_for_results'),
    'waiting_for_results': ('ready', 'blocked', 'in_progress', 'done', 'cancelled'),
    'blocked': ('ready', 'needs_spec', 'in_progress', 'done', 'cancelled'),
    'review': ('ready', 'blocked', 'done', 'cancelled'),
    'done': ('ready', 'needs_spec'),
    'cancelled': ('ready', 'needs_spec'),
}
WAITING_ROUTE = ('only a claimed ticket can wait for results: claim it first '
                 '(if it is blocked, move it to ready, then claim)')
CLEARING_KEYS = ('task_id', 'condition', 'user_action', 'options', 'url')

COMMENT_KEYS = ('type', 'body', 'reply_to', 'links', *NOW_NAMES)
TASK_KEYS = (
    'title', 'description', 'acceptance', 'context', 'links', 'status', 'priority', 'legacy_priority', 'labels',
    'result', 'work_type', 'work_category', 'complexity', 'impact', 'confidence', 'parent_id', 'milestone_id',
    'depends_on', 'blocker', 'model_selection', 'cancellation',
)
WRITE_KEYS: dict[str, tuple[str, ...]] = {
    'create_task': (*TASK_KEYS, 'project_id', 'idempotency_key', 'source', 'claim_token', 'version'),
    'batch_item': (*TASK_KEYS, 'project_id', 'idempotency_key', 'source', 'claim_token', 'ref_id', 'local_id'),
    'batch_create_tasks': ('project_id', 'milestone_id', 'idempotency_key', 'claim_token', 'tasks'),
    'update_task': (*TASK_KEYS, *NOW_NAMES, 'inferred_dependencies', 'waiting', 'version', 'claim_token',
                    'retroactive_reason', 'reason', 'review_reason', 'off_kevin_list'),
    'release': (*NOW_NAMES, 'claim_token', 'reason', 'to_status', 'blocker', 'lease_seconds'),
    'checkpoint': (*NOW_NAMES, 'claim_token', 'worktree_path', 'git_branch', 'last_commit_sha', 'progress_summary',
                   'step'),
}
BLOCKER_KEYS = ('cause', 'reason', 'resolution', 'check_after', 'check_after_default', 'keeps_coming_back')
RESOLUTION_KEYS = ('owner', 'action', 'user_action', 'task_id', 'url', 'kind', 'recommendation', 'options',
                   'condition')
BLOCKER_EXAMPLE = {'cause': 'dependency', 'reason': 'Needs BENCH-2',
                   'resolution': {'owner': 'agent', 'action': 'Resume', 'task_id': 'BENCH-2'}}

SHA = re.compile(r'[0-9a-f]{7,40}')
DOCUMENT_ID = re.compile(r'DOC-[0-9A-F]+', re.IGNORECASE)
TICKET_ID = re.compile(r'[A-Z][A-Z0-9]*-\d+')
RECORD_REFERENCE = re.compile(r'(comment|release):([A-Za-z0-9._-]+)')
OTHER_REFERENCE = re.compile(r'https?://\S+|branch:\S+|(~|\.)?/\S+|[\w.-]+(/[\w.-]+)+')


def problem(field: str, expected: str, example: object) -> dict:
    return {'field': field, 'expected': expected, 'example': example}


def describe(problems: list[dict]) -> str:
    return '; '.join(f"{item['field']}: expected {item['expected']} (example: {json.dumps(item['example'])})"
                     for item in problems)


def reference_kind(value: str) -> str | None:
    if DOCUMENT_ID.fullmatch(value):
        return 'document'
    if TICKET_ID.fullmatch(value):
        return 'ticket'
    named = RECORD_REFERENCE.fullmatch(value)
    if named:
        return named[1]
    if SHA.fullmatch(value):
        return 'commit'
    return 'other' if OTHER_REFERENCE.fullmatch(value) else None


def value_problem(item: Field, value: object, label: str) -> dict | None:
    if item.kind == COMMENT_ID:
        valid = type(value) is int
    elif item.kind == ENUM:
        valid = value in item.choices
    else:
        valid = isinstance(value, str) and 0 < len(value.strip()) <= item.limit and '\0' not in value
        valid = valid and (item.kind != REFERENCE or reference_kind(value.strip()) is not None)
    return None if valid else problem(label, item.expected, item.example)


def field_problems(fields: tuple[Field, ...], data: dict, prefix: str = '') -> list[dict]:
    found = []
    for item in fields:
        value = data.get(item.name)
        if value is None or value == '':
            if item.required:
                found.append(problem(prefix + item.name, item.expected, item.example))
            continue
        found.append(value_problem(item, value, prefix + item.name))
    return [item for item in found if item]


def unknown_keys(data: dict, allowed: tuple[str, ...], prefix: str = '') -> list[dict]:
    return [problem(prefix + str(name), 'no such field; allowed: ' + ', '.join(sorted(allowed)),
                    'remove it, or ' + CHANGE_ROUTE)
            for name in sorted(set(data) - set(allowed), key=str)]


def comment_allowed(kind: str | None) -> tuple[str, ...]:
    if kind == ACTIVITY:
        return ('type', 'reply_to', 'links', *NOW_NAMES, *(item.name for item in ACTIVITY_FIELDS))
    shape = tuple(item.name for item in COMMENT_SHAPES.get(kind, ()))
    return tuple(name for name in COMMENT_KEYS if name != 'body' or not shape) + shape


def comment_problems(data: dict) -> list[dict]:
    kind = data.get('type')
    now = field_problems(NOW_FIELDS, data)
    if not isinstance(kind, str) or kind not in COMMENT_TYPES:
        wanted = problem('type', 'one of ' + ', '.join(COMMENT_TYPES), 'finding')
        return [wanted, *unknown_keys(data, comment_allowed(None)), *now]
    shape = ACTIVITY_FIELDS if kind == ACTIVITY else COMMENT_SHAPES[kind]
    return [*field_problems(shape, data), *unknown_keys(data, comment_allowed(kind)), *now]


def blocker_problems(blocker: object) -> list[dict]:
    if not isinstance(blocker, dict):
        return []
    found = unknown_keys(blocker, BLOCKER_KEYS, 'blocker.')
    resolution = blocker.get('resolution')
    if isinstance(resolution, dict):
        found += unknown_keys(resolution, RESOLUTION_KEYS, 'blocker.resolution.')
    cleared_by = isinstance(resolution, dict) and any(resolution.get(name) for name in CLEARING_KEYS)
    if not cleared_by and not blocker.get('check_after'):
        found.append(problem(
            'blocker', 'a clearing condition: check_after, or resolution.' + ', resolution.'.join(CLEARING_KEYS),
            BLOCKER_EXAMPLE))
    return found


def write_problems(operation: str, data: dict) -> list[dict]:
    found = unknown_keys(data, WRITE_KEYS[operation])
    found += field_problems(NOW_FIELDS, data)
    if isinstance(data.get('context'), str) and len(data['context']) > CONTEXT_CHARS:
        found.append(problem('context', f'text of up to {CONTEXT_CHARS} characters', 'Link a document instead'))
    return found + blocker_problems(data.get('blocker'))


def sql_list(values: tuple[str, ...]) -> str:
    return ','.join(f"'{value}'" for value in values)


def sql_value_rule(column: str, item: Field) -> str:
    value = f"json_extract({column},'$.{item.name}')"
    if item.kind == COMMENT_ID:
        rule = f"typeof({value})='integer'"
    elif item.kind == ENUM:
        rule = f'{value} IN ({sql_list(item.choices)})'
    else:
        rule = f"typeof({value})='text' AND length(trim({value})) BETWEEN 1 AND {item.limit}"
    return f'coalesce({rule},0)' if item.required else f'({value} IS NULL OR coalesce({rule},0))'


def sql_shape_rule(kind: str, fields: tuple[Field, ...]) -> str:
    names = sql_list(tuple(item.name for item in fields))
    rules = [sql_value_rule('NEW.fields', item) for item in fields]
    rules.append(f'NOT EXISTS (SELECT 1 FROM json_each(NEW.fields) WHERE key NOT IN ({names}))')
    return f"(NEW.type='{kind}' AND {' AND '.join(rules)})"


def sql_comment_rule() -> str:
    rejected = (f"(NEW.type='{ACTIVITY}' AND json_extract(NEW.fields,'$.kind')='{REJECTED_WRITE}' "
                f"AND length(json_extract(NEW.fields,'$.text'))<={REJECTED_CHARS})")
    shapes = [sql_shape_rule(kind, fields) for kind, fields in COMMENT_SHAPES.items()]
    return ' OR '.join([*shapes, sql_shape_rule(ACTIVITY, ACTIVITY_FIELDS), rejected])
