"""Run the target repo's Playwright tests in the sandbox image, with no network."""

import json
import os
import subprocess
from pathlib import Path
from typing import Any

CONTAINER_REPO = "/work/repo"
DEPS = "/opt/sfai/deps/node_modules"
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


def run_playwright(
    tree: Path, image: str, *, workers: int = 3, timeout_s: int = 600
) -> tuple[dict[str, bool], str]:
    """Run every test in ``tree``. Returns the statuses and the container's output."""
    out_dir = tree.parent / f"{tree.name}.out"
    out_dir.mkdir(exist_ok=True)
    report = out_dir / "report.json"
    report.unlink(missing_ok=True)
    link = tree / "node_modules"
    if link.is_symlink() or not link.exists():
        link.unlink(missing_ok=True)
        link.symlink_to(DEPS)
    command = [
        *("docker", "run", "--rm", "--network", "none", "--ipc=host"),
        *("--cpus", str(workers), "--memory", "3g", "--pids-limit", "512"),
        *("--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp", "-e", "CI="),
        *("-e", "PLAYWRIGHT_JSON_OUTPUT_NAME=/work/out/report.json"),
        *("-v", f"{tree}:{CONTAINER_REPO}", "-v", f"{out_dir}:/work/out"),
        image,
        *("npx", "playwright", "test", "--reporter=json", "--retries=0", f"--workers={workers}"),
    ]
    try:
        proc = subprocess.run(  # noqa: S603  # fixed arguments, no shell
            command, capture_output=True, text=True, timeout=timeout_s, check=False
        )
        log = proc.stdout[-20000:] + proc.stderr[-20000:]
    except subprocess.TimeoutExpired:
        return {}, "timeout"
    if not report.exists():
        return {}, log
    return parse_report(json.loads(report.read_text())), log
