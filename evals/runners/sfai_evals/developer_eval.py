"""Developer Agent eval (spec §15, M2): resolve rate, cost and time, baseline vs. pipeline.

For each task the agent starts from the task's starting tree in a sandbox, and its change
comes back as a patch (nothing is pushed). The patch is applied to a fresh copy, the repo's
own test files are put back as they were (so an agent cannot weaken them), the hidden tests
are added, and everything runs in the sandbox image with no network. A task is resolved
when every `fail_to_pass` test and every `pass_to_pass` test passes.

- baseline: plain OpenCode on one tier, no context, no cascade (what M1 does);
- pipeline: Expander, Classifier and the cascade.

This eval calls the coding models for real: it refuses to run without
`--allow-model-calls`, and CLAUDE.md asks to check with the owner first.
"""

import argparse
import json
import secrets
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Literal
from uuid import uuid4

from sfai_api.settings import get_settings as api_settings
from sfai_api.telemetry import configure_telemetry
from sfai_developer.cli import RULES, build_developer
from sfai_developer.run import RunRequest
from sfai_git_proxy.rules import blocked_globs

from sfai_evals.dataset import EvalTask, Expected, Target, load_expected, load_target, load_tasks
from sfai_evals.expander_eval import EVAL_TENANT, REPORTS, ensure_eval_tenant
from sfai_evals.tests_run import run_tests
from sfai_evals.workspace import WORK, add_hidden_tests, starting_tree

Mode = Literal["baseline", "pipeline"]


@dataclass
class TaskRun:
    task: str
    mode: str
    outcome: str
    resolved: bool
    tier: str
    attempts: list[str]
    cost_usd: float
    seconds: float
    input_tokens: int
    output_tokens: int
    fail_to_pass_ok: int
    fail_to_pass: int
    pass_to_pass_broken: list[str]
    context_files: list[str]
    error: str | None = None


def _git(tree: Path, *args: str, stdin: str | None = None) -> None:
    subprocess.run(  # noqa: S603  # argument list, no shell
        ["git", "-C", str(tree), *args],  # noqa: S607
        input=stdin,
        text=True,
        check=True,
        capture_output=True,
    )


def score(
    task: EvalTask, dataset: str, target: Target, patch: str, work: Path, expected: Expected
) -> tuple[bool, int, list[str]]:
    """Apply the agent's patch and run the hidden and visible tests."""
    tree = work / "scored"
    shutil.rmtree(tree, ignore_errors=True)
    starting_tree(task, target, tree)
    if patch.strip():
        _git(tree, "apply", "--whitespace=nowarn", "-", stdin=patch)
    # The repo's own test files as they were: an agent must not pass by editing them.
    _git(tree, "checkout", "HEAD", "--", *target.tests.paths)
    add_hidden_tests(task, dataset, tree)
    statuses, _ = run_tests(tree, target.image, target.tests)
    f2p_ok = sum(1 for name in expected.fail_to_pass if statuses.get(name))
    broken = [name for name in expected.pass_to_pass if not statuses.get(name)]
    resolved = bool(statuses) and f2p_ok == len(expected.fail_to_pass) and not broken
    return resolved, f2p_ok, broken


def run_task(
    task: EvalTask,
    dataset: str,
    target: Target,
    expected: Expected,
    mode: Mode,
    tier: str,
    budget: Decimal,
    max_tier: str | None = None,
) -> TaskRun:
    work = WORK / "developer" / dataset / f"{task.id}-{mode}"
    shutil.rmtree(work, ignore_errors=True)
    tree = work / "start"
    starting_tree(task, target, tree)
    pipeline = mode == "pipeline"
    request = RunRequest(
        workitem_id=uuid4(),
        tenant_id=EVAL_TENANT,
        repo=f"{target.repo}@{dataset}",
        base_branch="main",
        tests=target.tests,
        spec=task.spec,
        budget_usd=budget,
        trace_id=secrets.token_hex(16),
        tier=None if pipeline else tier,  # type: ignore[arg-type]
        expand=pipeline,
        classify=pipeline,
        cascade=pipeline,
        max_tier=max_tier,  # type: ignore[arg-type]
        local_repo=tree,
    )
    started = time.monotonic()
    result = build_developer(blocked_globs(RULES, target.repo)).run(request)
    seconds = time.monotonic() - started
    resolved, f2p_ok, broken = False, 0, list[str]()
    if result.patch is not None:
        resolved, f2p_ok, broken = score(task, dataset, target, result.patch, work, expected)
    shutil.rmtree(work, ignore_errors=True)
    return TaskRun(
        task=task.id,
        mode=mode,
        outcome=result.outcome.value,
        resolved=resolved,
        tier=result.model_tier,
        attempts=[a.tier for a in result.attempts],
        cost_usd=float(result.usage.cost_usd),
        seconds=round(seconds, 1),
        input_tokens=result.usage.input_tokens,
        output_tokens=result.usage.output_tokens,
        fail_to_pass_ok=f2p_ok,
        fail_to_pass=len(expected.fail_to_pass),
        pass_to_pass_broken=broken[:10],
        context_files=result.context_files,
        error=(result.error or "")[:500] or None,
    )


def summary(runs: list[TaskRun]) -> dict[str, float]:
    n = len(runs) or 1
    resolved = [r for r in runs if r.resolved]
    cost = sum(r.cost_usd for r in runs)
    return {
        "tasks": len(runs),
        "resolve_rate": len(resolved) / n,
        "cost_per_task_usd": cost / n,
        "cost_per_resolved_usd": cost / len(resolved) if resolved else 0.0,
        "mean_seconds": sum(r.seconds for r in runs) / n,
        "mean_input_tokens": sum(r.input_tokens for r in runs) / n,
        "mean_output_tokens": sum(r.output_tokens for r in runs) / n,
        "cascaded": sum(len(r.attempts) > 1 for r in runs) / n,
    }


def report(dataset: str, by_mode: dict[str, list[TaskRun]]) -> str:
    lines = [
        f"# Developer Agent on {dataset}: baseline vs. pipeline",
        "",
        "Resolved: every hidden fail-to-pass test and every pass-to-pass test passes, with the "
        "repo's own test files restored.",
        "",
        "| Mode | Tasks | Resolve rate | Cost per task | Cost per resolved | Tokens in / out "
        "per task | Mean time | Cascaded |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for mode, runs in by_mode.items():
        s = summary(runs)
        lines.append(
            f"| {mode} | {s['tasks']:.0f} | {s['resolve_rate']:.0%} | "
            f"${s['cost_per_task_usd']:.4f} | ${s['cost_per_resolved_usd']:.4f} | "
            f"{s['mean_input_tokens']:,.0f} / {s['mean_output_tokens']:,.0f} | "
            f"{s['mean_seconds']:.0f} s | {s['cascaded']:.0%} |"
        )
    lines += ["", "| Task | Mode | Resolved | Outcome | Tiers | Cost | Time |", "| --- " * 7 + "|"]
    for mode, runs in by_mode.items():
        for r in runs:
            lines.append(
                f"| {r.task} | {mode} | {'yes' if r.resolved else 'no'} | {r.outcome} | "
                f"{' → '.join(r.attempts) or '-'} | ${r.cost_usd:.4f} | {r.seconds:.0f} s |"
            )
    return "\n".join(lines) + "\n"


def results_path(dataset: str, mode: str) -> Path:
    return REPORTS / f"developer-{dataset}-{mode}.json"


def load_runs(dataset: str, mode: str) -> list[TaskRun]:
    path = results_path(dataset, mode)
    if not path.exists():
        return []
    return [TaskRun(**r) for r in json.loads(path.read_text())]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default="whiteboard-v1")
    parser.add_argument("--mode", choices=["baseline", "pipeline", "both"], default="both")
    parser.add_argument("--task", action="append", help="only these task ids")
    parser.add_argument("--tier", default="small", help="the baseline's tier")
    parser.add_argument("--budget", type=Decimal, default=Decimal("0.50"), help="USD per run")
    parser.add_argument(
        "--max-tier",
        choices=["small", "medium", "frontier"],
        help="cap the pipeline's tiers (Classifier and cascade) at this one",
    )
    parser.add_argument("--pause", type=int, default=60, help="seconds between runs (quotas)")
    parser.add_argument("--allow-model-calls", action="store_true")
    parser.add_argument("--report-only", action="store_true", help="rebuild the report")
    args = parser.parse_args(argv)

    modes: list[Mode] = ["baseline", "pipeline"] if args.mode == "both" else [args.mode]
    REPORTS.mkdir(exist_ok=True)
    if not args.report_only:
        if not args.allow_model_calls:
            sys.exit("this eval calls the coding models; pass --allow-model-calls")
        configure_telemetry(api_settings(), service_name="sfai-evals")
        from sfai_api.db import get_engine  # only when running

        ensure_eval_tenant(get_engine())
        target = load_target(args.dataset)
        expected = load_expected(args.dataset)
        tasks = [t for t in load_tasks(args.dataset) if not args.task or t.id in args.task]
        for mode in modes:
            done = {r.task: r for r in load_runs(args.dataset, mode)}
            for i, task in enumerate(tasks):
                if i or mode != modes[0]:
                    time.sleep(args.pause)
                run = run_task(
                    task,
                    args.dataset,
                    target,
                    expected[task.id],
                    mode,
                    args.tier,
                    args.budget,
                    args.max_tier,
                )
                done[task.id] = run
                print(
                    f"{task.id} {mode}: {run.outcome}, resolved={run.resolved}, "
                    f"tiers={run.attempts}, ${run.cost_usd:.4f}, {run.seconds:.0f}s",
                    flush=True,
                )
                ordered = sorted(done.values(), key=lambda r: r.task)
                results_path(args.dataset, mode).write_text(
                    json.dumps([asdict(r) for r in ordered], indent=2)
                )
    loaded = {m: load_runs(args.dataset, m) for m in ("baseline", "pipeline")}
    by_mode = {m: runs for m, runs in loaded.items() if runs}
    (REPORTS / f"developer-{args.dataset}.md").write_text(report(args.dataset, by_mode))
    for name, runs in by_mode.items():
        print(name, json.dumps(summary(runs)))
