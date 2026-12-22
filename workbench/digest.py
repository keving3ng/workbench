from datetime import datetime, timezone

DIGEST_WINDOW_SECONDS = 7 * 24 * 3600
DIGEST_KINDS = ('proposal', 'research', 'document')
AWAITING_STATUSES = ('in_review',)
PUBLISHED_STATUSES = ('published',)
NONE_LINE = 'None.'


def digest_title(project_id: str) -> str:
    return f'Digest: {project_id}'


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
    return f"- {row['title']} ({row['id']}, {row['kind']}, by {row['created_by']}, {stamp})"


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
    awaiting = recent_documents(rows, AWAITING_STATUSES, now)
    published = recent_documents(rows, PUBLISHED_STATUSES, now)
    awaiting_section = section("Awaiting Kevin's decision", awaiting)
    published_section = section('Published without review', published)
    return '\n'.join(header + awaiting_section + published_section)
