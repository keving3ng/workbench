from __future__ import annotations

import json

from sloplib import basecheck
from sloplib.baseline import (
    BASELINE_NAME,
    Baseline,
    BaselineError,
    Mismatch,
    counts_after_rename,
    counts_with_rule,
    counts_without_rule,
    delete_baseline,
    mismatches,
    read_baseline,
    tightened_counts,
    write_baseline,
)
from sloplib.config import CONFIG_NAME, mark_baseline_retired
from sloplib.findings import Counts, Finding, count_findings, total, totals_by_rule
from sloplib.guidance import guidance_for
from sloplib.manifest import verify_vendored
from sloplib.runner import Context, autofix, collect_findings, enabled_rules, unparsed_paths, was_recorded_unparsed

EXIT_OK = 0
EXIT_PROBLEMS = 1
SLOP = "python3 tools/slopkit/slop.py"
RETIRED_REFUSAL = (
    f'{CONFIG_NAME} says "baseline": "retired": this repo reached zero findings, so no baseline is accepted. '
    "Fix the findings instead."
)


def print_finding(finding: Finding, guidance: dict[str, str]) -> None:
    print(f"{finding.path}:{finding.line} {finding.rule}  {finding.message}")
    print(f"  DO INSTEAD: {guidance_for(guidance, finding.rule)}")


def _print_raised(mismatch: Mismatch, findings: list[Finding], guidance: dict[str, str]) -> None:
    if mismatch.allowed:
        print(f"{mismatch.path}: {mismatch.rule} found {mismatch.found}, baseline allows {mismatch.allowed}. "
              f"Every occurrence is listed; {mismatch.found - mismatch.allowed} of them must go.")
    for finding in findings:
        if finding.path == mismatch.path and finding.rule == mismatch.rule:
            print_finding(finding, guidance)


def _print_lowered(lowered: list[Mismatch]) -> None:
    for mismatch in lowered:
        print(f"{mismatch.path}: {mismatch.rule} found {mismatch.found}, baseline still allows {mismatch.allowed}")
    if lowered:
        print(f"DO INSTEAD: run `{SLOP} baseline --tighten` and commit {BASELINE_NAME}, "
              "so the fixed findings cannot come back.")


def _print_disabled(rules: list[str]) -> None:
    for rule in rules:
        print(f"rule {rule} is in {BASELINE_NAME} but is no longer enabled")
    if rules:
        print("DO INSTEAD: re-enable the rule in the lint config. Only when a kit upgrade removed it, run "
              f"`{SLOP} baseline --drop-rule <rule>` in that kit upgrade change, which Kevin merges on its own.")


def _print_unrecorded(rules: list[str]) -> None:
    for rule in rules:
        print(f"rule {rule} is enabled but not in the rules list of {BASELINE_NAME}")
    if rules:
        flags = " ".join(f"--add-rule {rule}" for rule in rules)
        print(f"DO INSTEAD: run `{SLOP} baseline {flags}` in the change that enabled them, and commit.")


def _base_problems(context: Context, base_ref: str | None, baseline: Baseline | None) -> list[str]:
    if base_ref is None:
        return []
    tampered = [f"the vendored kit fails self-check: {problem}" for problem in verify_vendored(context.kit_dir)]
    return tampered + basecheck.base_problems(context.root, base_ref, baseline, context.config)


def _print_base_problems(problems: list[str], base_ref: str | None) -> None:
    for problem in problems:
        print(f"looser than {base_ref}: {problem}")
    if problems:
        print(f"DO INSTEAD: restore {BASELINE_NAME} and {CONFIG_NAME} from {base_ref} and fix the code. The baseline "
              "only shrinks and the linted paths only grow; this check has no override.")


def run_check(context: Context, base_ref: str | None) -> int:
    baseline = read_baseline(context.root)
    if baseline is not None and context.config.baseline_retired:
        print(f"{BASELINE_NAME} exists, but {RETIRED_REFUSAL} Delete {BASELINE_NAME}.")
        return EXIT_PROBLEMS
    findings = collect_findings(context)
    allowed: Counts = baseline.counts if baseline else {}
    differing = mismatches(allowed, count_findings(findings))
    raised = [mismatch for mismatch in differing if mismatch.found > mismatch.allowed]
    lowered = [mismatch for mismatch in differing if mismatch.found < mismatch.allowed]
    for mismatch in raised:
        _print_raised(mismatch, findings, context.guidance)
    _print_lowered(lowered)
    enabled = enabled_rules(context) if baseline else set()
    recorded = set(baseline.rules) if baseline else set()
    unrecorded, disabled = sorted(enabled - recorded), sorted(recorded - enabled)
    _print_unrecorded(unrecorded)
    _print_disabled(disabled)
    base_problems = _base_problems(context, base_ref, baseline)
    _print_base_problems(base_problems, base_ref)
    failed = bool(raised or lowered or unrecorded or disabled or base_problems)
    verdict = "FAIL" if failed else "PASS"
    print(f"slop check: {verdict}, kit {context.kit_version}, {len(findings)} finding(s), "
          f"baseline allows {total(allowed)}, {len(raised)} over, {len(lowered)} under")
    return EXIT_PROBLEMS if failed else EXIT_OK


def run_baseline_init(context: Context) -> int:
    if context.config.baseline_retired:
        raise BaselineError(RETIRED_REFUSAL)
    if read_baseline(context.root) is not None:
        raise BaselineError(f"{BASELINE_NAME} already exists. --init only works once; use --tighten after fixes.")
    counts = count_findings(collect_findings(context))
    if not counts:
        mark_baseline_retired(context.root)
        print(f"no findings: no baseline needed. Marked the baseline retired in {CONFIG_NAME}; commit it.")
        return EXIT_OK
    write_baseline(context.root, Baseline(context.kit_version, tuple(sorted(enabled_rules(context))), counts))
    print(f"wrote {BASELINE_NAME}: {total(counts)} finding(s) in {len(counts)} file(s). Commit it.")
    return EXIT_OK


def run_baseline_tighten(context: Context) -> int:
    baseline = read_baseline(context.root)
    if baseline is None:
        print(f"no {BASELINE_NAME}: nothing to tighten")
        return EXIT_OK
    findings = collect_findings(context)
    baselined_unparsed = unparsed_paths(findings) & baseline.counts.keys()
    kept = {path for path in baselined_unparsed if not was_recorded_unparsed(baseline.counts[path])}
    for path in sorted(kept):
        print(f"{path} does not parse: kept its baseline entries. Fix the parse error, then tighten again.")
    counts = tightened_counts(baseline.counts, count_findings(findings), kept)
    before, after = total(baseline.counts), total(counts)
    if not counts:
        delete_baseline(context.root)
        mark_baseline_retired(context.root)
        print(f"baseline {before} -> 0: deleted {BASELINE_NAME} and marked it retired in {CONFIG_NAME}. Commit both.")
        return EXIT_OK
    write_baseline(context.root, Baseline(context.kit_version, baseline.rules, counts))
    print(f"baseline {before} -> {after}. Commit {BASELINE_NAME}.")
    return EXIT_OK


def run_baseline_add_rules(context: Context, rules: list[str]) -> int:
    baseline = read_baseline(context.root)
    if baseline is None:
        raise BaselineError(f"no {BASELINE_NAME} to add a rule to. A repo without one stays at zero findings.")
    enabled = enabled_rules(context)
    current = count_findings(collect_findings(context))
    counts = baseline.counts
    for rule in rules:
        if rule in baseline.rules:
            raise BaselineError(f"{rule} is already in the baseline; its counts can only go down (--tighten).")
        if rule not in enabled:
            raise BaselineError(f"{rule} is not an enabled rule in this repo.")
        counts = counts_with_rule(counts, current, rule)
    write_baseline(context.root, Baseline(context.kit_version, (*baseline.rules, *rules), counts))
    print(f"baseline {total(baseline.counts)} -> {total(counts)} after adding {', '.join(rules)}.")
    print(f"Commit {BASELINE_NAME}, and file a cleanup ticket for the new entries.")
    return EXIT_OK


def run_baseline_drop_rule(context: Context, rule: str) -> int:
    baseline = read_baseline(context.root)
    if baseline is None or rule not in baseline.rules:
        raise BaselineError(f"{rule} is not in the rules list of {BASELINE_NAME}; there is nothing to drop.")
    if rule in enabled_rules(context):
        raise BaselineError(f"{rule} is still enabled. Its entries only go away by fixing the code (--tighten).")
    counts = counts_without_rule(baseline.counts, rule)
    rules = tuple(other for other in baseline.rules if other != rule)
    write_baseline(context.root, Baseline(context.kit_version, rules, counts))
    print(f"dropped {rule}: baseline {total(baseline.counts)} -> {total(counts)}. Commit {BASELINE_NAME}.")
    return EXIT_OK


def run_baseline_rename(context: Context, old_path: str, new_path: str) -> int:
    baseline = read_baseline(context.root)
    if baseline is None or old_path not in baseline.counts:
        raise BaselineError(f"{old_path} has no entries in {BASELINE_NAME}; there is nothing to move.")
    if (context.root / old_path).exists():
        raise BaselineError(f"{old_path} still exists. --rename is only for a file that moved, not a split.")
    if new_path in baseline.counts:
        raise BaselineError(f"{new_path} already has baseline entries; merging two files into one must be clean.")
    findings = collect_findings(context)
    if new_path in unparsed_paths(findings) and not was_recorded_unparsed(baseline.counts[old_path]):
        raise BaselineError(f"{new_path} does not parse, so its findings cannot be counted. Fix the parse error first.")
    counts = counts_after_rename(baseline.counts, count_findings(findings), old_path, new_path)
    write_baseline(context.root, Baseline(context.kit_version, baseline.rules, counts))
    print(f"moved baseline entries from {old_path} to {new_path}: {total(baseline.counts)} -> {total(counts)}.")
    return EXIT_OK


def run_report(context: Context, as_json: bool) -> int:
    totals = totals_by_rule(count_findings(collect_findings(context)))
    ordered = sorted(totals.items(), key=lambda item: (-item[1], item[0]))
    if as_json:
        print(json.dumps({"total": sum(totals.values()), "by_rule": dict(ordered)}, indent=2))
        return EXIT_OK
    for rule, count in ordered:
        print(f"{count:6d}  {rule}")
    print(f"{sum(totals.values()):6d}  total in {len(totals)} rule(s)")
    return EXIT_OK


def run_fix(context: Context) -> int:
    autofix(context)
    run_baseline_tighten(context)
    return run_check(context, None)
