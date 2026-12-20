"""Read the QA Agent's report and combine it with the test run into a verdict."""

import json
import re

from pydantic import BaseModel, ValidationError
from sfai_schemas import CriterionResult, QAReport, Spec, TestSummary

_BLOCK = re.compile(r"```json\s*(\{.*?\})\s*```", re.DOTALL)


class _Said(BaseModel):
    criteria: list[CriterionResult] = []
    failures: list[str] = []


def parse_said(text: str) -> _Said | None:
    """The last JSON block of the agent's final message, or None."""
    for block in reversed(_BLOCK.findall(text)):
        try:
            return _Said.model_validate(json.loads(block))
        except (json.JSONDecodeError, ValidationError):
            continue
    return None


def verdict(spec: Spec, said: _Said, tests: TestSummary) -> QAReport:
    """Pass only if every criterion was seen to pass and the whole suite is green.

    A criterion the agent did not report counts as not checked, which fails: QA must show
    each one works, not only find nothing wrong.
    """
    by_id = {c.id: c for c in said.criteria}
    criteria = [
        by_id.get(c.id) or CriterionResult(id=c.id, status="not_checked", evidence="not reported")
        for c in spec.acceptance_criteria
    ]
    failures = [f[:500] for f in said.failures[:20]]
    failures += [f"test fails: {name}" for name in tests.failures[:20]]
    failures += [f"{c.id} {c.status}: {c.evidence[:300]}" for c in criteria if c.status != "pass"]
    ok = all(c.status == "pass" for c in criteria) and tests.green
    return QAReport(
        verdict="pass" if ok else "fail",
        criteria=criteria,
        failures=list(dict.fromkeys(failures))[:50],
    )
