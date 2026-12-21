"""The Orchestrator's contract (spec §7.4, §9, ADR 13): names, inputs and signals.

The API starts and signals workflows by these names, so it needs no Orchestrator code.
"""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from sfai_schemas.work_item import WorkItemState

TASK_QUEUE = "sfai-workitems"
WORKFLOW = "WorkItemWorkflow"


def workflow_id(workitem_id: UUID) -> str:
    return f"workitem-{workitem_id}"


class Signal:
    """Signal names of the Work Item workflow."""

    APPROVE_SCOPE = "approve_scope"
    QA_VERDICT = "qa_verdict"
    REQUEST_CHANGES = "request_changes"
    MERGED = "merged"
    ACCEPTED = "accepted"
    CANCEL = "cancel"


class WorkflowInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workitem_id: UUID
    tenant_id: UUID
    # Dev↔QA iterations before a human takes over (spec §9: N = 3).
    max_iterations: Annotated[int, Field(ge=1, le=10)] = 3
    # Wall clock for one Developer run, the cascade's second try included (spec §7.4).
    developer_timeout_s: Annotated[int, Field(ge=60)] = 75 * 60
    # Spec §7.4: 20 minutes for a QA run.
    qa_timeout_s: Annotated[int, Field(ge=60)] = 20 * 60
    # Who gives the verdict: the QA Agent, or a person through `sfai-orchestrator qa` (for
    # demos without model calls).
    qa: Literal["agent", "human"] = "agent"
    # Both agents on this tier instead of the one triage picks (demos, quotas; ADR 18).
    tier: Literal["small", "medium", "frontier"] | None = None
    # Demo only (ADR 18): after the first green Developer run, the platform undoes the
    # Developer's code changes on the branch, keeping its tests, so QA has a bug to catch.
    demo_fault: bool = False


class HumanAction(BaseModel):
    """A person's signal: who sent it and, for change requests, what they want."""

    model_config = ConfigDict(extra="forbid")

    by: str
    note: str = ""


S = WorkItemState
# Spec §9, plus `failed` (an error, not a judgement) and the reruns a factory_dev may start
# by hand on an escalated or failed Work Item. `cancelled` is reachable from every open state.
TRANSITIONS: dict[WorkItemState, frozenset[WorkItemState]] = {
    S.draft: frozenset({S.spec_confirmed}),
    S.spec_confirmed: frozenset({S.awaiting_scope_approval, S.developing}),
    S.awaiting_scope_approval: frozenset({S.developing}),
    S.developing: frozenset({S.needs_input, S.qa, S.escalated, S.failed}),
    S.needs_input: frozenset({S.developing}),
    S.qa: frozenset({S.developing, S.escalated, S.pr_ready, S.failed}),
    S.pr_ready: frozenset({S.changes_requested, S.merged}),
    S.changes_requested: frozenset({S.developing, S.escalated}),
    S.merged: frozenset({S.accepted}),
    S.accepted: frozenset({S.done}),
    S.escalated: frozenset({S.developing, S.merged}),
    S.failed: frozenset({S.developing}),
    S.done: frozenset(),
    S.cancelled: frozenset(),
}
TERMINAL = frozenset({S.done, S.cancelled})


def can_move(current: WorkItemState, new: WorkItemState) -> bool:
    if new is S.cancelled:
        return current not in TERMINAL and current is not S.merged and current is not S.accepted
    return new in TRANSITIONS[current]
