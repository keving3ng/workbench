import re
from datetime import datetime, timezone
from typing import Protocol

DIGEST_ACTOR = 'digest'
DIGEST_ROW_LIMIT = 500
DIGEST_WINDOW_SECONDS = 7 * 24 * 3600
DIGEST_KINDS = ('proposal', 'research', 'document')
AWAITING_STATUSES = ('in_review',)
PUBLISHED_STATUSES = ('published',)
NONE_LINE = 'None.'
MARKDOWN_SPECIALS = re.compile(r'([\\`*_\[\]#<>|@])')
CONTROL_CHARACTERS = re.compile(r'[\x00-\x1f\x7f-\x9f\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069\ufeff]')


class DigestStore(Protocol):
    def list_documents(self, filters: dict) -> list[dict]: ...

    def document_detail(self, key: str) -> dict: ...

    def save_document(self, data: dict, actor: str, key: str | None = None, reserved_ok: bool = False) -> dict: ...


def digest_title(project_id: str) -> str:
    return f'Digest: {project_id}'


def plain_text(value: str) -> str:
    return MARKDOWN_SPECIALS.sub(r'\\\1', CONTROL_CHARACTERS.sub(' ', value))


def utc_stamp(moment: float, pattern: str) -> str:
    return datetime.fromtimestamp(moment, timezone.utc).strftime(pattern)


def recent_documents(rows: list[dict], statuses: tuple[str, ...], now: float) -> list[dict]:
    earliest = now - DIGEST_WINDOW_SECONDS
    return [
        row for row in rows
        if row['status'] in statuses and row['kind'] in DIGEST_KINDS and row['updated_at'] >= earliest
    ]


def document_line(row: dict) -> str:
    stamp = utc_stamp(row['updated_at'], '%Y-%m-%d')
    title = plain_text(row['title'])
    author = plain_text(row['created_by'])
    return f"- {title} ({row['id']}, {row['kind']}, by {author}, {stamp})"


def section(heading: str, rows: list[dict]) -> list[str]:
    lines = [document_line(row) for row in rows] or [NONE_LINE]
    return [f'## {heading}', *lines, '']


def render_digest(project_id: str, rows: list[dict], now: float) -> str:
    header = [
        f'# {digest_title(project_id)}',
        '',
        f"Updated {utc_stamp(now, '%Y-%m-%d %H:%M UTC')}. Covers the last 7 days. Published documents need no review; "
        "documents awaiting a decision are in Kevin's review queue.",
        '',
    ]
    awaiting_section = section("Awaiting Kevin's decision", recent_documents(rows, AWAITING_STATUSES, now))
    published_section = section('Published without review', recent_documents(rows, PUBLISHED_STATUSES, now))
    return '\n'.join(header + awaiting_section + published_section)


def digest_document(store: DigestStore, project_id: str) -> dict | None:
    rows = store.list_documents({'project_id': project_id, 'kind': 'memory', 'limit': DIGEST_ROW_LIMIT})
    matches = [
        row for row in rows
        if row['title'] == digest_title(project_id) and row['created_by'] == DIGEST_ACTOR
    ]
    return matches[0] if matches else None


def update_digest(store: DigestStore, project_id: str, now: float) -> dict:
    rows = store.list_documents({'project_id': project_id, 'limit': DIGEST_ROW_LIMIT})
    content = render_digest(project_id, rows, now)
    current = digest_document(store, project_id)
    if current is None:
        return store.save_document(
            {'project_id': project_id, 'title': digest_title(project_id), 'kind': 'memory', 'content': content},
            DIGEST_ACTOR,
            reserved_ok=True,
        )
    if store.document_detail(current['id'])['content'] == content:
        return current
    return store.save_document(
        {
            'project_id': project_id,
            'title': digest_title(project_id),
            'kind': 'memory',
            'content': content,
            'version': current['version'],
        },
        DIGEST_ACTOR,
        current['id'],
        reserved_ok=True,
    )
