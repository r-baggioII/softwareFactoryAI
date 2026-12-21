"""What the portal shows of an agent run (ADR 21): enough for the client, nothing secret."""

from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict

from sfai_schemas.agent_run import TestSummary, Usd
from sfai_schemas.qa import CriterionResult


class AgentRunSummary(BaseModel):
    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    id: UUID
    agent: Literal["developer", "qa"]
    iteration: int
    model_tier: str
    outcome: str | None = None  # None while it runs
    cost_usd: Usd
    started_at: AwareDatetime
    finished_at: AwareDatetime | None = None
    tests: TestSummary | None = None
    summary: str = ""  # the Developer's account of its change
    verdict: Literal["pass", "fail"] | None = None  # QA's
    criteria: list[CriterionResult] = []  # QA's evidence, criterion by criterion
    failures: list[str] = []
