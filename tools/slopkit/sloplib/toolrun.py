"""Run an external lint tool and read its JSON. A tool that is missing or crashes is an error, never a skip."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

FINDINGS_EXIT_CODES = (0, 1)
STDERR_TAIL_CHARS = 2000


class ToolError(Exception):
    """A lint tool is missing or failed to run; the message carries the command to fix it."""


def run_tool(command: list[str], cwd: Path, name: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=False)
    except OSError as error:
        raise ToolError(f"{name} could not be started ({error}). Command: {' '.join(command)}") from error


def run_for_json(command: list[str], cwd: Path, name: str) -> object:
    """Run a lint command whose exit code 0 or 1 both mean 'ran fine', and parse its stdout."""
    completed = run_tool(command, cwd, name)
    if completed.returncode not in FINDINGS_EXIT_CODES:
        tail = completed.stderr[-STDERR_TAIL_CHARS:].strip()
        raise ToolError(f"{name} failed with exit code {completed.returncode}:\n{tail}")
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        tail = completed.stderr[-STDERR_TAIL_CHARS:].strip()
        raise ToolError(f"{name} did not print JSON ({error}). stderr: {tail}") from error
