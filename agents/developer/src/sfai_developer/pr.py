"""The draft PR text: what was asked, what changed, how it was checked, what it cost."""

from decimal import Decimal

from sfai_schemas import Spec, TestSummary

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
) -> str:
    if tests.green:
        verdict = f"All {tests.passed} tests pass."
    else:
        shown = "\n".join(f"- {name}" for name in tests.failures[:20])
        verdict = f"**{tests.failed} failing**, {tests.passed} passing:\n\n{shown}"
    files = "\n".join(f"- `{path}`" for path in changed_files) or "- (none)"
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
"""
