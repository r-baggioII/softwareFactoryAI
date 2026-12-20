"""Run the target repo's tests in the sandbox image, with no network (ADR 11).

The same command and JUnit XML report as the Developer Agent: the dataset's `tests:` mirrors
the repository's row in the `repositories` table.
"""

import os
import subprocess
from pathlib import Path

from sfai_developer.testing import MAX_REPORT_BYTES, SEP, ReportError, parse_junit
from sfai_schemas import TestConfig

__all__ = ["SEP", "parse_junit", "run_tests"]

CONTAINER_REPO = "/work/repo"
DEPS = "/opt/sfai/deps/node_modules"


def _read_report(path: Path) -> str | None:
    if not path.is_file():
        return None
    with path.open("rb") as f:
        return f.read(MAX_REPORT_BYTES).decode("utf-8", errors="replace")


def run_tests(
    tree: Path, image: str, tests: TestConfig, *, cpus: int = 3, timeout_s: int = 600
) -> tuple[dict[str, bool], str]:
    """Run every test in ``tree``. Returns the statuses and the container's output.

    No statuses means the run gave no usable report; the output says why.
    """
    report = tree / tests.report
    report.unlink(missing_ok=True)
    link = tree / "node_modules"
    if link.is_symlink() or not link.exists():
        link.unlink(missing_ok=True)
        link.symlink_to(DEPS)  # a dangling link in images without Node dependencies
    command = [
        *("docker", "run", "--rm", "--network", "none", "--ipc=host"),
        *("--cpus", str(cpus), "--memory", "3g", "--pids-limit", "512"),
        *("--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp", "-e", "CI="),
        *("-v", f"{tree}:{CONTAINER_REPO}", "-w", CONTAINER_REPO),
        image,
        *("sh", "-c", tests.command),
    ]
    try:
        proc = subprocess.run(  # noqa: S603  # argument list; the command is the dataset's
            command, capture_output=True, text=True, timeout=timeout_s, check=False
        )
        log = proc.stdout[-20000:] + proc.stderr[-20000:]
    except subprocess.TimeoutExpired:
        return {}, "timeout"
    xml = _read_report(report)
    if xml is None:
        return {}, f"{log}\nno JUnit report at {tests.report}"
    try:
        return parse_junit(xml), log
    except ReportError as exc:
        return {}, f"{log}\n{exc}"
