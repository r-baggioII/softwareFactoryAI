"""Expander eval (spec §15): recall@k of the files each task's fix touches.

For every task the Expander indexes the task's starting tree and ranks files from the
Spec alone. Recall@k is the share of the task's `relevant_files` in the top k. Each
retriever is also scored alone, to see what each one adds. Embeddings come from the local
model, so this eval costs nothing and runs in CI.
"""

import argparse
import json
import shutil
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import UUID

from sfai_api.db import Tenant, get_engine
from sfai_developer.expander.embedder import Embedder
from sfai_developer.expander.expander import Expander
from sfai_developer.expander.index import Index
from sfai_developer.settings import get_settings
from sqlalchemy.orm import Session

from sfai_evals.dataset import load_target, load_tasks
from sfai_evals.workspace import WORK, starting_tree

EVAL_TENANT = UUID("00000000-0000-4000-8000-0000000000e1")
KS = (1, 3, 5)
RETRIEVERS = ("fused", "semantic", "text", "symbol")
REPORTS = Path(__file__).resolve().parents[2] / "reports"


@dataclass
class TaskRecall:
    task: str
    relevant: list[str]
    top: list[str]
    recall: dict[str, dict[int, float]]


def ensure_eval_tenant(engine: object) -> None:
    with Session(engine) as db:  # type: ignore[arg-type]
        if db.get(Tenant, EVAL_TENANT) is None:
            db.add(Tenant(id=EVAL_TENANT, name="Evals"))
            db.commit()


def recall_at(ranking: list[str], relevant: list[str], k: int) -> float:
    return len(set(ranking[:k]) & set(relevant)) / len(relevant)


def run(dataset: str, only: set[str] | None = None) -> list[TaskRecall]:
    settings = get_settings()
    engine = get_engine()
    ensure_eval_tenant(engine)
    embedder = Embedder(settings.litellm_url, settings.litellm_master_key.get_secret_value())
    expander = Expander(Index(engine, embedder))
    target = load_target(dataset)
    work = WORK / "expander" / dataset
    out: list[TaskRecall] = []
    for task in load_tasks(dataset):
        if only and task.id not in only:
            continue
        tree = work / task.id
        shutil.rmtree(tree, ignore_errors=True)
        starting_tree(task, target, tree)
        r = expander.retrieve(EVAL_TENANT, f"{target.repo}@{dataset}", tree, task.spec)
        rankings = {"fused": r.fused, "semantic": r.semantic, "text": r.text, "symbol": r.symbol}
        recall = {
            name: {k: recall_at(rankings[name], task.relevant_files, k) for k in KS}
            for name in RETRIEVERS
        }
        out.append(TaskRecall(task.id, task.relevant_files, r.fused[:5], recall))
        print(f"{task.id}  R@1 {recall['fused'][1]:.2f}  R@3 {recall['fused'][3]:.2f}  "
              f"top {', '.join(r.fused[:3])}", flush=True)  # fmt: skip
        shutil.rmtree(tree, ignore_errors=True)
    return out


def summarize(results: list[TaskRecall]) -> dict[str, dict[int, float]]:
    n = len(results) or 1
    return {
        name: {k: round(sum(r.recall[name][k] for r in results) / n, 3) for k in KS}
        for name in RETRIEVERS
    }


def report(dataset: str, results: list[TaskRecall]) -> str:
    mean = summarize(results)
    lines = [
        f"# Expander recall@k on {dataset}",
        "",
        f"{len(results)} tasks. Recall@k: share of the files the fix touches that are in the "
        "Expander's top k.",
        "",
        "| Retriever | R@1 | R@3 | R@5 |",
        "| --- | --- | --- | --- |",
    ]
    for name in RETRIEVERS:
        lines.append(f"| {name} | " + " | ".join(f"{mean[name][k]:.2f}" for k in KS) + " |")
    lines += ["", "| Task | Relevant | Top 3 (fused) | R@3 |", "| --- | --- | --- | --- |"]
    for r in results:
        lines.append(
            f"| {r.task} | {', '.join(r.relevant)} | {', '.join(r.top[:3])} | "
            f"{r.recall['fused'][3]:.2f} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default="whiteboard-v1")
    parser.add_argument("--task", action="append", help="only these task ids")
    parser.add_argument(
        "--min-recall-at-3", type=float, default=0.0, help="fail below this mean (CI gate)"
    )
    args = parser.parse_args(argv)
    results = run(args.dataset, set(args.task) if args.task else None)
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / f"expander-{args.dataset}.md").write_text(report(args.dataset, results))
    (REPORTS / f"expander-{args.dataset}.json").write_text(
        json.dumps([asdict(r) for r in results], indent=2)
    )
    mean = summarize(results)
    print(json.dumps(mean))
    if mean["fused"][3] < args.min_recall_at_3:
        sys.exit(f"recall@3 {mean['fused'][3]} is below {args.min_recall_at_3}")
