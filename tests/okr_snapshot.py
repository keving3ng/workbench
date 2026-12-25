import json
import os
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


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
