"""The QA Agent's output artifact (spec §7.6, §10)."""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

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
