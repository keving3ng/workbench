import json
import os
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def gh_script(jobs_reply: str, created: str, updated: str, check_runs: str = '',
              runs: list | None = None) -> str:
    run = {'id': 99, 'event': 'push', 'head_sha': 'a', 'created_at': created, 'updated_at': updated,
           'conclusion': 'success'}
    return f'''#!{sys.executable}
import json, sys
path = sys.argv[-1]
{check_runs}if '/check-runs/' in path:
    print('[]')
elif '/jobs' in path:
    print({jobs_reply!r})
elif path.startswith('repos/keving3ng/kwant/'):
    print({json.dumps({'workflow_runs': runs or [run]})!r})
else:
    print(json.dumps({{'workflow_runs': []}}))
'''


def run_snapshot(fake_gh: str, env: dict | None = None, unset: tuple = ()) -> dict:
    with tempfile.TemporaryDirectory() as directory:
        gh = Path(directory) / 'gh'
        gh.write_text(fake_gh)
        gh.chmod(0o755)
        run_env = {key: value for key, value in os.environ.items() if key not in unset}
        run_env.update({'PATH': f'{directory}{os.pathsep}{os.environ["PATH"]}', **(env or {})})
        output = Path(directory) / 'okr.json'
        subprocess.run([sys.executable, str(ROOT / 'scripts/okr_github.py'), str(output)],
                       env=run_env, check=True, capture_output=True, timeout=60)
        return json.loads(output.read_text())


def collected_rows_for() -> object:
    return runpy.run_path(str(ROOT / 'scripts/okr_collect.py'))['rows_for']
