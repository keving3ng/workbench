import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/proof_report.py'


def result(red_green: str, ui: str = 'n/a: no UI change') -> str:
    return '\n'.join([
        'Did it.', '## Proof', 'change: abc1234 on main, pushed to origin/main', 'slop: check PASS',
        'tests: `npm test` exit 0', f'red/green: {red_green}', f'ui: {ui}',
        'not verified: n/a: nothing outstanding',
    ])


class ProofReportTest(unittest.TestCase):
    def test_bench_163_counts_na_by_line_project_finisher_and_reason(self) -> None:
        now = time.time()
        tasks = [
            {'id': 'A-1', 'project_id': 'alpha', 'status': 'done', 'work_type': 'planned', 'completed_at': now - 60,
             'updated_by': 'bullpen-A-1', 'result': result('n/a: no new test (BENCH-12 covers it)')},
            {'id': 'A-2', 'project_id': 'alpha', 'status': 'done', 'work_type': 'planned', 'completed_at': now - 60,
             'updated_by': 'codex', 'result': result('n/a: No new `test`; docs only')},
            {'id': 'B-1', 'project_id': 'beta', 'status': 'done', 'work_type': 'planned', 'completed_at': now - 60,
             'updated_by': 'codex', 'result': result('tests/test_x.py failed before, passed after', ui='seen')},
            {'id': 'B-2', 'project_id': 'beta', 'status': 'done', 'work_type': 'planned', 'completed_at': now - 60,
             'updated_by': 'codex', 'result': 'no proof here'},
            {'id': 'OLD-1', 'project_id': 'beta', 'status': 'done', 'completed_at': now - 40 * 86400,
             'result': result('n/a: old')},
            {'id': 'OPEN-1', 'project_id': 'beta', 'status': 'ready', 'completed_at': None, 'result': None},
        ]
        with tempfile.TemporaryDirectory() as folder:
            export = Path(folder) / 'export.json'
            export.write_text(json.dumps({'tasks': tasks}))
            report = subprocess.run(
                [sys.executable, str(SCRIPT), '--days', '30', '--export', str(export)],
                capture_output=True, text=True, check=True,
            ).stdout
        expected = [
            '4 tickets finished; 1 without a `## Proof` block (B-2)',
            '| red/green | 1 | 2 | 67% |',
            '| red/green | no new test | 2 | A-1, A-2 |',
            '| red/green | reject the reason "no new test" | 2 |',
            '| ui | reword the guide | 2 |',
            '| not verified | leave it | 0 |',
            '| tests | leave it | 0 | never skipped |',
            '| live | 0 | 0 | - |',  # BENCH-163: a line no ticket answered no longer divides by zero
            '| alpha | 0 | 2 | 100% |',
            '| bullpen | 0 | 1 | 100% |',
        ]
        for line in expected:
            with self.subTest(line=line):
                self.assertIn(line, report)
        self.assertNotIn('OLD-1', report)


if __name__ == '__main__':
    unittest.main()
