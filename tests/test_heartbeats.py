import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from workbench.auth import AuthStore
from workbench.server import Handler, WorkbenchServer
from workbench.store import Problem, Store

ROOT = Path(__file__).resolve().parents[1]
GRACE = 300
DAY = 86400


def utc(text: str) -> float:
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp()


class QuietHandler(Handler):
    def log_message(self, *_args: object) -> None:
        return


SENT: list[dict] = []


class FakeTelegram(BaseHTTPRequestHandler):

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers['Content-Length']))
        SENT.append({'path': self.path, **dict(urllib.parse.parse_qsl(body.decode()))})
        reply = b'{"ok": true}'
        self.send_response(200)
        self.send_header('Content-Length', str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)

    def log_message(self, *_args: object) -> None:
        return


PUSHED: list[dict] = []


class FakePush(BaseHTTPRequestHandler):

    def do_POST(self) -> None:
        PUSHED.append({'path': self.path, 'title': self.headers['Title'],
                       'text': self.rfile.read(int(self.headers['Content-Length'])).decode()})
        self.send_response(200)
        self.send_header('Content-Length', '0')
        self.end_headers()

    def log_message(self, *_args: object) -> None:
        return


class HeartbeatBench172(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.store = Store(self.root / 'db.sqlite')
        self.store.save_project({'id': 'ops', 'name': 'Ops'}, 'human')

    def schedule(self, title: str, recurrence: dict, **extra: object) -> dict:
        return self.store.create_schedule({'project_id': 'ops', 'title': title, 'recurrence': recurrence, **extra},
                                          'human')

    def test_bench_172_ask_window_keeps_toronto_wall_clock_across_dst(self) -> None:
        window = {'kind': 'daily', 'time': '09:00', 'timezone': 'America/Toronto'}
        ask = self.schedule('Ask window', window, now=utc('2027-03-13T05:00:00'))
        self.assertEqual(ask['recurrence']['timezone'], 'America/Toronto')
        runs = [ask['next_run_at']]
        for _ in range(2):
            self.store.tick_schedules(now=runs[-1])
            runs.append(self.store.get_schedule(ask['id'])['next_run_at'])
        self.assertEqual(runs, [utc('2027-03-13T14:00:00'), utc('2027-03-14T13:00:00'), utc('2027-03-15T13:00:00')])
        digest = self.schedule('Digest', {'kind': 'cron', 'cron': '30 8 * * 1-5', 'timezone': 'America/Toronto'},
                               now=utc('2027-11-05T20:00:00'))
        self.assertEqual(digest['next_run_at'], utc('2027-11-08T13:30:00'))
        for zone in ('Mars/Olympus', '../etc', 5):
            with self.subTest(zone=zone), self.assertRaises(Problem):
                self.schedule('Bad zone', {**window, 'timezone': zone})

    def test_bench_172_each_run_writes_a_heartbeat_and_a_missed_window_is_late(self) -> None:
        now = utc('2027-01-04T12:00:00')
        digest = self.schedule('Digest', {'kind': 'daily', 'time': '08:00', 'timezone': 'America/Toronto'}, now=now)
        self.schedule('Paused', {'kind': 'interval', 'hours': 1}, enabled=False, now=now)
        self.store.tick_schedules(now=digest['next_run_at'])
        due = self.store.get_schedule(digest['id'])['next_run_at']
        on_time = self.store.heartbeats(GRACE, now=due + GRACE)
        self.assertEqual([item['name'] for item in on_time['items']], ['schedule:OPS-S1'])
        self.assertEqual(on_time['items'][0]['beat_at'], digest['next_run_at'])
        self.assertEqual(on_time['late'], [])
        self.assertEqual(self.store.heartbeats(GRACE, now=due + GRACE + 1)['late'], ['schedule:OPS-S1'])
        self.store.record_heartbeat({'name': 'telegram-digest', 'every_seconds': DAY, 'detail': 'sent'}, 'bullpen',
                                    now=now)
        names = self.store.heartbeats(GRACE, now=now + DAY + GRACE + 1)['late']
        self.assertIn('telegram-digest', names)
        for bad in ({'name': 'x'}, {'name': 'schedule:OPS-S1', 'every_seconds': 60},
                    {'name': 'x', 'next_due_at': now - 1}, {'name': 'a b', 'every_seconds': 60}):
            with self.subTest(bad=bad), self.assertRaises(Problem):
                self.store.record_heartbeat(bad, 'bullpen', now=now)
        with sqlite3.connect(self.root / 'db.sqlite') as db:
            db.execute('DROP TABLE heartbeats')
        migrated = Store(self.root / 'db.sqlite')
        self.assertEqual(migrated.heartbeats(GRACE, now=due + GRACE + 1)['late'], ['schedule:OPS-S1'])

    def serve(self, handler: type, store: Store | None = None) -> ThreadingHTTPServer:
        server = (WorkbenchServer if store else ThreadingHTTPServer)(('127.0.0.1', 0), handler)
        server.store = store
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def check(self, port: int, telegram: ThreadingHTTPServer, *extra: str) -> int:
        command = [sys.executable, str(ROOT / 'scripts/heartbeat_check.py'), '--url', f'http://127.0.0.1:{port}',
                   '--token-file', str(self.root / 'token'), '--telegram-token-file', str(self.root / 'bot'),
                   '--chat-id', '42', '--state-file', str(self.root / 'state.json'),
                   '--telegram-api', f'http://127.0.0.1:{telegram.server_address[1]}', *extra]
        return subprocess.run(command, capture_output=True, check=False, timeout=60).returncode

    def mint_check_token(self) -> None:
        minted = AuthStore(self.store).mint_token({'agent': 'heartbeat-check', 'capabilities': ['heartbeat_check']},
                                                  'kevin')
        (self.root / 'token').write_text(minted['token'])
        (self.root / 'bot').write_text('123:abc')

    def test_bench_172_outside_check_messages_telegram_when_the_digest_job_stops(self) -> None:
        self.mint_check_token()
        self.schedule('Morning digest', {'kind': 'daily', 'time': '08:00', 'timezone': 'America/Toronto'},
                      next_run_at=time.time() - GRACE - 60)
        SENT.clear()
        telegram = self.serve(FakeTelegram)
        workbench = self.serve(QuietHandler, self.store)
        port = workbench.server_address[1]
        self.assertEqual(self.check(port, telegram), 2)
        self.assertEqual(len(SENT), 1)
        self.assertEqual(SENT[0]['path'], '/bot123:abc/sendMessage')
        self.assertEqual(SENT[0]['chat_id'], '42')
        self.assertIn('Morning digest', SENT[0]['text'])
        self.assertEqual(self.check(port, telegram), 2)
        self.assertEqual(len(SENT), 1)
        workbench.shutdown()
        workbench.server_close()
        self.assertEqual(self.check(port, telegram), 2)
        self.assertIn('did not answer', SENT[1]['text'])
        self.store.tick_schedules()
        self.assertEqual(self.check(self.serve(QuietHandler, self.store).server_address[1], telegram), 0)
        self.assertIn('recovered', SENT[2]['text'])
        self.assertEqual(len(SENT), 3)


    def test_bench_180_skipped_ask_window_alerts_outside_telegram(self) -> None:
        self.mint_check_token()
        (self.root / 'push-url').write_text(f'http://127.0.0.1:{self.serve(FakePush).server_address[1]}/asks-topic')
        window = self.schedule('Ask window', {'kind': 'daily', 'time': '09:00', 'timezone': 'America/Toronto'},
                               next_run_at=time.time() - GRACE - 60)
        unreachable_telegram = self.serve(FakeTelegram)
        unreachable_telegram.shutdown()
        unreachable_telegram.server_close()
        port = self.serve(QuietHandler, self.store).server_address[1]
        PUSHED.clear()
        push = ('--push-url-file', str(self.root / 'push-url'))
        self.assertEqual(self.check(port, unreachable_telegram, *push), 1)
        self.assertEqual(len(PUSHED), 1)
        self.assertEqual(PUSHED[0]['path'], '/asks-topic')
        self.assertIn('Ask window', PUSHED[0]['text'])
        self.assertIn('did not happen', PUSHED[0]['text'])
        self.assertEqual(self.check(port, unreachable_telegram, *push), 1)
        self.assertEqual(len(PUSHED), 1)
        ran_at = time.time()
        self.store.tick_schedules(now=ran_at)
        beat = self.store.heartbeats(GRACE)['items'][0]
        self.assertEqual((beat['name'], beat['beat_at'], beat['late']), ('schedule:' + window['id'], ran_at, False))
        self.assertEqual(self.check(port, unreachable_telegram, *push), 0)
        self.assertIn('recovered', PUSHED[1]['text'])
        self.assertEqual(len(PUSHED), 2)


if __name__ == '__main__':
    unittest.main()
