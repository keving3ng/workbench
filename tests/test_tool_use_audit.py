import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/tool_use_audit.py'


def call(moment: str, use_id: str, tool: str, command: str = '') -> dict:
    block = {'type': 'tool_use', 'id': use_id, 'name': tool, 'input': {'command': command} if command else {}}
    return {'type': 'assistant', 'timestamp': moment, 'message': {'content': [block]}}


def answer(moment: str, use_id: str, text: str, error: bool = False) -> dict:
    block = {'type': 'tool_result', 'tool_use_id': use_id, 'content': text, 'is_error': error}
    return {'type': 'user', 'timestamp': moment, 'message': {'content': [block]}}


class ToolUseAuditTest(unittest.TestCase):
    def test_bench_196_counts_since_last_run_and_flags_only_new_findings(self) -> None:
        day_one = [
            call('2026-12-10T10:00:00Z', 'a', 'mcp__workbench__create_task'),
            answer('2026-12-10T10:00:01Z', 'a', 'Project BENCH-1 not found', error=True),
        ]
        day_two = [
            call('2026-12-15T10:00:00Z', 'b', 'mcp__workbench__create_task'),
            answer('2026-12-15T10:00:01Z', 'b', 'Project BENCH-7 not found', error=True),
            call('2026-12-15T10:00:02Z', 'c', 'mcp__workbench__create_task'),
            answer('2026-12-15T10:00:03Z', 'c', '{"id": "BENCH-8"}'),
            call('2026-12-15T10:00:04Z', 'd', 'mcp__workbench__tasks'),
            answer('2026-12-15T10:00:05Z', 'd', 'x' * 20000),
            call('2026-12-15T10:00:06Z', 'e', 'Bash', 'curl -s http://127.0.0.1:8402/api/tasks'),
            call('2026-12-15T10:00:07Z', 'f', 'mcp__other__tasks'),
            answer('2026-12-15T10:00:08Z', 'f', 'boom', error=True),
        ]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / 'projects' / 'repo'
            root.mkdir(parents=True)
            (root / 'one.jsonl').write_text('\n'.join(json.dumps(e) for e in day_one + day_two) + '\nnot json\n')
            state = Path(folder) / 'state.json'

            def run(*extra: str) -> str:
                return subprocess.run(
                    [sys.executable, str(SCRIPT), '--transcripts', str(Path(folder) / 'projects'),
                     '--state', str(state), *extra],
                    capture_output=True, text=True, check=True,
                ).stdout

            run('--since', '2026-12-01T00:00:00Z', '--until', '2026-12-12T00:00:00Z')
            first = json.loads(state.read_text())
            self.assertEqual(state.stat().st_mode & 0o777, 0o600)
            self.assertEqual(first['counts']['calls'], 1)
            report = run('--until', '2026-12-19T00:00:00Z')
            second = json.loads(state.read_text())

        self.assertEqual(second['since'], '2026-12-12T00:00:00Z')
        self.assertEqual(second['counts'], {'transcripts': 1, 'sessions': 1, 'calls': 3, 'errors': 1,
                                            'retries': 1, 'oversized': 1, 'workarounds': 1})
        self.assertEqual(second['tools'], {'create_task': 2, 'tasks': 1})
        new_section = report.split('### New findings')[1].split('### Top findings')[0]
        self.assertNotIn('error: create_task', new_section)
        for key in ('retry: create_task', 'oversized: tasks', 'workaround: curl-api'):
            self.assertIn(key, new_section)
        self.assertRegex(report, r'errors\D+1\D+1\D+333\.3\D+1000\.0')


if __name__ == '__main__':
    unittest.main()
