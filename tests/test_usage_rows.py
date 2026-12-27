import json
import sqlite3
import tempfile
import time
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from test_http import QuietHandler, Socket

from workbench.auth import AuthStore
from workbench.errors import Problem
from workbench.routes import RouteContext, handle
from workbench.store import Store

NOW = time.time()


def ago(**delta: float) -> str:
    return (datetime.fromtimestamp(NOW, UTC) - timedelta(**delta)).isoformat(timespec='milliseconds')


def usage(**changes: object) -> dict:
    row = {
        'idempotency_key': 'sess-1:BENCH-237',
        'session_id': 'sess-1', 'task_id': 'BENCH-237', 'source': 'coordinator', 'machine': 'jonas',
        'model': 'claude-opus-5-5,claude-haiku-5-5',
        'input_tokens': 1200,
        'output_tokens': 340,
        'cache_read_input_tokens': 9000,
        'cache_creation_input_tokens': 800,
        'estimated_cost_usd': 0.42,
        'recorded_at': ago(minutes=2),
    }
    row.update(changes)
    return row


class UsageRowsBench237(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'workbench.db'
        self.store = Store(self.path)

    def tearDown(self) -> None:
        self.directory.cleanup()

    def post(self, row: dict, actor: str = 'bullpen') -> tuple[int, dict]:
        return self.store.record_usage_row(row, actor, now=NOW)

    def read(self, actor: str = 'kevin', human_session: bool = True, **query: str) -> dict:
        context = RouteContext(
            store=self.store, actor=actor, query=query, read_body=lambda maximum=None: {}, has_body=lambda: False,
            authenticated=True, human_session=human_session,
        )
        return handle('GET', ['api', 'usage-rows'], context).data

    def http(self, method: str, body: dict | None, token: str = '') -> tuple[int, dict]:
        headers = {'Host': 'localhost', 'Connection': 'close', 'X-Agent': 'bullpen'}
        if token:
            headers['Authorization'] = f'Bearer {token}'
        raw = json.dumps(body).encode() if body is not None else b''
        if raw:
            headers['Content-Length'] = str(len(raw))
        head = f'{method} /api/usage-rows HTTP/1.0\r\n' + ''.join(f'{k}: {v}\r\n' for k, v in headers.items())
        socket = Socket((head + '\r\n').encode() + raw)
        QuietHandler(socket, ('127.0.0.1', 1234), SimpleNamespace(store=self.store))
        status_line, content = bytes(socket.output).split(b'\r\n\r\n', 1)
        return int(status_line.split()[1]), json.loads(content)

    def test_bench_237_only_an_agent_token_writes_and_reads_are_scoped(self) -> None:
        self.assertEqual(self.http('POST', usage())[0], 401)
        self.assertEqual(self.http('GET', None)[0], 401)
        token = AuthStore(self.store).mint_token({'agent': 'bullpen'}, 'kevin')['token']
        fresh = usage(prompt='SECRET PROMPT', api_key='sk-SECRET')
        status, stored = self.http('POST', fresh, token)
        self.assertEqual((status, stored['reporter']), (201, 'bullpen'))
        self.assertEqual(self.http('POST', usage(recorded_at=stored['recorded_at']), token)[0], 409)
        self.assertEqual(self.http('GET', None, token)[1]['items'][0]['idempotency_key'], 'sess-1:BENCH-237')
        self.post(usage(idempotency_key='other:BENCH-1', session_id='other', task_id='BENCH-1'), actor='leon')
        self.assertEqual(len(self.read(actor='leon', human_session=False, days='30')['items']), 1)
        with sqlite3.connect(self.path) as db:
            dump = '\n'.join(db.iterdump())
        self.assertNotIn('SECRET', dump)

    def test_bench_237_unknowns_stay_unknown_and_retries_and_unattributed_work_count(self) -> None:
        self.post(usage())
        self.post(usage(idempotency_key='sess-2:BENCH-237', session_id='sess-2', output_tokens=None,
                        estimated_cost_usd=None, quality_flags=['partial', 'estimated_output']))
        self.post(usage(idempotency_key='sess-3:unattributed:turn-9', session_id='sess-3', task_id=None,
                        source='leon_chat', machine=None, model='', cache_read_input_tokens=None))
        self.post(usage(idempotency_key='sess-old:BENCH-9', session_id='sess-old', task_id='BENCH-9',
                        recorded_at=ago(days=25)))
        tickets = {row['ticket']: row for row in self.read(days='7')['tickets']}
        self.assertEqual(set(tickets), {'BENCH-237', 'unattributed'})
        retried = tickets['BENCH-237']
        self.assertEqual((retried['rows'], retried['sessions'], retried['output_tokens'],
                          retried['output_tokens_unknown'], retried['estimated_cost_usd_unknown'],
                          retried['flagged_rows']), (2, 2, 340, 1, 1, 1))
        unattributed = tickets['unattributed']
        self.assertEqual((unattributed['cache_read_input_tokens'], unattributed['cache_read_input_tokens_unknown']),
                         (None, 1))
        late = self.read(days='30', idempotency_key='sess-old:BENCH-9')['items']
        self.assertEqual(late[0]['recorded_at'], ago(days=25).replace('+00:00', 'Z'))
        [partial] = self.read(idempotency_key='sess-2:BENCH-237')['items']
        self.assertEqual(partial['quality_flags'], ['estimated_output', 'partial'])
        self.assertIsNone(self.read(idempotency_key='sess-3:unattributed:turn-9')['items'][0]['model'])

    def test_bench_237_replays_are_409_and_a_later_post_only_fills_unknowns(self) -> None:
        self.post(usage(output_tokens=None, estimated_cost_usd=None))
        cases = [
            ('replay', usage(output_tokens=None, estimated_cost_usd=None), 'usage_row_duplicate'),
            ('less detail', usage(input_tokens=None, output_tokens=None, estimated_cost_usd=None),
             'usage_row_duplicate'),
            ('conflict', usage(input_tokens=1, output_tokens=5), 'usage_row_conflict'),
        ]
        for name, row, code in cases:
            with self.subTest(name), self.assertRaises(Problem) as refused:
                self.post(row)
            self.assertEqual((refused.exception.status, refused.exception.code), (409, code))
        status, filled = self.post(usage())
        self.assertEqual((status, filled['reconciled']), (200, ['estimated_cost_usd', 'output_tokens']))
        [stored] = self.read()['items']
        self.assertEqual((stored['input_tokens'], stored['output_tokens'], stored['estimated_cost_usd']),
                         (1200, 340, 0.42))
        self.assertEqual(self.read(actor='bullpen', human_session=False)['tickets'][0]['rows'], 1)

    def test_bench_279_a_rerun_with_a_result_replaces_the_interrupted_row(self) -> None:
        interrupted = usage(input_tokens=900, output_tokens=None, estimated_cost_usd=None,
                            quality_flags=['interrupted'])
        self.post(interrupted)
        still_interrupted = [
            ('same report', interrupted, 'usage_row_duplicate'),
            ('more streamed input', {**interrupted, 'input_tokens': 1000}, 'usage_row_conflict'),
            ('no result line', {**interrupted, 'input_tokens': 1000, 'quality_flags': None}, 'usage_row_conflict'),
        ]
        for name, row, code in still_interrupted:
            with self.subTest(name), self.assertRaises(Problem) as refused:
                self.post(row)
            self.assertEqual((refused.exception.status, refused.exception.code), (409, code))
        status, measured = self.post(usage())
        self.assertEqual(status, 200)
        [stored] = self.read()['items']
        self.assertEqual((stored['input_tokens'], stored['output_tokens'], stored['estimated_cost_usd'],
                          stored['quality_flags']), (1200, 340, 0.42, None))
        self.assertEqual(measured['input_tokens'], 1200)

    def test_bench_237_malformed_rows_are_refused(self) -> None:
        bad = [
            (usage(idempotency_key='sess-9:BENCH-237'), 400),
            (usage(idempotency_key='sess-1:BENCH-1'), 400),
            (usage(session_id=''), 400),
            (usage(task_id=None), 400),
            (usage(source='Coordinator!'), 400),
            (usage(input_tokens=-1), 400),
            (usage(output_tokens=True), 400),
            (usage(cache_read_input_tokens=1.5), 400),
            (usage(estimated_cost_usd='0.4'), 400),
            (usage(quality_flags='partial'), 400),
            (usage(recorded_at='yesterday'), 400),
            (usage(recorded_at=ago(hours=1)[:-6]), 400),
            (usage(recorded_at=ago(days=-1)), 400),
            (usage(attempt=-1), 400),
            (usage(model_usage={'claude-haiku-5-5': {'input_tokens': '1'}}), 400),
            (usage(agent='leon'), 403),
        ]
        for row, status in bad:
            with self.subTest(row=row), self.assertRaises(Problem) as refused:
                self.post(row)
            self.assertEqual(refused.exception.status, status)
        self.assertEqual(self.read()['items'], [])

    def test_bench_237_migration_adds_usage_rows_to_an_existing_database(self) -> None:
        with sqlite3.connect(self.path) as db:
            db.execute('DROP TABLE usage_rows')
        self.store = Store(self.path)
        self.assertEqual(self.post(usage())[0], 201)

    def test_bullpen_219_run_and_model_detail_migrate_in_and_fill_a_row_an_old_sender_wrote(self) -> None:
        with sqlite3.connect(self.path) as db:
            for column in ('run_id', 'attempt', 'model_usage'):
                db.execute(f'ALTER TABLE usage_rows DROP COLUMN {column}')
        self.store = Store(self.path)
        self.assertEqual(self.post(usage())[0], 201)
        counts = {'input_tokens': 1200, 'output_tokens': None, 'cache_read_input_tokens': 9000,
                  'cache_creation_input_tokens': 800}
        detail = {'run_id': 'run-1', 'attempt': 2, 'model_usage': {'claude-opus-5-5': counts}}
        status, filled = self.post(usage(**detail))
        self.assertEqual((status, filled['reconciled']), (200, ['attempt', 'model_usage', 'run_id']))
        [stored] = self.read()['items']
        self.assertEqual({name: stored[name] for name in detail}, detail)


if __name__ == '__main__':
    unittest.main()
