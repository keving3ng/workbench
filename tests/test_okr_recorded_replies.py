import http.client
import io
import itertools
import json
import os
import unittest
import urllib.error
from datetime import datetime, timezone
from email.message import Message
from pathlib import Path
from unittest import mock

from workbench import okr_collector

okr_github = okr_collector.load_script('okr_github.py')
RECORDED = (Path(__file__).parent / 'fixtures/okr_github_replies.json').read_text()
ANNOTATIONS = '/annotations?'
EMPTY = {'headers': {}, 'body': {'total_count': 0, 'workflow_runs': []}}


class Reply(io.BytesIO):
    def __init__(self, recorded: dict) -> None:
        super().__init__(json.dumps(recorded['body']).encode())
        self.headers = recorded['headers']


class CutOffReply(Reply):
    def read(self, size: int | None = -1) -> bytes:
        raise http.client.IncompleteRead(super().read(10))


SECONDARY_LIMIT = 'You have exceeded a secondary rate limit. Please wait a few minutes before you try again.'


def refusal(code: int, remaining: int, message: str = 'Not Found', **extra: str) -> urllib.error.HTTPError:
    headers = Message()
    headers['x-ratelimit-remaining'] = str(remaining)
    for name, value in extra.items():
        headers[name.replace('_', '-')] = value
    body = io.BytesIO(json.dumps({'message': message}).encode())
    return urllib.error.HTTPError('https://example.invalid', code, 'refused', headers, body)


def collect(fault: Exception | Reply | None, target: str = '/matchamap/actions/runs?') -> dict:
    replies = json.loads(RECORDED.replace('{day}', datetime.now(timezone.utc).date().isoformat()))
    ran, skipped = replies['jobs1']['body']['jobs'][0], replies['jobs2']['body']['jobs'][0]
    skipped['labels'] = ['self-hosted', 'jonas']
    if target == ANNOTATIONS:
        ran.update(conclusion='failure', labels=['jonas'])
    pending = [fault] if fault else []

    def urlopen(request: object, timeout: float) -> Reply:
        url = request.full_url
        if target in url and pending:
            faulty = pending.pop()
            if isinstance(faulty, Exception):
                raise faulty
            return faulty
        for name, job in (('jobs1', ran), ('jobs2', skipped)):
            if f"/runs/{job['run_id']}/jobs" in url:
                return Reply(replies[name])
        if 'rel=next' in url:
            return Reply(replies['runs2'])
        return Reply(replies['runs1'] if '/matchamap/' in url else EMPTY)

    with mock.patch.dict(os.environ, {'GITHUB_ACTIONS_READ_TOKEN': 'token'}), \
            mock.patch.dict(okr_github.FINISHED_JOBS, clear=True), \
            mock.patch.object(okr_github.urllib.request, 'urlopen', urlopen):
        return okr_github.compute_snapshot()


class RecordedRepliesBench378(unittest.TestCase):
    def test_bench_378_recorded_replies_survive_faults_but_not_a_rate_limit(self) -> None:
        faults = {
            'none': None,
            '502': refusal(502, 4999),
            'dropped': http.client.RemoteDisconnected('closed'),
            'cut off mid-body': CutOffReply(EMPTY),
        }
        for name, fault in faults.items():
            with self.subTest(name):
                snapshot = collect(fault)
                today = snapshot['jonas_minutes_share_by_day'][-1]
                self.assertEqual((snapshot['jobs_seen'], snapshot['jonas_minutes_share_pct'],
                                  today['share_pct']), (2, 0.0, 0.0))
        self.assertIsNone(collect(refusal(403, 4999))['jonas_minutes_share_pct'])
        limits = (refusal(403, 0), refusal(403, 9, retry_after='60'), refusal(403, 9, SECONDARY_LIMIT))
        for fault, target in itertools.product(limits, ('/matchamap/actions/runs?', ANNOTATIONS)):
            with self.subTest(fault=fault.headers.items(), target=target):
                fault.fp.seek(0)
                self.assertRaises(urllib.error.HTTPError, collect, fault, target)
