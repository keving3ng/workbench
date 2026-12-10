"""Read passed / failed / skipped counts out of a test runner's own output, so nobody types them by hand."""

from __future__ import annotations

import re
from dataclasses import dataclass

UNITTEST_RAN = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)
UNITTEST_DETAIL = re.compile(r"^(?:OK|FAILED) \((.*)\)\s*$", re.MULTILINE)
UNITTEST_NOT_PASSED = ("failures", "errors", "skipped", "expected failures")
UNITTEST_FAILED = ("failures", "errors", "unexpected successes")
NODE_TEST_LINE = re.compile(r"^(?:#|\u2139) (pass|fail|skipped) (\d+)\s*$", re.MULTILINE)
SUMMARY_LINE = re.compile(r"^.*(?:\bTests:?\s|\bin [\d.]+ ?s\b).*$", re.MULTILINE)
SUMMARY_COUNT = re.compile(r"(\d+) (passed|failed|skipped|errors?)\b")


@dataclass(frozen=True)
class TestCounts:
    passed: int
    failed: int
    skipped: int

    def describe(self) -> str:
        return f"{self.passed} passed, {self.failed} failed, {self.skipped} skipped"


def _unittest_counts(output: str) -> TestCounts | None:
    ran = UNITTEST_RAN.search(output)
    if ran is None:
        return None
    detail = UNITTEST_DETAIL.search(output)
    pairs = [part.split("=") for part in detail.group(1).split(", ")] if detail else []
    numbers = {name: int(value) for name, value in pairs}
    not_passed = sum(numbers.get(name, 0) for name in UNITTEST_NOT_PASSED)
    failed = sum(numbers.get(name, 0) for name in UNITTEST_FAILED)
    return TestCounts(int(ran.group(1)) - not_passed, failed, numbers.get("skipped", 0))


def _node_test_counts(output: str) -> TestCounts | None:
    numbers = {name: int(value) for name, value in NODE_TEST_LINE.findall(output)}
    if "pass" not in numbers or "fail" not in numbers:
        return None
    return TestCounts(numbers["pass"], numbers["fail"], numbers.get("skipped", 0))


def _summary_line_counts(output: str) -> TestCounts | None:
    """pytest, jest and vitest all end with one line such as '3 passed, 1 failed in 0.2s' or 'Tests  3 passed'."""
    for line in reversed(SUMMARY_LINE.findall(output)):
        numbers: dict[str, int] = {}
        for value, name in SUMMARY_COUNT.findall(line):
            numbers[name] = numbers.get(name, 0) + int(value)
        if numbers:
            failed = numbers.get("failed", 0) + numbers.get("error", 0) + numbers.get("errors", 0)
            return TestCounts(numbers.get("passed", 0), failed, numbers.get("skipped", 0))
    return None


def parse_counts(output: str) -> TestCounts | None:
    """Counts from unittest, node:test, pytest, jest or vitest output; None when the format is not recognised."""
    for parser in (_unittest_counts, _node_test_counts, _summary_line_counts):
        counts = parser(output)
        if counts is not None:
            return counts
    return None
