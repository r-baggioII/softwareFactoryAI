"""Work Item state changes: checked against spec §9 and written to the audit log."""

from typing import Any

from sfai_schemas import WorkItemState, can_move
from sqlalchemy.orm import Session

from sfai_api import audit
from sfai_api.audit import ActorType
from sfai_api.db import WorkItemRow


class TransitionError(ValueError):
    pass


def change_state(
    session: Session,
    item: WorkItemRow,
    new: WorkItemState,
    *,
    actor_type: ActorType,
    actor_id: str,
    reason: str = "",
    check: bool = True,
    **details: Any,
) -> None:
    """Move the Work Item in the caller's transaction, with its audit event."""
    old = WorkItemState(item.state)
    if check and not can_move(old, new):
        raise TransitionError(f"a Work Item cannot go from {old} to {new}")
    item.state = new.value
    payload: dict[str, Any] = {"from": old.value, "to": new.value, **details}
    if reason:
        payload["reason"] = reason
    audit.record(
        session,
        tenant_id=item.tenant_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action="workitem.state_changed",
        target=f"workitem:{item.id}",
        trace_id=item.trace_id,
        payload=payload,
    )
