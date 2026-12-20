from sfai_evals.classifier_eval import TaskResult, metrics
from sfai_evals.developer_eval import TaskRun, report, summary
from sfai_evals.expander_eval import recall_at


def test_recall_at_k() -> None:
    assert recall_at(["a", "b", "c"], ["b"], 1) == 0
    assert recall_at(["a", "b", "c"], ["b"], 3) == 1
    assert recall_at(["a", "b"], ["a", "z"], 5) == 0.5


def result(label: str, risk: str, complexity: str, final_risk: str, tier: str) -> TaskResult:
    return TaskResult(
        "t", label, risk, True, complexity, final_risk, complexity, final_risk, tier, []
    )


def test_classifier_metrics_count_under_estimation_and_savings() -> None:
    results = [
        result("S", "low", "S", "low", "small"),  # right
        result("M", "low", "S", "low", "small"),  # complexity under-estimated
        result("S", "high", "S", "low", "small"),  # risk missed: the costly mistake
        result("S", "low", "M", "high", "medium"),  # over-estimated: costs, but safe
    ]
    m = metrics(results, {"small": 1.0, "medium": 4.0, "frontier": 10.0})
    assert m["complexity_accuracy"] == 0.5
    assert m["under_estimation_rate"] == 0.5
    assert m["high_risk_recall"] == 0.0
    assert round(m["cost_saved_vs_frontier"], 3) == round(1 - 7 / 40, 3)


def run(task: str, resolved: bool, cost: float, tiers: list[str]) -> TaskRun:
    return TaskRun(task, "pipeline", "collected", resolved, tiers[-1], tiers, cost, 10.0, 1, 1,
                   1 if resolved else 0, 1, [], [])  # fmt: skip


def test_developer_summary_and_report() -> None:
    runs = [run("wb-001", True, 0.02, ["small"]), run("wb-002", False, 0.06, ["small", "medium"])]
    s = summary(runs)
    assert s["resolve_rate"] == 0.5
    assert round(s["cost_per_task_usd"], 3) == 0.04
    assert round(s["cost_per_resolved_usd"], 3) == 0.08
    assert s["cascaded"] == 0.5
    text = report("d", {"pipeline": runs})
    assert "| pipeline | 2 | 50% |" in text and "small → medium" in text
    assert s["mean_input_tokens"] == 1


def test_qa_eval_counts_caught_bugs_and_false_alarms() -> None:
    from sfai_evals.qa_eval import QARun, report, summary

    def run(task: str, case: str, verdict: str | None) -> QARun:
        expected = "fail" if case == "buggy" else "pass"
        return QARun(
            task=task, case=case, outcome="reported" if verdict else "no_report",
            verdict=verdict, correct=verdict == expected, tier="medium", cost_usd=0.0,
            seconds=10, input_tokens=100, output_tokens=10, added_tests=1, failures=[],
        )  # fmt: skip

    runs = [
        run("wb-001", "buggy", "fail"),
        run("wb-001", "fixed", "pass"),
        run("wb-002", "buggy", "pass"),  # missed
        run("wb-002", "fixed", "fail"),  # false alarm
        run("wb-003", "buggy", None),
    ]
    s = summary(runs)
    assert s["catch_rate"] == 1 / 3
    assert s["false_alarm_rate"] == 1 / 2
    assert s["no_verdict_rate"] == 1 / 5
    assert "| wb-002 | buggy | pass | no |" in report("whiteboard-v1", runs)
