"""`slop.py proof`: run the check and the repo's test commands, save their output, print the Proof block."""

from __future__ import annotations

import shlex
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from sloplib import proofblock
from sloplib.baseline import BASELINE_NAME, BaselineError, parse_baseline, read_baseline
from sloplib.findings import total
from sloplib.gitread import BaseError, comparison_commit, file_at
from sloplib.redgreen import RedGreen, run_captured, run_red_green
from sloplib.runner import Context
from sloplib.testcounts import parse_counts

EXIT_OK = 0
EXIT_PROBLEMS = 1
NOT_A_FIX = "n/a: not a fix (no --red-green given)"
NO_TESTS = "n/a: no test command under proof.tests in slop.config.json"


@dataclass(frozen=True)
class ProofRequest:
    ticket: str
    base_ref: str | None
    red_green_parent: str | None
    red_green_command: str | None
    red_green_keep: list[str]
    ui: str
    live: str
    not_verified: str
    out_dir: str | None


def _git_output(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=False).stdout.strip()


def change_line(root: Path) -> str:
    sha = _git_output(root, "rev-parse", "--short", "HEAD")
    branch = _git_output(root, "rev-parse", "--abbrev-ref", "HEAD")
    remotes = _git_output(root, "branch", "-r", "--contains", "HEAD").split()
    pushed = f"pushed to {remotes[0]}" if remotes else "NOT pushed"
    dirty = ", plus uncommitted changes" if _git_output(root, "status", "--porcelain") else ""
    return f"{sha} on {branch}, {pushed}{dirty}"


def _save(out_dir: Path, name: str, text: str) -> str:
    (out_dir / name).write_text(text, encoding="utf-8")
    return name


def _baseline_totals(context: Context, base_ref: str | None) -> str:
    current = read_baseline(context.root)
    after = total(current.counts) if current else 0
    if base_ref is None:
        return f"baseline {after}"
    try:
        base_text = file_at(context.root, comparison_commit(context.root, base_ref), BASELINE_NAME)
        before = total(parse_baseline(base_text).counts) if base_text else 0
    except (BaseError, BaselineError):
        return f"baseline {after} (could not read the baseline at {base_ref})"
    return f"baseline {before} -> {after}"


def slop_line(context: Context, request: ProofRequest, out_dir: Path) -> tuple[str, bool]:
    command = [sys.executable, str(context.kit_dir / "slop.py"), "check"]
    if request.base_ref:
        command.extend(["--base", request.base_ref])
    exit_code, output = run_captured(command, context.root)
    artifact = _save(out_dir, "slop-check.txt", output)
    verdict = "PASS" if exit_code == EXIT_OK else f"FAIL (exit {exit_code})"
    totals = _baseline_totals(context, request.base_ref)
    return f"kit {context.kit_version}, check {verdict}, {totals} (artifact: {artifact})", exit_code == EXIT_OK


def test_line(context: Context, name: str, command: str, out_dir: Path) -> tuple[str, bool]:
    exit_code, output = run_captured(shlex.split(command), context.root)
    artifact = _save(out_dir, f"tests-{name}.txt", output)
    counts = parse_counts(output)
    counted = counts.describe() if counts else "counts not recognised in the output"
    return f"`{command}` exit {exit_code}, {counted} (artifact: {artifact})", exit_code == EXIT_OK


def test_lines(context: Context, out_dir: Path) -> tuple[list[str], bool]:
    results = [test_line(context, name, command, out_dir) for name, command in context.config.test_commands]
    if not results:
        return [NO_TESTS], True
    return [line for line, _ in results], all(passed for _, passed in results)


def _red_green_text(request: ProofRequest, result: RedGreen, sha: str, out_dir: Path) -> str:
    red = _save(out_dir, "red.txt", result.red_output)
    green = _save(out_dir, "green.txt", result.green_output)
    outcome = (
        f"`{request.red_green_command}` fails at {request.red_green_parent} (exit {result.red_exit}), "
        f"passes at {sha} (exit {result.green_exit})"
    )
    prefix = "" if result.proven else "NOT PROVEN: "
    return f"{prefix}{outcome} (artifacts: {red}, {green}; read {red} to confirm it fails for the intended reason)"


def red_green_line(context: Context, request: ProofRequest, out_dir: Path) -> tuple[str, bool]:
    if request.red_green_parent is None or request.red_green_command is None:
        return NOT_A_FIX, True
    command = shlex.split(request.red_green_command)
    result = run_red_green(context.root, request.red_green_parent, command, request.red_green_keep)
    sha = _git_output(context.root, "rev-parse", "--short", "HEAD")
    return _red_green_text(request, result, sha, out_dir), result.proven


def output_directory(request: ProofRequest) -> Path:
    if request.out_dir is None:
        return Path(tempfile.mkdtemp(prefix=f"slop-proof-{request.ticket}-"))
    directory = Path(request.out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def run_proof(context: Context, request: ProofRequest) -> int:
    out_dir = output_directory(request)
    slop, slop_ok = slop_line(context, request, out_dir)
    tests, tests_ok = test_lines(context, out_dir)
    red_green, red_green_ok = red_green_line(context, request, out_dir)
    block = proofblock.render({
        "change": [change_line(context.root)],
        "slop": [slop],
        "tests": tests,
        "red/green": [red_green],
        "ui": [request.ui],
        "live": [request.live],
        "not verified": [request.not_verified],
    })
    _save(out_dir, "proof.md", block)
    print(block, end="")
    print(f"\nFull output for {request.ticket} is in {out_dir}. Attach those files to the ticket with save_artifact.")
    return EXIT_OK if slop_ok and tests_ok and red_green_ok else EXIT_PROBLEMS


def run_validate(path: str, change_types: list[str]) -> int:
    problems = proofblock.validate(Path(path).read_text(encoding="utf-8"), change_types)
    for problem in problems:
        print(f"proof: {problem}")
    if not problems:
        print("proof: block is complete")
    return EXIT_PROBLEMS if problems else EXIT_OK
