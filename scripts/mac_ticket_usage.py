import json
import sys
from datetime import date, datetime, timedelta
from datetime import time as clock
from pathlib import Path

from scripts.mac_counters import MALFORMED, prompt_band, skip
from scripts.mac_spend import CLAUDE_TRANSCRIPTS, calls_of_entry, entries, merge_call, parse_time, toronto
from workbench.client import request
from workbench.spend import EARLIEST_DAY, ZONE
from workbench.spend_prices import usd_for
from workbench.usage_rows import UNATTRIBUTED

WORKBENCH_TOOL = 'mcp__workbench__'
CLAIMS = ('claim', 'next_task')
ENDS = ('submit_for_review', 'complete', 'release', 'transfer_claim', 'agent_close')
OVERLAP = 'overlapping_claims'
SOURCE = 'mac_claude'
MACHINE = 'mac'
DEFAULT_CLOSED_DAYS = 7
OWNER_KEYS = ('session', 'ticket', 'overlap')
NOON = clock(12)
CLAIM_IDLE = timedelta(hours=2)


def blocks(entry: dict, kind: str) -> list[dict]:
    message = entry.get('message')
    content = message.get('content') if isinstance(message, dict) else None
    if not isinstance(content, list):
        return []
    return [block for block in content if isinstance(block, dict) and block.get('type') == kind]


def result_object(block: dict) -> dict:
    content = block.get('content')
    parts = [part.get('text', '') for part in content if isinstance(part, dict)] if isinstance(content, list) else []
    try:
        found = json.loads(content if isinstance(content, str) else ''.join(parts))
    except json.JSONDecodeError:
        return {}
    return found if isinstance(found, dict) else {}


def workbench_change(name: str, given: dict, result: dict) -> tuple[str, str] | None:
    if name in CLAIMS:
        task = result.get('task') if isinstance(result.get('task'), dict) else result
        claimed = 'claim_token' in result or 'claim_token' in task
        return ('open', task['id']) if claimed and task.get('id') else None
    ticket = str(given.get('id', '')).upper()
    if not ticket:
        return None
    ended = name in ENDS or (name == 'update_task' and given.get('status') not in (None, 'in_progress'))
    return ('close' if ended else 'touch'), ticket


def workbench_events(path: Path) -> list[tuple[datetime, str, str, Path]]:
    pending, events = {}, []
    for entry in entries(path, '"tool_'):
        for block in blocks(entry, 'tool_use'):
            name = str(block.get('name', ''))
            if name.startswith(WORKBENCH_TOOL):
                pending[block.get('id')] = (name.removeprefix(WORKBENCH_TOOL), block.get('input') or {})
        for block in blocks(entry, 'tool_result'):
            call = pending.pop(block.get('tool_use_id'), None)
            if call is None or block.get('is_error') or not entry.get('timestamp'):
                continue
            change = workbench_change(*call, result_object(block))
            if change is not None:
                events.append((parse_time(entry['timestamp']), *change, path))
    return events


def claim_end(start: datetime, later: list[tuple]) -> datetime:
    last = start
    for at, action, *_ in later:
        if at - last > CLAIM_IDLE:
            break
        if action == 'close':
            return at
        last = at
    return last + CLAIM_IDLE


def claim_spans(events: list[tuple]) -> dict[Path, list[tuple]]:
    ordered = sorted(events, key=lambda event: event[0])
    spans: dict[Path, list[tuple]] = {}
    for position, (start, action, ticket, path) in enumerate(ordered):
        if action != 'open':
            continue
        later = [event for event in ordered[position + 1:] if event[2] == ticket]
        spans.setdefault(path, []).append((start, claim_end(start, later), ticket))
    return spans


def held_at(spans: list[tuple], at: datetime) -> list[str]:
    return list(dict.fromkeys(ticket for start, end, ticket in spans if start <= at < end))


def session_of(root: Path, path: Path) -> str:
    parts = path.relative_to(root).parts
    return parts[parts.index('subagents') - 1] if 'subagents' in parts else path.stem


def parent_of(root: Path, path: Path) -> Path | None:
    parts = path.relative_to(root).parts
    if 'subagents' not in parts:
        return None
    return root.joinpath(*parts[:parts.index('subagents')]).with_suffix('.jsonl')


def first_moment(path: Path) -> tuple[str, float, str]:
    stamp = next((entry['timestamp'] for entry in entries(path, '"timestamp"') if entry.get('timestamp')), '')
    return str(stamp), path.stat().st_mtime, str(path)


def session_spans(root: Path, paths: list[Path]) -> dict[Path, list[tuple]]:
    events: dict[str, list] = {}
    for path in paths:
        events.setdefault(session_of(root, path), []).extend(workbench_events(path))
    spans: dict[Path, list[tuple]] = {}
    for found in events.values():
        spans.update(claim_spans(found))
    return spans


def owned_calls(root: Path) -> list[dict]:
    paths = sorted(root.glob('**/*.jsonl'), key=first_moment)
    spans = session_spans(root, paths)
    seen: dict[tuple, dict] = {}
    for path in paths:
        for entry in entries(path, '"usage"'):
            try:
                found = list(calls_of_entry(entry, False))
            except MALFORMED:
                skip(path, 'line')
                continue
            for key, call in found:
                held = held_at(spans.get(path, []), call['at']) or \
                    held_at(spans.get(parent_of(root, path), []), call['at'])
                owner = {'session': session_of(root, path), 'ticket': held[-1] if held else None,
                         'overlap': len(held) > 1}
                first = {name: seen[key][name] for name in OWNER_KEYS} if key in seen else owner
                merge_call(seen, key, {**call, **owner})
                seen[key] = {**seen[key], **first}
    return list(seen.values())


def usage_row(session: str, ticket: str | None, day: str, calls: list[dict]) -> dict:
    models: dict[str, dict] = {}
    costs = []
    for call in calls:
        counts = models.setdefault(call['model'], dict.fromkeys(
            ('input_tokens', 'output_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens'), 0))
        counts['input_tokens'] += call['input_tokens']
        counts['output_tokens'] += call['output_tokens']
        counts['cache_read_input_tokens'] += call['cache_read_tokens']
        counts['cache_creation_input_tokens'] += call['cache_write_5m_tokens'] + call['cache_write_1h_tokens']
        costs.append(usd_for({**call, 'day': day, 'prompt_band': prompt_band(call)}))
    return {
        'idempotency_key': f'{session}:{ticket or UNATTRIBUTED}:{day}',
        'session_id': session, 'task_id': ticket, 'source': SOURCE, 'machine': MACHINE,
        'model': ','.join(sorted(models)), 'model_usage': models,
        **{field: sum(counts[field] for counts in models.values()) for field in next(iter(models.values()))},
        'estimated_cost_usd': None if None in costs else round(sum(costs), 6),
        'quality_flags': [OVERLAP] if any(call['overlap'] for call in calls) else None,
        'recorded_at': datetime.combine(date.fromisoformat(day), NOON, ZONE).isoformat(),
    }


def ticket_rows(root: Path, first_day: str, today: str) -> list[dict]:
    groups: dict[tuple, list] = {}
    for call in owned_calls(root):
        day = toronto(call['at'])
        if first_day <= day < today:
            groups.setdefault((day, call['session'], call['ticket'] or ''), []).append(call)
    return [usage_row(session, ticket or None, day, calls)
            for (day, session, ticket), calls in sorted(groups.items())]


def post(row: dict) -> str:
    try:
        request('POST', '/api/usage-rows', row)
    except RuntimeError as error:
        for code in ('usage_row_duplicate', 'usage_row_conflict'):
            if code in str(error):
                return code
        raise
    return 'sent'


def main() -> None:
    today = datetime.now(ZONE).date()
    first = EARLIEST_DAY if '--all' in sys.argv else (today - timedelta(days=DEFAULT_CLOSED_DAYS)).isoformat()
    rows = ticket_rows(CLAUDE_TRANSCRIPTS, first, today.isoformat())
    if '--dry-run' in sys.argv:
        print(json.dumps(rows))
        return
    outcomes = {'sent': 0, 'usage_row_duplicate': 0, 'usage_row_conflict': 0}
    for row in rows:
        outcomes[post(row)] += 1
    print(json.dumps({'ticket_usage': outcomes}))


if __name__ == '__main__':
    main()
