"""Audit events. Hash chaining and the append-only table arrive in M3."""

from typing import Any, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict

from sfai_schemas.work_item import TraceId


class AuditEvent(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: int
    tenant_id: UUID
    actor_type: Literal["user", "agent", "system"]
    actor_id: str
    action: str
    target: str
    payload: dict[str, Any]
    trace_id: TraceId
    prev_hash: str
    hash: str
    created_at: AwareDatetime
