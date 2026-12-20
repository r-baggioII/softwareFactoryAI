"""The audit log (spec §7.10, ADR 12): append-only, one hash chain per tenant.

``record`` adds an event in the caller's transaction, so it is committed with the change it
describes or not at all. ``verify`` recomputes a tenant's chain.
"""

import hashlib
import json
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from sfai_schemas import AuditEvent
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from sfai_api.db import AuditEventRow, get_engine

GENESIS = "0" * 64
ActorType = Literal["user", "agent", "system"]


def canonical(value: Any) -> str:
    """The one JSON text a value hashes as: sorted keys, no spaces, UTF-8."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def _plain(value: Any) -> Any:
    """JSON values that come back from JSONB unchanged: floats become text (JSONB would
    rewrite ``1e20`` as an integer), anything else that is not JSON becomes text too."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if value is None or isinstance(value, (bool, int, str)):
        return value
    return str(value)


def event_hash(
    *,
    tenant_id: UUID,
    actor_type: str,
    actor_id: str,
    action: str,
    target: str,
    payload: dict[str, Any],
    trace_id: str,
    created_at: datetime,
    prev_hash: str,
) -> str:
    body = {
        "tenant_id": str(tenant_id),
        "actor_type": actor_type,
        "actor_id": actor_id,
        "action": action,
        "target": target,
        "payload": payload,
        "trace_id": trace_id,
        "created_at": created_at.astimezone(UTC).isoformat(timespec="microseconds"),
        "prev_hash": prev_hash,
    }
    return hashlib.sha256(canonical(body).encode()).hexdigest()


def _lock(session: Session, tenant_id: UUID) -> None:
    """Serialise appends per tenant until the transaction ends."""
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"audit:{tenant_id}"},
    )


def record(
    session: Session,
    *,
    tenant_id: UUID,
    actor_type: ActorType,
    actor_id: str,
    action: str,
    target: str,
    trace_id: str,
    payload: dict[str, Any] | None = None,
) -> AuditEventRow:
    """Append an event to the tenant's chain. The caller commits."""
    _lock(session, tenant_id)
    prev = session.scalar(
        select(AuditEventRow.hash)
        .where(AuditEventRow.tenant_id == tenant_id)
        .order_by(AuditEventRow.id.desc())
        .limit(1)
    )
    # Stored as hashed, in values JSONB keeps as they are, so verify recomputes the same.
    clean: dict[str, Any] = _plain(payload or {})
    # Microseconds are what Postgres keeps.
    created_at = datetime.now(UTC)
    row = AuditEventRow(
        tenant_id=tenant_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action=action,
        target=target,
        payload=clean,
        trace_id=trace_id,
        created_at=created_at,
        prev_hash=prev or GENESIS,
    )
    row.hash = event_hash(
        tenant_id=tenant_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action=action,
        target=target,
        payload=clean,
        trace_id=trace_id,
        created_at=created_at,
        prev_hash=row.prev_hash,
    )
    session.add(row)
    session.flush()
    return row


@dataclass(frozen=True)
class ChainCheck:
    tenant_id: UUID
    events: int
    broken_at: int | None = None
    reason: str | None = None

    @property
    def ok(self) -> bool:
        return self.broken_at is None


def verify(session: Session, tenant_id: UUID, *, batch: int = 1000) -> ChainCheck:
    """Recompute the tenant's chain, oldest first. Stops at the first broken link."""
    prev = GENESIS
    count = 0
    last_id = 0
    while True:
        rows = session.scalars(
            select(AuditEventRow)
            .where(AuditEventRow.tenant_id == tenant_id, AuditEventRow.id > last_id)
            .order_by(AuditEventRow.id)
            .limit(batch)
        ).all()
        if not rows:
            return ChainCheck(tenant_id, count)
        for row in rows:
            if row.prev_hash != prev:
                return ChainCheck(tenant_id, count, row.id, "prev_hash does not match")
            expected = event_hash(
                tenant_id=row.tenant_id,
                actor_type=row.actor_type,
                actor_id=row.actor_id,
                action=row.action,
                target=row.target,
                payload=row.payload,
                trace_id=row.trace_id,
                created_at=row.created_at,
                prev_hash=row.prev_hash,
            )
            if row.hash != expected:
                return ChainCheck(tenant_id, count, row.id, "hash does not match the row")
            prev = row.hash
            count += 1
            last_id = row.id


def events_for(session: Session, tenant_id: UUID, target: str) -> list[AuditEvent]:
    """A target's events, oldest first, for this tenant only."""
    rows = session.scalars(
        select(AuditEventRow)
        .where(AuditEventRow.tenant_id == tenant_id, AuditEventRow.target == target)
        .order_by(AuditEventRow.id)
    ).all()
    return [AuditEvent.model_validate(row) for row in rows]


def tenants_with_events(session: Session) -> list[UUID]:
    return list(session.scalars(select(AuditEventRow.tenant_id).group_by(AuditEventRow.tenant_id)))


def verify_main() -> None:
    """`sfai-audit-verify`: check every tenant's chain; exit 1 if one is broken."""
    broken = 0
    with Session(get_engine()) as session:
        for tenant_id in tenants_with_events(session):
            check = verify(session, tenant_id)
            if check.ok:
                print(f"{tenant_id}: {check.events} events, chain intact")
            else:
                broken += 1
                print(f"{tenant_id}: BROKEN at event {check.broken_at}: {check.reason}")
        total = session.scalar(select(func.count()).select_from(AuditEventRow))
    print(f"{total} events checked")
    sys.exit(1 if broken else 0)
