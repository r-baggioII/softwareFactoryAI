"""One run of an agent on a Work Item, and what the Developer Agent hands back (§10)."""

from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from sfai_schemas.classification import Classification

Usd = Annotated[Decimal, Field(ge=0)]
RunTier = Literal["small", "medium", "frontier", "classifier"]


class AgentKind(StrEnum):
    developer = "developer"
    qa = "qa"


class RunOutcome(StrEnum):
    """How a run ended. Only ``pushed`` leaves a branch for review."""

    pushed = "pushed"
    collected = "collected"  # eval runs: the change comes back as a patch, nothing is pushed
    no_changes = "no_changes"
    rejected = "rejected"  # the Git proxy refused the push (ref or blocked path)
    timed_out = "timed_out"
    budget_exceeded = "budget_exceeded"
    error = "error"


class TestSummary(BaseModel):
    __test__ = False  # not a pytest class
    model_config = ConfigDict(extra="forbid")

    passed: Annotated[int, Field(ge=0)]
    failed: Annotated[int, Field(ge=0)]
    failures: list[str] = []

    @property
    def green(self) -> bool:
        return self.failed == 0 and self.passed > 0


class Usage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_tokens: Annotated[int, Field(ge=0)] = 0
    output_tokens: Annotated[int, Field(ge=0)] = 0
    cost_usd: Usd = Decimal(0)


class Attempt(BaseModel):
    """One executor attempt. The cascade (§7.5) makes a second one on the next tier."""

    model_config = ConfigDict(extra="forbid")

    tier: RunTier
    outcome: RunOutcome
    tests: TestSummary | None = None
    # Existing test files the agent changed or deleted; the runner put them back before the
    # tests ran (ADR 11).
    restored_tests: list[str] = []
    usage: Usage = Usage()
    error: str | None = None


class DeveloperResult(BaseModel):
    """The Developer Agent's output artifact."""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    outcome: RunOutcome
    branch: str | None = None
    commits: list[str] = []
    pr_url: str | None = None
    summary: str = ""
    changed_files: list[str] = []
    tests: TestSummary | None = None
    usage: Usage = Usage()
    classification: Classification | None = None
    # The tier of the attempt that produced the result; see ``attempts`` for all of them.
    model_tier: RunTier
    attempts: list[Attempt] = []
    context_files: list[str] = []
    # Eval runs only: the change as a unified diff against the starting tree.
    patch: str | None = None
    error: str | None = None


class AgentRun(BaseModel):
    """A row of ``agent_runs``."""

    model_config = ConfigDict(from_attributes=True, protected_namespaces=())

    id: UUID
    workitem_id: UUID
    tenant_id: UUID
    agent: AgentKind
    iteration: Annotated[int, Field(ge=1)]
    model_tier: RunTier
    outcome: RunOutcome | None = None
    result: DeveloperResult | None = None
    cost_usd: Usd = Decimal(0)
    started_at: AwareDatetime
    finished_at: AwareDatetime | None = None
