from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, status
from opentelemetry.context import Context
from opentelemetry.trace import format_trace_id
from sfai_schemas import AuditEvent, WorkItem, WorkItemCreate, WorkItemState
from sqlalchemy import select

from sfai_api import audit
from sfai_api.auth import ClientPrincipal, CurrentPrincipal
from sfai_api.db import DbSession, Repository, WorkItemRow
from sfai_api.settings import Settings, get_settings
from sfai_api.telemetry import tracer

router = APIRouter(prefix="/workitems", tags=["work items"])


@router.post("", status_code=status.HTTP_201_CREATED)
def create_work_item(
    body: WorkItemCreate,
    principal: ClientPrincipal,
    session: DbSession,
    settings: Annotated[Settings, Depends(get_settings)],
) -> WorkItem:
    registered = session.scalar(
        select(Repository.id).where(
            Repository.tenant_id == principal.tenant_id, Repository.full_name == body.repo
        )
    )
    if registered is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "repository not found")

    work_item_id = uuid4()
    spec_json = body.spec.model_dump_json()
    ids = {"workitem_id": str(work_item_id), "tenant_id": str(principal.tenant_id)}
    # An empty Context makes this a root span, so the Work Item owns its trace and
    # a caller cannot choose the trace id through a traceparent header.
    with tracer.start_as_current_span(
        "work_item",
        context=Context(),
        attributes={
            **ids,
            "langfuse.trace.name": f"work_item: {body.spec.title}",
            "langfuse.user.id": str(principal.user_id),
            "langfuse.trace.tags": ["work-item", body.spec.type.value],
            "langfuse.trace.metadata.workitem_id": ids["workitem_id"],
            "langfuse.trace.metadata.tenant_id": ids["tenant_id"],
            "langfuse.trace.metadata.repo": body.repo,
            "langfuse.observation.input": spec_json,
        },
    ) as span:
        row = WorkItemRow(
            id=work_item_id,
            tenant_id=principal.tenant_id,
            repo=body.repo,
            created_by=principal.user_id,
            state=WorkItemState.draft.value,
            spec=body.spec.model_dump(mode="json"),
            budget_usd=settings.default_budget_usd,
            trace_id=format_trace_id(span.get_span_context().trace_id),
        )
        with tracer.start_as_current_span("work_item.persist", attributes=ids):
            session.add(row)
            audit.record(
                session,
                tenant_id=principal.tenant_id,
                actor_type="user",
                actor_id=str(principal.user_id),
                action="workitem.created",
                target=f"workitem:{work_item_id}",
                trace_id=row.trace_id,
                payload={"repo": body.repo, "type": body.spec.type.value, "state": row.state},
            )
            session.commit()
        item = WorkItem.model_validate(row)
        span.set_attribute("langfuse.observation.output", f'{{"state": "{item.state}"}}')
    return item


@router.get("")
def list_work_items(
    principal: CurrentPrincipal,
    session: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[WorkItem]:
    rows = session.scalars(
        select(WorkItemRow)
        .where(WorkItemRow.tenant_id == principal.tenant_id)
        .order_by(WorkItemRow.created_at.desc(), WorkItemRow.id)
        .limit(limit)
        .offset(offset)
    )
    return [WorkItem.model_validate(row) for row in rows]


def _own_work_item(session: DbSession, work_item_id: UUID, tenant_id: UUID) -> WorkItemRow:
    row = session.scalar(
        select(WorkItemRow).where(
            WorkItemRow.id == work_item_id, WorkItemRow.tenant_id == tenant_id
        )
    )
    # Another tenant's Work Item answers exactly like one that does not exist.
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "work item not found")
    return row


@router.get("/{work_item_id}")
def get_work_item(work_item_id: UUID, principal: CurrentPrincipal, session: DbSession) -> WorkItem:
    return WorkItem.model_validate(_own_work_item(session, work_item_id, principal.tenant_id))


@router.get("/{work_item_id}/audit")
def get_work_item_audit(
    work_item_id: UUID, principal: CurrentPrincipal, session: DbSession
) -> list[AuditEvent]:
    """The Work Item's audit events, oldest first (spec §7.10)."""
    row = _own_work_item(session, work_item_id, principal.tenant_id)
    return audit.events_for(session, principal.tenant_id, f"workitem:{row.id}")
