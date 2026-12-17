"""Prove that every eval task is sound by replaying it in a container.

At the base commit, with the hidden tests added, at least one test must fail. With
the real fix applied, all of those must pass. Anything else is not a usable task.
"""

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

from sfai_evals.dataset import EvalTask, Expected, load_expected, load_tasks, save_expected

ROOT = Path(__file__).parents[3]
WORK = ROOT / ".work"
SCRIPTS = ROOT / "evals/runners/medusa"
IMAGE = "sfai/medusa-sandbox:dev"
NETWORK = "sfai-target-tests"
POSTGRES = "sfai-target-pg"


def _docker(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603  # fixed arguments, no shell
        ["docker", *args],  # noqa: S607
        check=check,
        capture_output=True,
        text=True,
    )


def start_postgres() -> None:
    _docker("network", "create", NETWORK, check=False)
    _docker("rm", "-f", POSTGRES, check=False)
    _docker(
        *("run", "-d", "--rm", "--name", POSTGRES, "--network", NETWORK, "--memory", "1g"),
        *("--tmpfs", "/var/lib/postgresql/data", "-e", "POSTGRES_PASSWORD=postgres"),
        *("postgres:17-alpine", "-c", "fsync=off", "-c", "max_connections=300"),
    )


def stop_postgres() -> None:
    _docker("rm", "-f", POSTGRES, check=False)
    _docker("network", "rm", NETWORK, check=False)


def _statuses(path: Path) -> dict[str, bool]:
    """Map each test name to whether it passed. Jest and Vitest share this format."""
    if not path.exists():
        return {}
    report = json.loads(path.read_text())
    return {
        test["fullName"].strip(): test["status"] == "passed"
        for suite in report["testResults"]
        for test in suite["assertionResults"]
        if test["status"] in {"passed", "failed"}
    }


def replay(task: EvalTask, timeout: int) -> Expected:
    out = WORK / "validate" / task.id
    out.mkdir(parents=True, exist_ok=True)
    for stale in out.iterdir():
        stale.unlink()
    (out / "task.env").write_text(
        f"BASE={task.base_commit}\nFIX={task.fix_commit}\n"
        f"PACKAGE={task.package}\nRUNNER={task.hidden_tests.runner}\n"
    )
    (out / "tests.txt").write_text("\n".join(task.hidden_tests.files) + "\n")
    hidden = [*task.hidden_tests.files, *task.hidden_tests.fixtures]
    (out / "hidden.txt").write_text("\n".join(hidden) + "\n")

    container = f"sfai-eval-{task.id}"
    _docker("rm", "-f", container, check=False)
    try:
        with (out / "log.txt").open("w") as log:
            subprocess.run(  # noqa: S603  # fixed arguments, no shell
                [
                    *("docker", "run", "--rm", "--name", container, "--network", NETWORK),
                    *("--cpus", "8", "--memory", "6g", "--security-opt", "no-new-privileges"),
                    *("-v", f"{WORK}:/work", "-v", f"{SCRIPTS}:/scripts:ro", IMAGE),
                    *("bash", "/scripts/replay-task.sh", f"/work/validate/{task.id}"),
                ],
                check=True,
                timeout=timeout,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
    finally:
        _docker("rm", "-f", container, check=False)

    before, after = _statuses(out / "before.json"), _statuses(out / "after.json")
    passing = sorted(name for name, passed in after.items() if passed)
    broken = sorted(name for name, passed in after.items() if not passed)
    if broken:
        raise ValueError(f"{len(broken)} tests fail even with the real fix: {broken[0]}")
    fail_to_pass = [name for name in passing if not before.get(name, False)]
    if not fail_to_pass:
        raise ValueError("no test changes from failing to passing")
    return Expected(
        fail_to_pass=fail_to_pass, pass_to_pass=[n for n in passing if before.get(n, False)]
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default="medusa-v1")
    parser.add_argument("--only", nargs="*", help="task ids")
    parser.add_argument("--update", action="store_true", help="save what was observed")
    parser.add_argument("--timeout", type=int, default=1500, help="seconds per task")
    args = parser.parse_args()

    # Oldest first: dependencies change in small steps, so the build cache helps.
    tasks = sorted(load_tasks(args.dataset), key=lambda task: task.pull_request)
    if args.only:
        tasks = [task for task in tasks if task.id in args.only]
    expected = load_expected(args.dataset)
    failures = 0
    start_postgres()
    try:
        for task in tasks:
            started = time.monotonic()
            try:
                observed = replay(task, args.timeout)
                if args.update:
                    expected[task.id] = observed
                    save_expected(args.dataset, expected)
                elif expected.get(task.id) != observed:
                    raise ValueError("result differs from expected.json")
                verdict = f"ok    {len(observed.fail_to_pass)} fail-to-pass"
            except (ValueError, subprocess.SubprocessError) as error:
                failures += 1
                verdict = f"FAIL  {str(error)[:160]}"
            print(f"{task.id:8} {time.monotonic() - started:5.0f}s  {verdict}", flush=True)
    finally:
        stop_postgres()
    print(f"{len(tasks) - failures} of {len(tasks)} tasks are valid")
    sys.exit(1 if failures else 0)
