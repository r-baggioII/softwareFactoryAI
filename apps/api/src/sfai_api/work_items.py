import asyncio
import time
from collections.abc import AsyncIterator, Awaitable
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from opentelemetry.context import Context
from opentelemetry.trace import format_trace_id
from pydantic import BaseModel, ConfigDict, Field
from sfai_schemas import (
    AgentRunSummary,
    AuditEvent,
    HumanAction,
    Signal,
    Spec,
    WorkflowInput,
    WorkItem,
    WorkItemCreate,
    WorkItemNote,
    WorkItemState,
    can_move,
)
from sqlalchemy import select
from sqlalchemy.orm import Session
from temporalio.service import RPCError

from sfai_api import audit
from sfai_api.auth import (
    CLIENT_ROLES,
    FACTORY_DEV,
    ClientPrincipal,
    CurrentPrincipal,
    FactoryDevPrincipal,
    Principal,
)
from sfai_api.db import (
    AgentRunRow,
    AuditEventRow,
    DbSession,
    Repository,
    WorkItemNoteRow,
    WorkItemRow,
    get_engine,
)
from sfai_api.orchestration import Orchestrator, OrchestratorDep, OrchestratorUnavailable
from sfai_api.settings import Settings, get_settings
from sfai_api.states import change_state
from sfai_api.telemetry import trace_context, tracer

router = APIRouter(prefix="/workitems", tags=["work items"])


class CancelBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(default="", max_length=2000)


def new_work_item(
    session: Session,
    principal: Principal,
    repo: str,
    spec: Spec,
    settings: Settings,
    *,
    trace_id: str | None = None,
) -> WorkItemRow:
    """A draft Work Item, audited. The caller commits.

    Without `trace_id` the Work Item starts its own trace; the intake passes its session's,
    so the conversation and the work are one trace (ADR 19).
    """
    registered = session.scalar(
        select(Repository.id).where(
            Repository.tenant_id == principal.tenant_id, Repository.full_name == repo
        )
    )
    if registered is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "repository not found")

    work_item_id = uuid4()
    spec_json = spec.model_dump_json()
    ids = {"workitem_id": str(work_item_id), "tenant_id": str(principal.tenant_id)}
    # An empty Context makes this a root span, so the Work Item owns its trace and
    # a caller cannot choose the trace id through a traceparent header.
    parent = trace_context(trace_id) if trace_id else Context()
    with tracer.start_as_current_span(
        "work_item",
        context=parent,
        attributes={
            **ids,
            "langfuse.trace.name": f"work_item: {spec.title}",
            "langfuse.user.id": str(principal.user_id),
            "langfuse.trace.tags": ["work-item", spec.type.value],
            "langfuse.trace.metadata.workitem_id": ids["workitem_id"],
            "langfuse.trace.metadata.tenant_id": ids["tenant_id"],
            "langfuse.trace.metadata.repo": repo,
            "langfuse.observation.input": spec_json,
        },
    ) as span:
        row = WorkItemRow(
            id=work_item_id,
            tenant_id=principal.tenant_id,
            repo=repo,
            created_by=principal.user_id,
            state=WorkItemState.draft.value,
            spec=spec.model_dump(mode="json"),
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
                payload={"repo": repo, "type": spec.type.value, "state": row.state},
            )
        span.set_attribute("langfuse.observation.output", f'{{"state": "{row.state}"}}')
    return row


@router.post("", status_code=status.HTTP_201_CREATED)
def create_work_item(
    body: WorkItemCreate,
    principal: ClientPrincipal,
    session: DbSession,
    settings: Annotated[Settings, Depends(get_settings)],
) -> WorkItem:
    row = new_work_item(session, principal, body.repo, body.spec, settings)
    session.commit()
    return WorkItem.model_validate(row)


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


@router.get("/{work_item_id}/notes")
def get_work_item_notes(
    work_item_id: UUID, principal: CurrentPrincipal, session: DbSession
) -> list[WorkItemNote]:
    """Notes the agents left on the Work Item (ADR 17), oldest first."""
    row = _own_work_item(session, work_item_id, principal.tenant_id)
    notes = session.scalars(
        select(WorkItemNoteRow)
        .where(
            WorkItemNoteRow.tenant_id == principal.tenant_id, WorkItemNoteRow.workitem_id == row.id
        )
        .order_by(WorkItemNoteRow.created_at, WorkItemNoteRow.id)
    )
    return [
        WorkItemNote(id=n.id, author=n.author, text=n.text, created_at=n.created_at) for n in notes
    ]


@router.get("/{work_item_id}/runs")
def get_work_item_runs(
    work_item_id: UUID, principal: CurrentPrincipal, session: DbSession
) -> list[AgentRunSummary]:
    """The Developer and QA runs, oldest first, with QA's evidence (spec §7.1)."""
    row = _own_work_item(session, work_item_id, principal.tenant_id)
    runs = session.scalars(
        select(AgentRunRow)
        .where(AgentRunRow.tenant_id == principal.tenant_id, AgentRunRow.workitem_id == row.id)
        .order_by(AgentRunRow.started_at, AgentRunRow.id)
    )
    return [run_summary(r) for r in runs]


def run_summary(r: AgentRunRow) -> AgentRunSummary:
    result = r.result or {}
    report = result.get("report") or {}
    return AgentRunSummary(
        id=r.id,
        agent=r.agent,
        iteration=r.iteration,
        model_tier=r.model_tier,
        outcome=r.outcome,
        cost_usd=r.cost_usd,
        started_at=r.started_at,
        finished_at=r.finished_at,
        tests=result.get("tests"),
        summary=result.get("summary") or "",
        verdict=report.get("verdict"),
        criteria=report.get("criteria") or [],
        failures=report.get("failures") or [],
    )


@router.get("/{work_item_id}/events")
async def work_item_events(
    work_item_id: UUID,
    request: Request,
    principal: CurrentPrincipal,
    session: DbSession,
    settings: Annotated[Settings, Depends(get_settings)],
) -> StreamingResponse:
    """Live updates over SSE (spec §7.1): the Work Item when it changes, and each new audit
    event. The browser sends its token, so it reads the stream with fetch, not EventSource."""
    item = _own_work_item(session, work_item_id, principal.tenant_id)
    tenant, target = principal.tenant_id, f"workitem:{item.id}"

    def poll(last_seen: str, last_event: int) -> tuple[WorkItem, list[AuditEvent]]:
        with Session(get_engine(), expire_on_commit=False) as db:
            row = db.get_one(WorkItemRow, item.id)
            events = [
                AuditEvent.model_validate(e)
                for e in db.scalars(
                    select(AuditEventRow)
                    .where(
                        AuditEventRow.tenant_id == tenant,
                        AuditEventRow.target == target,
                        AuditEventRow.id > last_event,
                    )
                    .order_by(AuditEventRow.id)
                )
            ]
            return WorkItem.model_validate(row), events

    async def stream() -> AsyncIterator[str]:
        seen, last_event = "", 0
        deadline = time.monotonic() + settings.events_max_s
        while time.monotonic() < deadline and not await request.is_disconnected():
            current, events = await run_in_threadpool(poll, seen, last_event)
            snapshot = current.model_dump_json()
            if snapshot != seen:
                seen = snapshot
                yield f"event: workitem\ndata: {snapshot}\n\n"
            for event in events:
                last_event = event.id
                yield f"event: audit\ndata: {event.model_dump_json()}\n\n"
            yield ": keep-alive\n\n"
            await asyncio.sleep(settings.events_poll_s)

    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    return StreamingResponse(stream(), media_type="text/event-stream", headers=headers)


async def _call[T](action: Awaitable[T]) -> T:
    try:
        return await action
    except (OrchestratorUnavailable, RPCError) as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "the Orchestrator is not reachable; try again"
        ) from exc


@router.post("/{work_item_id}/confirm", status_code=status.HTTP_202_ACCEPTED)
async def confirm_work_item(
    work_item_id: UUID,
    principal: ClientPrincipal,
    session: DbSession,
    orchestrator: OrchestratorDep,
) -> WorkItem:
    """Spec §5 step 5: the client confirms the Spec and the Orchestrator takes over.

    Confirming again is safe: it starts the workflow if a first attempt could not.
    """
    row = _own_work_item(session, work_item_id, principal.tenant_id)
    await confirm(session, row, principal, orchestrator)
    return WorkItem.model_validate(row)


async def confirm(
    session: Session, row: WorkItemRow, principal: Principal, orchestrator: Orchestrator
) -> None:
    """The client's confirmation: `spec_confirmed`, then the workflow. Safe to repeat."""
    if row.state == WorkItemState.draft.value:
        change_state(
            session,
            row,
            WorkItemState.spec_confirmed,
            actor_type="user",
            actor_id=str(principal.user_id),
        )
        session.commit()
    elif row.state != WorkItemState.spec_confirmed.value:
        raise HTTPException(status.HTTP_409_CONFLICT, f"the Work Item is {row.state}")
    settings = get_settings()
    start = WorkflowInput(
        workitem_id=row.id,
        tenant_id=principal.tenant_id,
        tier=settings.workflow_tier,
        demo_fault=settings.demo_fault,
    )
    await _call(orchestrator.start(start))


@router.post("/{work_item_id}/approve-scope", status_code=status.HTTP_202_ACCEPTED)
async def approve_scope(
    work_item_id: UUID,
    principal: FactoryDevPrincipal,
    session: DbSession,
    orchestrator: OrchestratorDep,
) -> WorkItem:
    """Spec §9: a factory_dev lets a large feature go ahead."""
    row = _own_work_item(session, work_item_id, principal.tenant_id)
    if row.state != WorkItemState.awaiting_scope_approval.value:
        raise HTTPException(status.HTTP_409_CONFLICT, f"the Work Item is {row.state}")
    who = f"user:{principal.user_id}"
    await _call(orchestrator.signal(row.id, Signal.APPROVE_SCOPE, HumanAction(by=who)))
    audit.record(
        session,
        tenant_id=row.tenant_id,
        actor_type="user",
        actor_id=str(principal.user_id),
        action="scope.approved",
        target=f"workitem:{row.id}",
        trace_id=row.trace_id,
    )
    session.commit()
    return WorkItem.model_validate(row)


@router.post("/{work_item_id}/cancel", status_code=status.HTTP_202_ACCEPTED)
async def cancel_work_item(
    work_item_id: UUID,
    principal: CurrentPrincipal,
    session: DbSession,
    orchestrator: OrchestratorDep,
    body: CancelBody | None = None,
) -> WorkItem:
    """A client or a factory_dev cancels. A draft stops at once; otherwise the workflow
    stops at its next step (a Developer run in progress is not interrupted)."""
    if not principal.roles & (CLIENT_ROLES | {FACTORY_DEV}):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "a client or factory_dev role is required")
    row = _own_work_item(session, work_item_id, principal.tenant_id)
    state = WorkItemState(row.state)
    reason = body.reason if body else ""
    if state is WorkItemState.draft:
        change_state(
            session,
            row,
            WorkItemState.cancelled,
            actor_type="user",
            actor_id=str(principal.user_id),
            reason=reason,
        )
    elif can_move(state, WorkItemState.cancelled):
        who = f"user:{principal.user_id}"
        await _call(orchestrator.signal(row.id, Signal.CANCEL, HumanAction(by=who, note=reason)))
        audit.record(
            session,
            tenant_id=row.tenant_id,
            actor_type="user",
            actor_id=str(principal.user_id),
            action="workitem.cancel_requested",
            target=f"workitem:{row.id}",
            trace_id=row.trace_id,
            payload={"reason": reason},
        )
    else:
        raise HTTPException(status.HTTP_409_CONFLICT, f"a {state} Work Item cannot be cancelled")
    session.commit()
    return WorkItem.model_validate(row)
