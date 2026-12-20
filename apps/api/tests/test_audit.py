"""The audit log: one hash chain per tenant, append only (ADR 12)."""

import threading
from decimal import Decimal
from uuid import UUID

import pytest
from sfai_api import audit
from sfai_api.db import AuditEventRow, get_engine
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

BODY = {
    "repo": "acme/shop",
    "spec": {
        "type": "bug",
        "title": "Total is wrong",
        "description": "The cart total ignores the discount.",
        "acceptance_criteria": [{"id": "AC1", "then": "the total includes the discount"}],
        "reproduction_steps": ["Add an item"],
    },
}

TRACE = "ab" * 16


def _record(session: Session, tenant: UUID, action: str, **payload: object) -> AuditEventRow:
    return audit.record(
        session,
        tenant_id=tenant,
        actor_type="system",
        actor_id="test",
        action=action,
        target="workitem:x",
        trace_id=TRACE,
        payload=payload,
    )


def test_events_chain_per_tenant(client, tenant, other_tenant) -> None:
    with Session(get_engine()) as session:
        first = _record(session, tenant, "a", n=1)
        mine = _record(session, tenant, "b", n=2)
        theirs = _record(session, other_tenant, "c", n=3)
        session.commit()
        assert first.prev_hash == audit.GENESIS
        assert mine.prev_hash == first.hash
        assert theirs.prev_hash == audit.GENESIS  # a chain of its own
        assert audit.verify(session, tenant).events == 2
        assert audit.verify(session, other_tenant).ok


def test_payload_values_hash_the_same_after_storage(client, tenant) -> None:
    with Session(get_engine()) as session:
        row = _record(session, tenant, "x", big=1e20, cost=Decimal("0.0123"), nested={"z": [1.5]})
        session.commit()
        assert row.payload == {"big": "1e+20", "cost": "0.0123", "nested": {"z": ["1.5"]}}
        session.expire_all()
        assert audit.verify(session, tenant).ok


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_events SET action = 'forged' WHERE tenant_id = :t",
        "DELETE FROM audit_events WHERE tenant_id = :t",
        "TRUNCATE audit_events",
    ],
)
def test_the_table_refuses_changes(client, tenant, statement: str) -> None:
    with Session(get_engine()) as session:
        _record(session, tenant, "kept")
        session.commit()
        with pytest.raises(DBAPIError, match="append-only"):
            session.execute(text(statement), {"t": tenant})
        session.rollback()
        assert audit.verify(session, tenant).events == 1


def test_verify_finds_a_tampered_row(client, tenant) -> None:
    with Session(get_engine()) as session:
        _record(session, tenant, "a")
        target = _record(session, tenant, "b", amount=1)
        _record(session, tenant, "c")
        session.commit()
        # Someone who can switch the trigger off edits a row: the chain shows it. All in one
        # transaction that is rolled back, so the table stays as it was.
        session.execute(
            text("ALTER TABLE audit_events DISABLE TRIGGER audit_events_no_update_delete")
        )
        session.execute(
            text("UPDATE audit_events SET payload = '{\"amount\": 1000}' WHERE id = :id"),
            {"id": target.id},
        )
        session.expire_all()
        check = audit.verify(session, tenant)
        assert (check.ok, check.broken_at, check.events) == (False, target.id, 1)
        session.rollback()
        assert audit.verify(session, tenant).ok


def test_concurrent_appends_keep_one_chain(client, tenant) -> None:
    def append(worker: int) -> None:
        for i in range(5):
            with Session(get_engine()) as session:
                _record(session, tenant, f"w{worker}-{i}")
                session.commit()

    threads = [threading.Thread(target=append, args=(w,)) for w in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    with Session(get_engine()) as session:
        assert audit.verify(session, tenant).events == 20
        prevs = session.scalars(
            select(AuditEventRow.prev_hash).where(AuditEventRow.tenant_id == tenant)
        ).all()
        assert len(set(prevs)) == 20  # no fork: each event follows a different one


def test_creating_a_work_item_is_audited(client, tenant, other_tenant, auth) -> None:
    created = client.post("/workitems", json=BODY, headers=auth(tenant)).json()
    events = client.get(f"/workitems/{created['id']}/audit", headers=auth(tenant)).json()
    assert [e["action"] for e in events] == ["workitem.created"]
    assert events[0]["actor_type"] == "user"
    assert events[0]["trace_id"] == created["trace_id"]
    assert events[0]["payload"] == {"repo": "acme/shop", "type": "bug", "state": "draft"}
    outsider = client.get(f"/workitems/{created['id']}/audit", headers=auth(other_tenant))
    assert outsider.status_code == 404
