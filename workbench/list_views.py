import json

from workbench.errors import Problem
from workbench.store import TASK_SUMMARY_FIELDS, is_truthy

DEFAULT_EVENT_LIMIT = 100
MAX_EVENT_LIMIT = 500
COMMENT_SUMMARY_CHARS = 200

COMPACT_FIELDS = {
    'tasks': TASK_SUMMARY_FIELDS,
    'ready': (*TASK_SUMMARY_FIELDS, 'work_category', 'effective_category'),
    'interrupted': (
        *TASK_SUMMARY_FIELDS, 'last_activity_at', 'stalled_for_seconds', 'last_progress_at', 'interruption_reason',
    ),
    'search': ('kind', 'id', 'parent_id', 'project_id', 'title', 'snippet', 'created_at'),
    'documents': ('id', 'project_id', 'task_id', 'kind', 'title', 'status', 'revision', 'version', 'updated_at'),
    'milestones': ('id', 'project_id', 'title', 'status', 'target_date', 'version', 'scope', 'progress'),
    'artifacts': ('id', 'project_id', 'task_id', 'document_id', 'filename', 'mime_type', 'size', 'created_at'),
    'schedules': (
        'id', 'project_id', 'title', 'status', 'enabled', 'priority', 'recurrence_label', 'next_run_at',
        'last_task_id', 'version',
    ),
    'audit': ('id', 'task_id', 'project_id', 'kind', 'actor', 'created_at', 'task_title', 'elapsed_seconds'),
    'actions': ('id', 'project_id', 'title', 'priority', 'version', 'owner', 'user_action'),
}


def page_numbers(query: dict, default: int, maximum: int) -> tuple[int, int]:
    try:
        return max(1, min(maximum, int(query.get('limit', default)))), max(0, int(query.get('offset', 0)))
    except (TypeError, ValueError) as parse_error:
        raise Problem(400, 'limit and offset must be integers') from parse_error


def compact_view(query: dict, result: dict, kind: str) -> dict:
    if not is_truthy(query.get('compact')):
        return result
    fields = COMPACT_FIELDS[kind]
    return {**result, 'items': [{f: item.get(f) for f in fields} for item in result['items']]}


def compact_ready_queue(query: dict, result: dict) -> dict:
    if not is_truthy(query.get('compact')):
        return result
    resolved = result['dependencies_resolved']
    return {
        **compact_view(query, result, 'ready'),
        'dependencies_resolved': resolved[:result['limit']],
        'dependencies_resolved_total': len(resolved),
    }


def actions_page(query: dict, result: dict) -> dict:
    if 'limit' not in query and 'offset' not in query:
        return compact_view(query, result, 'actions')
    limit, offset = page_numbers(query, MAX_EVENT_LIMIT, MAX_EVENT_LIMIT)
    items = result['items'][offset:offset + limit]
    end = offset + len(items)
    paged = {**result, 'items': items, 'limit': limit, 'offset': offset,
             'next_offset': end if end < result['count'] else None}
    return compact_view(query, paged, 'actions')


def event_brief(event: dict) -> dict:
    brief = {key: event[key] for key in ('id', 'task_id', 'project_id', 'kind', 'actor', 'created_at')}
    if event['kind'] == 'comment':
        brief['summary'] = (event['body'] or '')[:COMMENT_SUMMARY_CHARS]
        return brief
    try:
        body = json.loads(event['body'])
    except (TypeError, ValueError):
        body = None
    if isinstance(body, dict):
        brief['fields'] = list(body)
    return brief


def events_page(query: dict, rows: list[dict], limit: int) -> dict:
    after = int(query.get('after', 0) or 0)
    items = rows[:limit]
    if is_truthy(query.get('compact')):
        items = [event_brief(event) for event in items]
    return {'items': items, 'next_cursor': items[-1]['id'] if items else after, 'limit': limit,
            'more': len(rows) > limit}
