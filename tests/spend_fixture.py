import json
from datetime import UTC, date, datetime
from pathlib import Path

NOW = datetime(2026, 12, 27, 17, tzinfo=UTC).timestamp()
MILLION = 1_000_000
EVERY_KIND = {
    'input_tokens': MILLION, 'output_tokens': MILLION, 'cache_write_5m_tokens': MILLION,
    'cache_write_1h_tokens': MILLION, 'cache_read_tokens': MILLION,
}
IN_AND_OUT = {'input_tokens': MILLION, 'output_tokens': MILLION}
LATE_EVENING = '2026-12-28T03:00:00Z'
NEXT_NOON = datetime(2026, 12, 28, 17, tzinfo=UTC).timestamp()
SONNET_WAIT = {'input_tokens': MILLION, 'iterations': [
    {'type': 'advisor_message', 'model': 'claude-opus-5-6', 'input_tokens': MILLION}]}
COUNTED = {
    'day': '2026-12-27', 'claude_calls': 3, 'wait_calls': 1, 'unpriced_calls': 0,
    'advisor': {'main': {'calls': 1, 'usd': 4.0}},
    'subagent_models': {'claude-haiku-5-5': {'calls': 2, 'usd': 0.002}},
    'context_bands': {'400k+': {'calls': 1, 'usd': 2.0}, '<50k': {'calls': 2, 'usd': 0.002}},
    'reviews': {'passed': 1, 'failed': 1, 'unclear': 0}, 'tickets_reviewed_7d': 2, 'tickets_rereviewed_7d': 1,
}

def tool_call(key: str, day: str, command: str, seconds: int) -> list[dict]:
    block = {'type': 'tool_use', 'id': key, 'name': 'Bash', 'input': {'command': command}}
    done = {'type': 'tool_result', 'tool_use_id': key}
    return [
        {'type': 'assistant', 'sessionId': 's', 'timestamp': f'{day}T15:00:00Z',
         'message': {'id': key, 'content': [block]}},
        {'type': 'user', 'sessionId': 's', 'timestamp': f'{day}T15:{seconds // 60:02}:{seconds % 60:02}Z',
         'message': {'content': [done]}},
    ]


TOOL_CALLS = [
    *tool_call('old', '2026-12-13', 'git log', 1),
    *tool_call('a', '2026-12-15', 'git status', 2),
    *tool_call('b', '2026-12-22', 'git status', 4),
    *tool_call('c', '2026-12-23', 'npm test', 100),
]
TODAY = date(2026, 12, 28)
SLEEP_LOG = ('2026-12-21 00:00:00 +0000 Assertions\n2026-12-23 15:00:00 +0000 Sleep\n'
             '2026-12-23 15:00:01 +0000 Wake Requests x\n2026-12-23 15:01:00 +0000 Wake\n')
LATER_SLEEP_LOG = '2026-12-22 00:00:00 +0000 Assertions\n'


def write_tool_calls(root: Path) -> Path:
    write_lines(root / 'one' / 'a.jsonl', TOOL_CALLS)
    return root / 'one' / 'a.jsonl'


def timed(seconds: float) -> dict:
    return {'calls': 1, 'median_s': seconds, 'p95_s': seconds, 'p99_s': seconds, 'blocked_hours': seconds / 3600}


FIRST_TOOL_WEEK = {'week': '2026-12-14', 'calls': 1, 'sleep_checked': False, 'kinds': {'git': timed(2.0)}}
SECOND_TOOL_WEEK = {'week': '2026-12-21', 'calls': 2, 'sleep_checked': True,
                    'kinds': {'git': timed(4.0), 'tests': timed(40.0)}}
REFUSED_TOOL_WEEKS = (
    {**SECOND_TOOL_WEEK, 'week': '2026-12-22'}, {**SECOND_TOOL_WEEK, 'calls': 0},
    {**SECOND_TOOL_WEEK, 'kinds': {'said': timed(1.0)}},
)


def at(moment: str) -> float:
    return datetime.fromisoformat(moment).timestamp()


def row(day: str, model: str, source: str = 'mac_claude', **counts: object) -> dict:
    return {'day': day, 'source': source, 'model': model, **counts}


def reply(key: str, model: str, usage: dict) -> dict:
    return {'type': 'assistant', 'timestamp': LATE_EVENING, 'requestId': key,
            'message': {'id': key, 'model': model, 'usage': usage}}


def token_count(total: int, last: dict) -> dict:
    info = {'total_token_usage': {'total_tokens': total}, 'last_token_usage': last}
    return {'type': 'event_msg', 'timestamp': f'2026-12-20T10:00:{total:02}Z',
            'payload': {'type': 'token_count', 'info': info}}


def write_lines(path: Path, entries: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(entry) + '\n' for entry in entries))


def write_transcripts(folder: Path) -> tuple[Path, Path, Path]:
    claude, codex, openrouter = folder / 'claude', folder / 'codex', folder / 'openrouter'
    advisor = {'type': 'advisor_message', 'model': 'claude-opus-5-6', 'input_tokens': 70, 'output_tokens': 7}
    written = {'input_tokens': 10, 'cache_creation_input_tokens': 30,
               'cache_creation': {'ephemeral_1h_input_tokens': 20},
               'iterations': [{'type': 'message', 'model': 'claude-sonnet-5-6', 'input_tokens': 10}, advisor]}
    first = reply('a', 'claude-sonnet-5-6', {**written, 'output_tokens': 1})
    last = reply('a', 'claude-sonnet-5-6', {**written, 'output_tokens': 5})
    long_prompt = reply('b', 'claude-haiku-5-5', {'input_tokens': 1, 'cache_read_input_tokens': 100_000})
    write_lines(claude / 'one' / 'a.jsonl', [first, last])
    write_lines(claude / 'two' / 'b.jsonl', [last, long_prompt])
    turn = {'type': 'turn_context', 'payload': {'model': 'gpt-6-luna'}}
    once = token_count(1, {'input_tokens': 100, 'cached_input_tokens': 40, 'output_tokens': 9})
    again = {**once, 'timestamp': '2026-12-20T10:00:30Z'}
    events = [turn, once, again, token_count(2, {'input_tokens': 5, 'output_tokens': 1})]
    write_lines(codex / 'sessions' / 'x.jsonl', events)
    write_lines(codex / 'archived_sessions' / 'x.jsonl', events)
    write_lines(openrouter / 'run' / 'cost.jsonl', [
        {'t': datetime(2026, 12, 20, 12, tzinfo=UTC).timestamp(), 'model': 'moonshot/kimi',
         'usage': {'input_tokens': 50, 'output_tokens': 3, 'cost': 0.25}},
    ])
    return claude, codex, openrouter


def write_agents(folder: Path) -> tuple[Path, Path, Path]:
    claude = folder / 'claude'
    waiting = reply('m', 'claude-sonnet-5-6', SONNET_WAIT)
    waiting['message']['content'] = [{'type': 'tool_use', 'name': 'Bash', 'input': {'command': 'sleep 30'}}]
    write_lines(claude / 'one' / 'main.jsonl', [waiting])
    reviews = (('a', 'Review ABC-1 and BENCH-2', 'Changes required: it fails.'),
               ('b', 'Verify ABC-1', 'No blocking issues. Approved.'))
    for name, description, said in reviews:
        answer = reply(name, 'claude-haiku-5-5', {'input_tokens': 10_000})
        answer['message'] |= {'role': 'assistant', 'content': [{'type': 'text', 'text': said}]}
        transcript = claude / 'one' / 'main' / 'subagents' / f'agent-{name}.jsonl'
        write_lines(transcript, [answer])
        transcript.with_name(f'agent-{name}.meta.json').write_text(json.dumps({'description': description}))
        with transcript.open('a') as lines:
            lines.write('["usage"]\n')
    broken = claude / 'one' / 'main' / 'subagents'
    for name, meta in (('half', '{"description": "Review'), ('list', '["Review"]'), ('number', '{"description": 5}')):
        (broken / f'agent-{name}.jsonl').write_text('')
        (broken / f'agent-{name}.meta.json').write_text(meta)
    undated = reply('u', 'claude-haiku-5-5', {'input_tokens': 1}) | {'timestamp': 'soon'}
    with (claude / 'one' / 'main.jsonl').open('a') as lines:
        lines.write(f'{json.dumps(undated)}\n{{"usage": \n{{"usage": 1')
    return claude, folder / 'codex', folder / 'openrouter'


def workbench_call(minute: int, name: str, given: dict, result: dict, *, refused: bool = False) -> list[dict]:
    stamp, key = f'2026-12-20T10:{minute:02}:00Z', f'{name}-{minute}'
    use = {'type': 'tool_use', 'id': key, 'name': f'mcp__workbench__{name}', 'input': given}
    answer = {'type': 'tool_result', 'tool_use_id': key, 'content': [{'type': 'text', 'text': json.dumps(result)}],
              'is_error': refused}
    return [{'timestamp': stamp, 'message': {'content': [use]}}, {'timestamp': stamp, 'message': {'content': [answer]}}]


def said(minute: int, key: str, day: int = 20) -> dict:
    spoken = reply(key, 'claude-sonnet-5-6', IN_AND_OUT)
    return spoken | {'timestamp': f'2026-12-{day}T10:{minute:02}:00Z'}


def write_claims(folder: Path) -> Path:
    def claim(minute: int, ticket: str, *, refused: bool = False) -> list[dict]:
        answer = {'id': ticket, 'claim_token': 't'}
        return workbench_call(minute, 'claim', {'id': ticket}, answer, refused=refused)

    write_lines(folder / 'one' / 'main.jsonl', [
        *claim(1, 'ABC-9', refused=True), said(2, 'before'), *claim(3, 'ABC-1'), said(4, 'held'),
        *claim(5, 'ABC-2'), said(6, 'both'), *workbench_call(9, 'complete', {'id': 'ABC-1'}, {}),
        said(20, 'silent', 21),
    ])
    write_lines(folder / 'one' / 'main' / 'subagents' / 'agent-a.jsonl', [said(7, 'child')])
    write_lines(folder / 'two' / 'open.jsonl', [said(1, 'today', 27), said(4, 'held')])
    return folder
