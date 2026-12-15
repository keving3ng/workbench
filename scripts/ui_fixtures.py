#!/usr/bin/env python3
"""BENCH-107: write the API payloads the web UI renders, produced by the real HTTP handlers.

A temp Store is seeded with a fixed clock and fixed ids, then each endpoint is called through the
same in-memory socket stub the HTTP tests use. The JSON lands in tests/fixtures/api/. Node tests
render those payloads, so a field the API does not send fails a test instead of a browser.

Regenerate:  python3 scripts/ui_fixtures.py        Check only:  python3 scripts/ui_fixtures.py --check
"""
import io
import itertools
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workbench.server import Handler  # noqa: E402
from workbench.store import Store  # noqa: E402

# BENCH-145: a ticket waits in review only with a reason; these park it there for a decision.
DECIDE = {'review_reason': 'decision', 'reason': 'Merge it?'}

HTTP_OK = 200

FIXTURE_DIRECTORY = ROOT / 'tests' / 'fixtures' / 'api'
REGENERATE_COMMAND = 'python3 scripts/ui_fixtures.py'
CLOCK_START = 1_800_000_000.0
ENDPOINTS = {
    'reviews.json': '/api/reviews',
    'tasks.json': '/api/tasks?limit=100',
    'task.json': '/api/tasks/APP-1?events=full',  # the web ticket page reads full events (BENCH-154)
    'projects.json': '/api/projects',
    'audit.json': '/api/audit?limit=50',
    'stats.json': '/api/stats',
}


class Socket:
    def __init__(self, request: bytes):
        self.input = io.BytesIO(request)
        self.output = bytearray()

    def makefile(self, *args) -> io.BytesIO:
        return self.input

    def sendall(self, data: bytes) -> None:
        self.output.extend(data)


class QuietHandler(Handler):
    def log_message(self, *args) -> None:
        pass


def get_json(server: SimpleNamespace, path: str) -> object:
    request = f'GET {path} HTTP/1.0\r\nHost: localhost\r\nConnection: close\r\nX-Agent: fixture-reader\r\n\r\n'.encode()
    socket = Socket(request)
    QuietHandler(socket, ('127.0.0.1', 1234), server)
    head, content = bytes(socket.output).split(b'\r\n\r\n', 1)
    status = int(head.split()[1])
    if status != HTTP_OK:
        raise RuntimeError(f'GET {path} returned {status}: {content[:200]!r}')
    return json.loads(content)


def seed(store: Store) -> None:
    """A project with a task awaiting review, a proposal with a submitted document and a draft, and a blocked parent."""
    store.save_project(
        {'id': 'app', 'name': 'App', 'repo_url': 'https://github.com/acme/app', 'locations': {'mac': '/code/app'}},
        'human',
    )
    first = store.create_task(
        {
            'project_id': 'app',
            'title': 'Ship the feature',
            'description': 'Build it.',
            'acceptance': 'It works.',
            'status': 'ready',
        },
        'human',
    )
    claim = store.claim({}, 'agent-one', first['id'])
    store.update_task(
        first['id'],
        {'version': claim['version'], 'status': 'review', **DECIDE, 'result': 'Done in abc1234.'},
        'agent-one',
        claim['claim_token'],
    )
    proposal = store.create_task(
        {'project_id': 'app', 'title': 'Plan the work', 'status': 'ready', 'work_type': 'planned'}, 'human'
    )
    claim = store.claim({}, 'agent-two', proposal['id'])
    token = claim['claim_token']
    document = store.save_document(
        {'task_id': proposal['id'], 'kind': 'proposal', 'title': 'The plan', 'content': 'Step one.\n\nStep two.'},
        'agent-two',
        token=token,
    )
    store.save_document(
        {'task_id': proposal['id'], 'kind': 'memory', 'title': 'A lesson', 'content': 'Remember this.'},
        'agent-two',
        token=token,
    )
    store.review_document(
        document['id'],
        {'version': document['version'], 'revision': document['revision'], 'action': 'submit'},
        'agent-two',
        token,
    )
    parent = store.create_task({'project_id': 'app', 'title': 'Parent with open work', 'status': 'ready'}, 'human')
    claim = store.claim({}, 'agent-one', parent['id'])
    store.update_task(
        parent['id'],
        {'version': claim['version'], 'status': 'review', **DECIDE, 'result': 'Parent done.'},
        'agent-one',
        claim['claim_token'],
    )
    store.create_task(
        {'project_id': 'app', 'title': 'Open child', 'status': 'ready', 'parent_id': parent['id']}, 'human'
    )
    store.create_task({'project_id': 'app', 'title': 'Not started', 'status': 'ready', 'priority': 1}, 'human')


def generate() -> dict[str, str]:
    """Fixture file name -> JSON text, from a fixed clock and fixed random ids."""
    clock = itertools.count()
    counter = itertools.count(1)
    with tempfile.TemporaryDirectory() as directory:
        with patch('time.time', side_effect=lambda: CLOCK_START + next(clock) * 0.001), \
                patch('secrets.token_hex', side_effect=lambda size=8: f'{next(counter):0{2 * size}X}'), \
                patch('secrets.token_urlsafe', side_effect=lambda size=32: f'token-{next(counter)}'):
            store = Store(Path(directory) / 'fixtures.db')
            seed(store)
            server = SimpleNamespace(store=store)
            return {
                name: json.dumps(get_json(server, path), indent=2, sort_keys=True) + '\n'
                for name, path in ENDPOINTS.items()
            }


def stale_fixtures() -> list[str]:
    """Names of fixture files that differ from what the API produces now."""
    expected = generate()
    stale = []
    for name, text in expected.items():
        path = FIXTURE_DIRECTORY / name
        if not path.exists() or path.read_text() != text:
            stale.append(name)
    return stale


def main() -> int:
    if '--check' in sys.argv:
        stale = stale_fixtures()
        if stale:
            print(f'Stale UI fixtures: {", ".join(stale)}. Regenerate with: {REGENERATE_COMMAND}')
            return 1
        print('UI fixtures are current.')
        return 0
    FIXTURE_DIRECTORY.mkdir(parents=True, exist_ok=True)
    for name, text in generate().items():
        (FIXTURE_DIRECTORY / name).write_text(text)
        print(f'wrote tests/fixtures/api/{name}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
