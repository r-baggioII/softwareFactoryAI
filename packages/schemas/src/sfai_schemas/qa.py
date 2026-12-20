"""The QA Agent's output artifact (spec §7.6, §10)."""

from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from sfai_schemas.agent_run import RunTier, TestSummary, Usage
from sfai_schemas.work_item import Usd


class CriterionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    status: Literal["pass", "fail", "not_checked"]
    evidence: str = ""


class QAReport(BaseModel):
    """What QA found. On ``fail`` it goes back to the Developer Agent as data, not orders."""

    model_config = ConfigDict(extra="forbid")

    verdict: Literal["pass", "fail"]
    criteria: list[CriterionResult] = []
    failures: Annotated[list[str], Field(max_length=50)] = []
    artifacts: list[str] = []
    cost_usd: Usd = Decimal(0)
    # Who judged: the QA Agent, or a person (a factory_dev, a reviewer asking for changes).
    source: Literal["qa_agent", "human"] = "qa_agent"


class QAOutcome(StrEnum):
    reported = "reported"  # QA judged: the report holds the verdict
    no_report = "no_report"  # the agent finished without a usable report
    timed_out = "timed_out"
    budget_exceeded = "budget_exceeded"
    error = "error"


class QAResult(BaseModel):
    """One QA Agent run (spec §7.6): the report, and how it was reached."""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    outcome: QAOutcome
    report: QAReport | None = None
    model_tier: RunTier
    tests: TestSummary | None = None
    added_tests: list[str] = []  # QA's new test files, pushed to the branch
    reverted: list[str] = []  # what QA changed outside new test files: undone
    commits: list[str] = []
    usage: Usage = Usage()
    error: str | None = None
