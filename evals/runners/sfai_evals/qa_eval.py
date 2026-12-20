"""QA Agent eval (spec §19 M3: "QA catches injected bugs"; ADR 15).

Each task gives QA two trees, one commit each and no history, with the task's Spec:

- **buggy**: the starting tree (the task's injected bug or missing feature). QA must fail it.
- **fixed**: the base commit, the reference solution. QA must pass it.

QA sees the Spec, the tree and a preview of it: never the hidden tests or the setup. It runs
as in the factory (its own sandbox, Playwright MCP on the preview), on a local repository,
and pushes nothing. It calls coding models: it refuses to run without `--allow-model-calls`.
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

from sfai_api.dev import WHITEABORD_PREVIEW
from sfai_api.settings import get_settings as api_settings
from sfai_api.telemetry import configure_telemetry
from sfai_developer.llm_keys import LiteLLM
from sfai_developer.settings import get_settings as developer_settings
from sfai_orchestrator.preview import Previews, PreviewSettings
from sfai_orchestrator.settings import ROOT
from sfai_orchestrator.settings import get_settings as orchestrator_settings
from sfai_qa.run import QAAgent, QARequest
from sfai_schemas import RunTier

from sfai_evals.dataset import EvalTask, Target, load_target, load_tasks
from sfai_evals.expander_eval import EVAL_TENANT, REPORTS
from sfai_evals.workspace import WORK, reference_tree, starting_tree

Case = Literal["buggy", "fixed"]
EXPECTED: dict[Case, str] = {"buggy": "fail", "fixed": "pass"}


@dataclass
class QARun:
    task: str
    case: str
    outcome: str
    verdict: str | None
    correct: bool
    tier: str
    cost_usd: float
    seconds: float
    input_tokens: int
    output_tokens: int
    added_tests: int
    failures: list[str]
    error: str | None = None


def _archive(tree: Path) -> tuple[bytes, str]:
    sha = subprocess.run(  # noqa: S603
        ["git", "-C", str(tree), "rev-parse", "HEAD"],  # noqa: S607
        check=True, capture_output=True, text=True,
    ).stdout.strip()  # fmt: skip
    data = subprocess.run(  # noqa: S603
        ["git", "-C", str(tree), "archive", "--format=tar", sha],  # noqa: S607
        check=True, capture_output=True,
    ).stdout  # fmt: skip
    return data, sha


def run_case(
    task: EvalTask, target: Target, case: Case, tier: RunTier, budget: Decimal, qa: QAAgent
) -> QARun:
    work = WORK / "qa" / f"{task.id}-{case}"
    shutil.rmtree(work, ignore_errors=True)
    tree = work / "tree"
    (starting_tree if case == "buggy" else reference_tree)(task, target, tree)
    settings = orchestrator_settings()
    previews = Previews(
        PreviewSettings(
            image=settings.preview_image,
            network=settings.preview_network,
            directory=settings.preview_dir,
            tools=ROOT / "platform" / "preview",
            gateway=settings.preview_gateway,
            public_url=settings.preview_public_url,
        ),
        archive=lambda repo, branch: _archive(tree),
    )
    workitem = uuid4()
    started = time.monotonic()
    try:
        preview = previews.deploy(workitem, target.repo, "local", WHITEABORD_PREVIEW)
        result = qa.run(
            QARequest(
                workitem_id=workitem,
                tenant_id=EVAL_TENANT,
                repo=target.repo,
                base_branch="main",
                tests=target.tests,
                spec=task.spec,
                tier=tier,
                budget_usd=budget,
                trace_id=secrets.token_hex(16),
                preview_url=preview.internal_url,
                local_repo=tree,
            )
        )
    finally:
        previews.remove(workitem)
        shutil.rmtree(work, ignore_errors=True)
    verdict = result.report.verdict if result.report else None
    return QARun(
        task=task.id,
        case=case,
        outcome=result.outcome.value,
        verdict=verdict,
        correct=verdict == EXPECTED[case],
        tier=tier,
        cost_usd=float(result.usage.cost_usd),
        seconds=round(time.monotonic() - started, 1),
        input_tokens=result.usage.input_tokens,
        output_tokens=result.usage.output_tokens,
        added_tests=len(result.added_tests),
        failures=(result.report.failures if result.report else [])[:5],
        error=(result.error or "")[:500] or None,
    )


def summary(runs: list[QARun]) -> dict[str, float]:
    buggy = [r for r in runs if r.case == "buggy"]
    fixed = [r for r in runs if r.case == "fixed"]
    n = len(runs) or 1
    return {
        "runs": len(runs),
        # The "done when": injected bugs caught.
        "catch_rate": sum(r.verdict == "fail" for r in buggy) / (len(buggy) or 1),
        "false_alarm_rate": sum(r.verdict == "fail" for r in fixed) / (len(fixed) or 1),
        "no_verdict_rate": sum(r.verdict is None for r in runs) / n,
        "cost_per_run_usd": sum(r.cost_usd for r in runs) / n,
        "mean_seconds": sum(r.seconds for r in runs) / n,
        "mean_input_tokens": sum(r.input_tokens for r in runs) / n,
    }


def report(dataset: str, runs: list[QARun]) -> str:
    s = summary(runs)
    lines = [
        f"# QA Agent on {dataset}",
        "",
        "Buggy: the task's starting tree, which QA must fail. Fixed: the reference solution,",
        "which QA must pass.",
        "",
        "| Runs | Bugs caught | False alarms | No verdict | Cost per run | Mean time |",
        "| --- | --- | --- | --- | --- | --- |",
        f"| {s['runs']:.0f} | {s['catch_rate']:.0%} | {s['false_alarm_rate']:.0%} | "
        f"{s['no_verdict_rate']:.0%} | ${s['cost_per_run_usd']:.4f} | {s['mean_seconds']:.0f} s |",
        "",
        "| Task | Case | Verdict | Correct | Outcome | Tests added | Cost | Time |",
        "| --- " * 8 + "|",
    ]
    for r in runs:
        lines.append(
            f"| {r.task} | {r.case} | {r.verdict or '-'} | {'yes' if r.correct else 'no'} | "
            f"{r.outcome} | {r.added_tests} | ${r.cost_usd:.4f} | {r.seconds:.0f} s |"
        )
    return "\n".join(lines) + "\n"


def results_path(dataset: str) -> Path:
    return REPORTS / f"qa-{dataset}.json"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default="whiteboard-v1")
    parser.add_argument("--task", action="append", help="only these task ids")
    parser.add_argument("--case", choices=["buggy", "fixed", "both"], default="both")
    parser.add_argument("--tier", choices=["small", "medium", "frontier"], default="small")
    parser.add_argument("--budget", type=Decimal, default=Decimal("0.50"), help="USD per run")
    parser.add_argument("--pause", type=int, default=60, help="seconds between runs (quotas)")
    parser.add_argument("--allow-model-calls", action="store_true")
    parser.add_argument("--report-only", action="store_true", help="rebuild the report")
    args = parser.parse_args(argv)

    REPORTS.mkdir(exist_ok=True)
    path = results_path(args.dataset)
    done = (
        {(r["task"], r["case"]): QARun(**r) for r in json.loads(path.read_text())}
        if (path.exists())
        else {}
    )
    if not args.report_only:
        if not args.allow_model_calls:
            sys.exit("this eval calls the coding models; pass --allow-model-calls")
        configure_telemetry(api_settings(), service_name="sfai-evals")
        dev = developer_settings()
        qa = QAAgent(
            dev,
            llm=LiteLLM(dev.litellm_url, dev.litellm_master_key.get_secret_value()),
            proxy=None,
            preview_network=orchestrator_settings().preview_network,
        )
        target = load_target(args.dataset)
        tasks = [t for t in load_tasks(args.dataset) if not args.task or t.id in args.task]
        cases: list[Case] = ["buggy", "fixed"] if args.case == "both" else [args.case]
        first = True
        for task in tasks:
            for case in cases:
                if not first:
                    time.sleep(args.pause)  # one sandbox at a time, and the free quotas
                first = False
                run = run_case(task, target, case, args.tier, args.budget, qa)
                done[(task.id, case)] = run
                print(
                    f"{task.id} {case}: {run.outcome}, verdict={run.verdict}, "
                    f"correct={run.correct}, ${run.cost_usd:.4f}, {run.seconds:.0f}s",
                    flush=True,
                )
                ordered = sorted(done.values(), key=lambda r: (r.task, r.case))
                path.write_text(json.dumps([asdict(r) for r in ordered], indent=2))
    runs = sorted(done.values(), key=lambda r: (r.task, r.case))
    (REPORTS / f"qa-{args.dataset}.md").write_text(report(args.dataset, runs))
    print(json.dumps(summary(runs)))
