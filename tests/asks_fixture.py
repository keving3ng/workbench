import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

NOW = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
STEPS = (
    {'owner': 'user', 'action': 'pick a colour'},
    {'owner': 'user', 'action': 'approve the release'},
    {'owner': 'user', 'action': 'run this command'},
    {'owner': 'user', 'action': 'mark this ticket done'},
    {'owner': 'user', 'action': 'plug it in', 'kind': 'hands_on'},
    {'owner': 'user', 'action': 'answer when Leon asks'},
    {'owner': 'agent', 'action': 'wait for the build'},
)
BROKEN_ASKS = (
    None, [], {}, ['decision'], [{'category': 'decision'}], [{'category': 'odd', 'tickets': []}],
    [{'category': 'decision', 'tickets': None}], [{'category': 'decision', 'tickets': ['some private words']}],
    [{'category': 'decision', 'tickets': [], 'text': 'private'}],
)
PROMPT = 'Emitted tool permission request {} for {} in session x'
CLICK = 'Received permission response for {}: once (tool: Bash)'
WITHDRAWN = 'Permission request {} for Bash aborted'


def local_time(text: str) -> str:
    at = datetime.strptime(f'2026-12-{text} +0000', '%Y-%m-%d %H:%M:%S %z')
    return at.astimezone().strftime('%Y-%m-%d %H:%M:%S')


def stamp(day: int, hour: int = 10) -> float:
    return datetime(2026, 12, day, hour, tzinfo=timezone.utc).timestamp()


def blocked(resolution: dict) -> dict:
    blocker = {'cause': 'user_input', 'reason': 'waiting', 'resolution': resolution}
    return {'status': 'blocked', 'blocker': blocker}


def ask(category: str, *tickets: str) -> dict:
    return {'category': category, 'tickets': list(tickets)}


def raw_row(source: str, day: int, asks: list[dict] | None) -> dict:
    return {'metric': f'asks_raw_{source}', 'day': f'2026-12-{day}', 'value': None if asks is None else len(asks),
            'detail': {'asks': asks or []}}


def store_broken_row(db: sqlite3.Connection, metric: str, day: str) -> None:
    db.execute('INSERT INTO okr_samples(metric,sampled_at,day,value,detail,recorded_at) VALUES(?,?,?,1,?,?)',
               (metric, f'{day}T00:00:00Z', day, '{"asks": [{"category": "decision"}]}', NOW.timestamp()))


def message(day: int, key: str, text: str) -> str:
    block = {'type': 'tool_use', 'id': key, 'name': 'mcp__hearthbot__post_message', 'input': {'text': text}}
    return json.dumps({'timestamp': f'2026-12-{day}T10:00:00Z', 'message': {'content': [block]}})


def arrived(day: int, text: str) -> str:
    return json.dumps({'type': 'queue-operation', 'operation': 'enqueue', 'timestamp': f'2026-12-{day}T10:05:00Z',
                       'content': f'<relay from="coordinator">{text}</relay>'})


def write_mac_files(folder: Path) -> tuple[Path, Path]:
    transcripts, logs = folder / 'projects', folder / 'logs'
    (transcripts / 'one').mkdir(parents=True)
    logs.mkdir()
    (transcripts / 'one' / 'a.jsonl').write_text('\n'.join((
        message(19, 'i', 'Done.'),
        message(20, 'a', 'The graph is live. See https://x.test/?a=should-i'),
        message(20, 'h', 'Want me to file these two tickets?'),
        arrived(20, '<note>Yes, file them.</note>'),
        message(20, 'b', 'It passed. Can I release APP-7 tonight, with the new colours and layout?'),
        message(20, 'b', 'It passed. Can I release APP-7 tonight, with the new colours and layout?'),
        arrived(20, '<cited id="1" author="user">yes</cited><note>Go.</note>'),
        message(22, 'j', 'May I close the four old tickets?'),
        arrived(22, "<note>I'll bring that to Kevin as one question.</note>"),
        message(21, 'c', 'Can I release APP-7 tonight, with the new colours and layout?'),
        message(21, 'd', 'Please run this:\n```bash\nmake it\n```'),
        message(21, 'e', 'Which one do you want, the red or the blue?'),
        message(21, 'f', 'Should the coordinator look at it?'), message(21, 'g', 'Should I stop?')[:-9])))
    clicked, waited, brief, question = (f'{number}' * 8 + '-0000-0000-0000-000000000000' for number in range(1, 5))
    lines = (
        ('19 12:00:00', 'started'),
        ('21 12:00:00', PROMPT.format(clicked, 'Bash')), ('21 12:00:02', CLICK.format(clicked)),
        ('21 12:01:00', PROMPT.format(waited, 'Bash')), ('21 12:02:00', WITHDRAWN.format(waited)),
        ('21 12:03:00', PROMPT.format(brief, 'Bash')), ('21 12:03:02', WITHDRAWN.format(brief)),
        ('21 12:04:00', PROMPT.format(question, 'AskUserQuestion')), ('21 12:04:09', CLICK.format(question)))
    (logs / 'main.log').write_text('\n'.join(f'{local_time(at)} [info] {text}' for at, text in lines))
    return transcripts, logs
