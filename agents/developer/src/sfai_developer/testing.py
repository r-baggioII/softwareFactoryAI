"""Run the target repo's Playwright tests and read their JSON report."""

import json
from typing import Any, Protocol

from sfai_schemas import TestSummary

# Playwright joins a test's file and titles with this, so the names read the same.
SEP = " \N{SINGLE RIGHT-POINTING ANGLE QUOTATION MARK} "


def _walk(suite: dict[str, Any], titles: list[str], out: dict[str, bool]) -> None:
    here = [*titles, suite["title"]] if suite.get("title") else titles
    for spec in suite.get("specs", []):
        name = SEP.join([*here, spec["title"]])
        statuses = [test["status"] for test in spec.get("tests", [])]
        if statuses and all(s != "skipped" for s in statuses):
            out[name] = all(s in {"expected", "flaky"} for s in statuses)
    for child in suite.get("suites", []):
        _walk(child, here, out)


def parse_report(report: dict[str, Any]) -> dict[str, bool]:
    """Map each test's full name (file and titles, joined with ``SEP``) to whether it passed."""
    out: dict[str, bool] = {}
    for suite in report.get("suites", []):
        _walk(suite, [], out)
    return out


def summarize(statuses: dict[str, bool]) -> TestSummary:
    failures = sorted(name for name, ok in statuses.items() if not ok)
    return TestSummary(
        passed=len(statuses) - len(failures), failed=len(failures), failures=failures
    )


class Runs(Protocol):
    def exec(self, script: str, *, timeout: float = ..., check: bool = ...) -> Any: ...


def run_playwright(sandbox: Runs, test_command: str, timeout_s: float) -> TestSummary:
    script = (
        "PLAYWRIGHT_JSON_OUTPUT_NAME=/tmp/report.json "
        f"{test_command} --reporter=json --retries=0 --workers=2 > /tmp/tests.log 2>&1; "
        "cat /tmp/report.json 2>/dev/null"
    )
    result = sandbox.exec(script, timeout=timeout_s, check=False)
    try:
        report = json.loads(result.out)
    except json.JSONDecodeError:
        return TestSummary(passed=0, failed=1, failures=["the test command produced no report"])
    statuses = parse_report(report)
    if not statuses:
        return TestSummary(passed=0, failed=1, failures=["no tests ran"])
    return summarize(statuses)
