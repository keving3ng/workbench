#!/usr/bin/env python3
"""The one lint entry point in every repo that vendors the kit.

Run from the repo root: python3 tools/slopkit/slop.py <command>
Python 3.11+, standard library only.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sloplib import commands, manifest, proof, proofblock
from sloplib.baseline import BaselineError
from sloplib.config import ConfigError
from sloplib.gitread import BaseError
from sloplib.redgreen import RedGreenError
from sloplib.runner import Context, load_context
from sloplib.toolrun import ToolError

KIT_DIR = Path(__file__).resolve().parent
KIT_SOURCE_MARKERS = ("sync.py", "templates")
EXIT_OK = 0
EXIT_PROBLEMS = 1
EXIT_CANNOT_RUN = 2
CANNOT_RUN_ERRORS = (ConfigError, ToolError, BaselineError, BaseError, RedGreenError)


def is_kit_source(kit_dir: Path) -> bool:
    return all((kit_dir / marker).exists() for marker in KIT_SOURCE_MARKERS)


def run_self_check(_args: argparse.Namespace) -> int:
    if is_kit_source(KIT_DIR) and manifest.read_manifest(KIT_DIR) is None:
        print("self-check: this is the kit source, not a vendored copy; nothing to verify")
        return EXIT_OK
    problems = manifest.verify_vendored(KIT_DIR)
    if not problems:
        print(f"self-check: PASS, kit {manifest.kit_version(KIT_DIR)} matches MANIFEST.json")
        return EXIT_OK
    for problem in problems:
        print(f"self-check: {problem}")
    print("DO INSTEAD: never edit tools/slopkit by hand. Change the kit in kegclaude/slopkit,")
    print("  then run `python3 slopkit/sync.py sync <this repo>` and commit the result.")
    return EXIT_PROBLEMS


def repo_context() -> Context:
    return load_context(Path.cwd().resolve(), KIT_DIR)


def run_check(args: argparse.Namespace) -> int:
    return commands.run_check(repo_context(), args.base)


def run_baseline(args: argparse.Namespace) -> int:
    if args.init:
        return commands.run_baseline_init(repo_context())
    if args.tighten:
        return commands.run_baseline_tighten(repo_context())
    if args.drop_rule:
        return commands.run_baseline_drop_rule(repo_context(), args.drop_rule)
    if args.rename:
        return commands.run_baseline_rename(repo_context(), args.rename[0], args.rename[1])
    return commands.run_baseline_add_rules(repo_context(), args.add_rule)


def run_report(args: argparse.Namespace) -> int:
    return commands.run_report(repo_context(), args.json)


def run_fix(_args: argparse.Namespace) -> int:
    return commands.run_fix(repo_context())


def run_proof(args: argparse.Namespace) -> int:
    if args.validate:
        return proof.run_validate(args.validate, args.type)
    required = {"--ticket": args.ticket, "--ui": args.ui, "--live": args.live, "--not-verified": args.not_verified}
    missing = [flag for flag, value in required.items() if not value]
    if missing:
        print(f"slop.py proof: {', '.join(missing)} required (use `n/a: <reason>` where a line does not apply)")
        return EXIT_CANNOT_RUN
    request = proof.ProofRequest(
        ticket=args.ticket,
        base_ref=args.base,
        red_green_parent=args.red_green,
        red_green_command=args.red_green_command,
        red_green_keep=args.red_green_keep,
        ui=args.ui,
        live=args.live,
        not_verified=args.not_verified,
        out_dir=args.out,
    )
    return proof.run_proof(repo_context(), request)


def add_proof_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = subparsers.add_parser("proof", help="run check and tests, save the output, print the ## Proof block")
    parser.add_argument("--ticket", help="ticket id the proof is for")
    parser.add_argument("--base", metavar="REF", help="base branch, for the baseline before -> after and check --base")
    parser.add_argument("--red-green", metavar="PARENT", help="commit where --red-green-command must fail")
    parser.add_argument("--red-green-command", metavar="CMD", help="the test command that fails before and passes now")
    parser.add_argument("--red-green-keep", action="append", default=[], metavar="PATH",
                        help="file to carry from the current tree into the parent checkout, usually the new test")
    parser.add_argument("--ui", help="screenshot artifact names, or `n/a: <reason>`")
    parser.add_argument("--live", help="job, release, image, url and health, or `n/a: <reason>`")
    parser.add_argument("--not-verified", help="what was not checked and why; `nothing` is allowed")
    parser.add_argument("--out", metavar="DIR", help="where to save full output (default: a new temp directory)")
    parser.add_argument("--validate", metavar="FILE", help="only check that FILE holds a complete Proof block")
    parser.add_argument("--type", action="append", default=[], choices=sorted(proofblock.REQUIRED_BY_CHANGE_TYPE),
                        help="with --validate: kind of change, which decides the lines that may not be n/a")
    parser.set_defaults(handler=run_proof)


def add_baseline_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    baseline = subparsers.add_parser("baseline", help="create or shrink slop-baseline.json")
    action = baseline.add_mutually_exclusive_group(required=True)
    action.add_argument("--init", action="store_true", help="record current findings; only when no baseline exists")
    action.add_argument("--tighten", action="store_true", help="lower counts to the current findings; never raises")
    action.add_argument("--add-rule", action="append", metavar="RULE", help="record counts for a newly enabled rule")
    action.add_argument("--drop-rule", metavar="RULE", help="forget a rule that a kit upgrade removed")
    action.add_argument("--rename", nargs=2, metavar=("OLD", "NEW"), help="move a renamed file's entries; never raises")
    baseline.set_defaults(handler=run_baseline)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="slop.py", description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    self_check = subparsers.add_parser("self-check", help="verify the vendored kit against MANIFEST.json")
    self_check.set_defaults(handler=run_self_check)
    check = subparsers.add_parser("check", help="lint, and fail unless findings equal the baseline exactly")
    check.add_argument("--base", metavar="REF", help="also fail if the baseline is looser than on this git ref")
    check.set_defaults(handler=run_check)
    add_baseline_parser(subparsers)
    report = subparsers.add_parser("report", help="finding totals for cleanup tickets")
    report.add_argument("--by-rule", action="store_true", help="group totals by rule (the default and only grouping)")
    report.add_argument("--json", action="store_true", help="print JSON instead of a table")
    report.set_defaults(handler=run_report)
    fix = subparsers.add_parser("fix", help="run eslint and ruff autofix, tighten the baseline, then check")
    fix.set_defaults(handler=run_fix)
    add_proof_parser(subparsers)
    return parser


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.handler(args))
    except CANNOT_RUN_ERRORS as error:
        print(f"slop.py: {error}", file=sys.stderr)
        return EXIT_CANNOT_RUN


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
