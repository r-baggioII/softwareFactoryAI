"""What the workflow and its activities pass each other. Plain data, stored in history."""

from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sfai_schemas import QAReport, RunTier, WorkItemState


class Ref(BaseModel):
    """A Work Item and its tenant: every activity filters by both."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    workitem_id: UUID
    tenant_id: UUID

    def ids(self) -> dict[str, str]:
        return {"workitem_id": str(self.workitem_id), "tenant_id": str(self.tenant_id)}


class Move(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ref: Ref
    to: WorkItemState
    reason: str = ""


class Triage(BaseModel):
    complexity: str
    risk: str
    human_review_required: bool
    needs_scope_approval: bool
    budget_usd: Decimal


class DevInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ref: Ref
    qa_report: QAReport | None = None
    tier: RunTier | None = None  # forced by the workflow's input (ADR 18)


class DevOutcome(BaseModel):
    outcome: str
    green: bool
    next_state: WorkItemState
    iterations: int
    budget_left_usd: Decimal
    error: str | None = None


class QAInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ref: Ref
    preview_url: str | None = None  # on the preview network
    timeout_s: int = 20 * 60
    tier: RunTier | None = None  # forced by the workflow's input (ADR 18)


class Fault(BaseModel):
    """What the demo's fault injection undid (ADR 18)."""

    undone: list[str]
    commit: str | None = None


class QADone(BaseModel):
    outcome: str
    report: QAReport | None = None
    budget_left_usd: Decimal
    error: str | None = None
