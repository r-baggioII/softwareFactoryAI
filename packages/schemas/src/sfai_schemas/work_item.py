"""The Work Item: one Spec plus its state, budget, branch, PR and trace."""

from decimal import Decimal
from enum import StrEnum
from typing import Annotated
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from sfai_schemas.classification import Classification
from sfai_schemas.spec import Spec

TraceId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
Usd = Annotated[Decimal, Field(ge=0)]


class WorkItemState(StrEnum):
    draft = "draft"
    spec_confirmed = "spec_confirmed"
    awaiting_scope_approval = "awaiting_scope_approval"
    developing = "developing"
    needs_input = "needs_input"
    qa = "qa"
    pr_ready = "pr_ready"
    changes_requested = "changes_requested"
    merged = "merged"
    accepted = "accepted"
    done = "done"
    escalated = "escalated"
    cancelled = "cancelled"
    failed = "failed"


class WorkItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    repo: str
    created_by: UUID
    state: WorkItemState
    spec: Spec
    spec_version: Annotated[int, Field(ge=1)]
    classification: Classification | None = None
    branch: str | None = None
    pr_url: str | None = None
    preview_url: str | None = None
    iterations: Annotated[int, Field(ge=0)] = 0
    budget_usd: Usd
    spent_usd: Usd = Decimal(0)
    trace_id: TraceId
    created_at: AwareDatetime
    updated_at: AwareDatetime


class WorkItemCreate(BaseModel):
    """Body of ``POST /workitems``.

    Tenant and author are absent on purpose: they come from the auth token only.
    """

    model_config = ConfigDict(extra="forbid")

    repo: Annotated[str, StringConstraints(pattern=r"^[\w.-]+/[\w.-]+$")]
    spec: Spec
