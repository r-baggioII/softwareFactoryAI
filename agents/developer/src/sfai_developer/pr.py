"""The draft PR text: what was asked, what changed, how it was checked, what it cost."""

from decimal import Decimal

from sfai_schemas import Attempt, Classification, Spec, TestSummary

from sfai_developer.prompt import render_spec


def pr_title(spec: Spec) -> str:
    return f"[AI] {spec.title}"[:256]


def pr_body(
    *,
    spec: Spec,
    workitem_id: str,
    summary: str,
    tests: TestSummary,
    tier: str,
    cost: Decimal,
    trace_url: str,
    changed_files: list[str],
    classification: Classification | None = None,
    attempts: list[Attempt] | None = None,
    context_files: list[str] | None = None,
) -> str:
    if tests.green:
        verdict = f"All {tests.passed} tests pass."
    else:
        shown = "\n".join(f"- {name}" for name in tests.failures[:20])
        verdict = f"**{tests.failed} failing**, {tests.passed} passing:\n\n{shown}"
    files = "\n".join(f"- `{path}`" for path in changed_files) or "- (none)"
    triage = ""
    if classification is not None:
        review = "required" if classification.human_review_required else "not required"
        triage = (
            f"| Classification | complexity {classification.complexity.value}, "
            f"risk {classification.risk.value}, human review {review} |\n"
            f"| Why | {classification.rationale} |\n"
        )
    if attempts and len(attempts) > 1:
        steps = " → ".join(
            f"{a.tier} ({'green' if a.tests and a.tests.green else a.outcome.value})"
            for a in attempts
        )
        triage += f"| Attempts | {steps} |\n"
    restored = sorted({path for a in attempts or [] for path in a.restored_tests})
    if restored:
        triage += (
            "| Existing tests restored | the agent changed "
            f"{', '.join(f'`{p}`' for p in restored)}; the tests ran on the base's version |\n"
        )
    if context_files:
        triage += f"| Context given | {', '.join(f'`{p}`' for p in context_files)} |\n"
    return f"""Draft opened by the Software Factory Developer Agent. A human must review it;
agents cannot merge.

## Request

```text
{render_spec(spec)}
```

## What the agent says it did

{summary or "(no summary)"}

## Files changed

{files}

## Tests

{verdict}

## Run

| | |
| --- | --- |
| Work Item | `{workitem_id}` |
| Model tier | `{tier}` |
| Cost | ${cost:.4f} |
| Trace | {trace_url} |
{triage}"""
