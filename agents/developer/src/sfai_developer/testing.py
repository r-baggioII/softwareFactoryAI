"""Run a repository's test command and read the JUnit XML report it leaves (ADR 11).

Any framework that writes JUnit XML works: pytest, Maven, Go, Jest, Vitest, Playwright...
The report comes from code under test, so it is untrusted: a DTD is refused (no entity can
expand) and only the first ``MAX_REPORT_BYTES`` are read.
"""

import shlex
import xml.etree.ElementTree as ET  # DTDs are refused before parsing
from typing import Any, Protocol

from sfai_schemas import TestConfig, TestSummary

# Playwright joins a test's file and titles with this; JUnit names are built the same way.
SEP = " \N{SINGLE RIGHT-POINTING ANGLE QUOTATION MARK} "
MAX_REPORT_BYTES = 5_000_000
REPORT_MARK = "<<sfai-junit-report>>"


class ReportError(ValueError):
    pass


def _name(case: ET.Element) -> str:
    name = case.get("name", "").strip()
    classname = case.get("classname", "").strip()
    if not classname or name.startswith(classname):
        return name or classname
    return f"{classname}{SEP}{name}" if name else classname


def parse_junit(xml: str) -> dict[str, bool]:
    """Map each test's full name (``classname``, ``SEP``, ``name``) to whether it passed.

    Skipped tests are left out. A name reported more than once passes only if every run did.
    """
    if "<!DOCTYPE" in xml.upper() or "<!ENTITY" in xml.upper():
        raise ReportError("the JUnit report has a DTD")
    try:
        root = ET.fromstring(xml.strip())  # noqa: S314  # no DTD, so no entity expansion
    except ET.ParseError as exc:
        raise ReportError(f"the JUnit report is not valid XML: {exc}") from exc
    out: dict[str, bool] = {}
    for case in root.iter("testcase"):
        if case.find("skipped") is not None:
            continue
        name = _name(case)
        if not name:
            continue
        ok = case.find("failure") is None and case.find("error") is None
        out[name] = out.get(name, True) and ok
    return out


def summarize(statuses: dict[str, bool]) -> TestSummary:
    failures = sorted(name for name, ok in statuses.items() if not ok)
    return TestSummary(
        passed=len(statuses) - len(failures), failed=len(failures), failures=failures
    )


def report_summary(xml: str | None, report: str) -> TestSummary:
    """The summary of a run, or one failure that says why there is none."""
    if xml is None or not xml.strip():
        return TestSummary(
            passed=0, failed=1, failures=[f"the test command left no JUnit report at {report}"]
        )
    try:
        statuses = parse_junit(xml)
    except ReportError as exc:
        return TestSummary(passed=0, failed=1, failures=[str(exc)])
    if not statuses:
        return TestSummary(passed=0, failed=1, failures=["no tests ran"])
    return summarize(statuses)


class Runs(Protocol):
    def exec(self, script: str, *, timeout: float = ..., check: bool = ...) -> Any: ...


def run_script(config: TestConfig) -> str:
    """Delete the old report, run the command, print a mark and then the report."""
    report = shlex.quote(config.report)
    return (
        f"rm -f -- {report}\n"
        f"( {config.command}\n) > /tmp/tests.log 2>&1 < /dev/null\n"
        f"echo '{REPORT_MARK}'\n"
        f"[ -f {report} ] && head -c {MAX_REPORT_BYTES} -- {report}\n"
        "true\n"
    )


def run_tests(sandbox: Runs, config: TestConfig, timeout_s: float) -> TestSummary:
    """Run the repository's tests in the sandbox's checkout and summarize the report."""
    result = sandbox.exec(run_script(config), timeout=timeout_s, check=False)
    out: str = result.out
    _, mark, xml = out.partition(REPORT_MARK)
    return report_summary(xml if mark else None, config.report)


def restore_script(paths: list[str], base: str) -> str:
    """List, then put back, the base's test files that the working tree changed or deleted.

    New files are left alone: an agent may add tests, not rewrite or remove the existing ones.
    """
    quoted = " ".join(shlex.quote(p) for p in paths)
    rev = shlex.quote(base)
    return (
        f"git diff -z --name-only --no-renames --diff-filter=MDT {rev} -- {quoted} "
        "> /tmp/sfai-restore\n"
        f"[ -s /tmp/sfai-restore ] && xargs -0 git checkout --quiet {rev} -- < /tmp/sfai-restore\n"
        "tr '\\0' '\\n' < /tmp/sfai-restore\n"
    )


def restore_tests(sandbox: Runs, paths: list[str], base: str) -> list[str]:
    """Run the base branch's own tests as they are. Returns the files that were restored."""
    if not paths:
        return []
    out: str = sandbox.exec(restore_script(paths, base)).out
    return sorted(line for line in out.splitlines() if line.strip())
