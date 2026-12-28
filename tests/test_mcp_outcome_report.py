import io
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from workbench import mcp
from workbench.client import request
from workbench.errors import Problem
from workbench.outcome_reports import OutcomeReporter
from workbench.store import Store
from workbench.tool_arguments import ServerSchemaProbe

START = [{'id': 1, 'method': 'initialize'}, {'method': 'notifications/initialized'}]
UNREACHABLE = {'WORKBENCH_URL': 'http://127.0.0.1:1', 'WORKBENCH_DB': ''}


class DroppedOutcomesBench334(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.database = self.folder / 'workbench.db'
        self.store = Store(self.database)
        environment = patch.dict(os.environ, {'WORKBENCH_DB': str(self.database), 'WORKBENCH_AGENT': 'agent-a',
                                              'WORKBENCH_CLAIM_CACHE': str(self.folder / 'claims.json')})
        environment.start()
        self.addCleanup(environment.stop)

    def run_adapter(self, *tools: str) -> None:
        calls = [{'id': 2, 'method': 'tools/call', 'params': {'name': tool}} for tool in tools]
        stdin = io.StringIO('\n'.join(json.dumps({'jsonrpc': '2.0', **m}) for m in START + calls))
        with patch('sys.stdin', stdin), redirect_stdout(io.StringIO()), \
                patch.object(mcp, 'SCHEMA_PROBE', ServerSchemaProbe(lambda: {})):
            mcp.main()

    def counts(self) -> list[tuple]:
        rows = self.store.read_okr_history('mcp_call_success_pct')
        return [(row['day'], row['value'], row['detail']['ok'], row['detail']['error']) for row in rows]

    def test_bench_334_385_reports_wait_out_an_outage_and_never_hold_the_next_call(self) -> None:
        with patch.dict(os.environ, UNREACHABLE), self.assertLogs('workbench.mcp') as logs, \
                patch('workbench.outcome_reports.time.strftime', return_value='2026-12-01'):
            self.run_adapter('projects', 'projects', 'agent_loop')
        self.assertIn('not delivered for projects (error)', logs.output[0])
        self.assertEqual(self.counts(), [])
        self.run_adapter('projects')
        self.run_adapter('projects')
        outage, today = self.counts()
        self.assertEqual((outage, today[1:]), (('2026-12-01', 33.3, 1, 2), (100.0, 2, 0)))
        both_read, reads, unheld = threading.Event(), [], []

        def held_report(method: str, path: str, *args: object, **options: object) -> object:
            if method == 'POST':
                unheld.append(both_read.wait(5))
            else:
                reads.append(path)
                if reads[1:]:
                    both_read.set()
            return request(method, path, *args, **options)
        with patch.object(mcp, 'request', held_report):
            self.run_adapter('projects', 'projects')
        self.assertEqual(unheld, [True, True])

    def test_bench_334_a_lost_reply_does_not_count_a_call_twice(self) -> None:
        def lost_reply(*args: object, **options: object) -> object:
            request(*args, **options)
            raise TimeoutError('timed out')
        path = self.folder / 'dropped'
        with self.assertLogs('workbench.mcp'):
            for _ in range(3):
                OutcomeReporter(path, lost_reply).report('tasks', 'ok')
        OutcomeReporter(path, request).report('\ud800', 'error')
        self.assertEqual(self.counts()[0][1:], (75.0, 3, 1))

    def test_bench_334_existing_calls_survive_the_upgrade_and_bad_reports_are_refused(self) -> None:
        with sqlite3.connect(self.database) as db:
            db.executescript('''DROP TABLE mcp_calls; CREATE TABLE mcp_calls (
                id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, tool TEXT NOT NULL,
                outcome TEXT NOT NULL, actor TEXT NOT NULL, recorded_at REAL NOT NULL, read_chars INTEGER);
                INSERT INTO mcp_calls VALUES(1,'2026-12-01','t','ok','a',1,NULL),(2,'2026-12-01','t','ok','a',1,8)''')
        self.store = Store(self.database)
        good = {'tool': 'tasks', 'outcome': 'error', 'day': '2026-12-01', 'calls': 2, 'report_id': 'r'}
        for bad in ({'calls': 0}, {'calls': True}, {'day': 'x'}, {'day': 5}, {'report_id': ''}, {'outcome': 'maybe'}):
            with self.subTest(bad=bad), self.assertRaises(Problem):
                self.store.record_mcp_call({'reports': [good, {**good, **bad}]}, 'a')
        self.assertRaises(Problem, self.store.record_mcp_call, {'reports': []}, 'a')
        self.assertEqual(self.counts(), [('2026-12-01', 100.0, 2, 0)])
        self.store.record_mcp_call({'reports': [good]}, 'a')
        self.assertEqual(self.counts(), [('2026-12-01', 50.0, 2, 2)])
