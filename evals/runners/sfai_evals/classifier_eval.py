"""Classifier eval (spec §15): accuracy, under-estimation and cost saved, on the labels of
the dataset's tasks. Uses the `classifier` tier (local model, Groq as fallback): free.

- accuracy: complexity and risk against the labels;
- under-estimation: complexity below the label, or risk `low` when the label is `high`.
  This is the costly mistake: too weak a model, or no human review where one is needed;
- cost saved: model price of the chosen tiers against sending everything to `frontier`.
"""

import argparse
import json
import sys
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx
from sfai_developer.classifier import Classifier, combine
from sfai_developer.risk_rules import check
from sfai_developer.settings import get_settings
from sfai_schemas import Classification, Complexity

from sfai_evals.dataset import load_tasks

REPORTS = Path(__file__).resolve().parents[2] / "reports"
ORDER = {Complexity.S: 0, Complexity.M: 1, Complexity.L: 2}


@dataclass
class TaskResult:
    task: str
    label_complexity: str
    label_risk: str
    model_answered: bool
    model_complexity: str | None
    model_risk: str | None
    complexity: str
    risk: str
    tier: str
    rules: list[str]


def tier_prices(base_url: str, key: str) -> dict[str, float]:
    """Input price per token of each tier, from LiteLLM; 0 when it has none."""
    r = httpx.get(f"{base_url}/model/info", headers={"Authorization": f"Bearer {key}"}, timeout=30)
    r.raise_for_status()
    prices: dict[str, float] = {}
    for m in r.json()["data"]:
        info = m.get("model_info") or {}
        prices[m["model_name"]] = float(info.get("input_cost_per_token") or 0)
    return prices


def run(dataset: str) -> list[TaskResult]:
    s = get_settings()
    classifier = Classifier(s.litellm_url, s.litellm_master_key.get_secret_value())
    out: list[TaskResult] = []
    for task in load_tasks(dataset):
        answer = classifier.ask(task.spec, None)
        hits = check(task.spec)
        final: Classification = combine(answer, hits)
        out.append(
            TaskResult(
                task=task.id,
                label_complexity=task.labels.complexity.value,
                label_risk=task.labels.risk.value,
                model_answered=answer is not None,
                model_complexity=answer.complexity.value if answer else None,
                model_risk=answer.risk.value if answer else None,
                complexity=final.complexity.value,
                risk=final.risk.value,
                tier=final.model_tier,
                rules=[h.rule for h in hits],
            )
        )
        r = out[-1]
        print(f"{r.task}  label {r.label_complexity}/{r.label_risk}  "
              f"model {r.model_complexity}/{r.model_risk}  final {r.complexity}/{r.risk}",
              flush=True)  # fmt: skip
    return out


def metrics(results: list[TaskResult], prices: dict[str, float]) -> dict[str, float]:
    n = len(results) or 1
    under = sum(
        1
        for r in results
        if ORDER[Complexity(r.complexity)] < ORDER[Complexity(r.label_complexity)]
        or (r.label_risk == "high" and r.risk == "low")
    )
    high = [r for r in results if r.label_risk == "high"]
    frontier = prices.get("frontier", 0) * len(results)
    chosen = sum(prices.get(r.tier, 0) for r in results)
    return {
        "tasks": len(results),
        "model_answered": sum(r.model_answered for r in results) / n,
        "complexity_accuracy": sum(r.complexity == r.label_complexity for r in results) / n,
        "risk_accuracy": sum(r.risk == r.label_risk for r in results) / n,
        "model_risk_accuracy": sum(r.model_risk == r.label_risk for r in results) / n,
        "high_risk_recall": (sum(r.risk == "high" for r in high) / len(high)) if high else 1.0,
        "under_estimation_rate": under / n,
        "cost_saved_vs_frontier": (1 - chosen / frontier) if frontier else 0.0,
    }


def confusion(results: list[TaskResult], label: str, pred: str, values: list[str]) -> list[str]:
    counts = Counter((getattr(r, label), getattr(r, pred)) for r in results)
    rows = ["| label \\ predicted | " + " | ".join(values) + " |", "|---" * (len(values) + 1) + "|"]
    for v in values:
        rows.append(f"| {v} | " + " | ".join(str(counts[(v, p)]) for p in values) + " |")
    return rows


def report(dataset: str, results: list[TaskResult], m: dict[str, float]) -> str:
    lines = [
        f"# Classifier on {dataset}",
        "",
        "Model: the `classifier` tier. Final answer: the model's, with risk raised by the "
        "deterministic rules.",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        *(f"| {k} | {v:.2f} |" if isinstance(v, float) else f"| {k} | {v} |" for k, v in m.items()),
        "",
        "Complexity:",
        "",
        *confusion(results, "label_complexity", "complexity", ["S", "M", "L"]),
        "",
        "Risk:",
        "",
        *confusion(results, "label_risk", "risk", ["low", "high"]),
        "",
        "| Task | Label | Model | Final | Rules |",
        "| --- | --- | --- | --- | --- |",
    ]
    for r in results:
        lines.append(
            f"| {r.task} | {r.label_complexity}/{r.label_risk} | "
            f"{r.model_complexity or '-'}/{r.model_risk or '-'} | {r.complexity}/{r.risk} | "
            f"{', '.join(r.rules)} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default="whiteboard-v1")
    parser.add_argument("--min-high-risk-recall", type=float, default=0.0, help="CI gate")
    args = parser.parse_args(argv)
    s = get_settings()
    results = run(args.dataset)
    prices = tier_prices(s.litellm_url, s.litellm_master_key.get_secret_value())
    m = metrics(results, prices)
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / f"classifier-{args.dataset}.md").write_text(report(args.dataset, results, m))
    (REPORTS / f"classifier-{args.dataset}.json").write_text(
        json.dumps({"metrics": m, "tasks": [asdict(r) for r in results]}, indent=2)
    )
    print(json.dumps(m))
    if m["high_risk_recall"] < args.min_high_risk_recall:
        sys.exit(f"high-risk recall {m['high_risk_recall']} is below {args.min_high_risk_recall}")
