"""Intake sessions (ADR 19): the client talks, the platform writes the Spec, the client confirms.

Every channel (the portal's chat, the voice agent, `sfai-intake chat`) sends the client's
words here. The session keeps the conversation; on the client's "yes" it creates the Work
Item, in the session's own trace, and confirms it, so the M3 flow takes over.
"""

from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from opentelemetry.context import Context
from opentelemetry.trace import format_trace_id
from pydantic import BaseModel, ConfigDict, Field
from sfai_intake import Intake, LiteLLMChat, Message, ModelError, SessionState
from sfai_schemas import Spec
from sqlalchemy import select
from sqlalchemy.orm import Session

from sfai_api import audit
from sfai_api.auth import ClientPrincipal, CurrentPrincipal, Principal
from sfai_api.db import DbSession, IntakeSessionRow, Repository, WorkItemRow
from sfai_api.orchestration import Orchestrator, OrchestratorDep
from sfai_api.settings import Settings, get_settings
from sfai_api.telemetry import trace_context, tracer
from sfai_api.work_items import confirm, new_work_item

router = APIRouter(prefix="/intake/sessions", tags=["intake"])


class SessionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo: str
    language: Annotated[str, Field(pattern=r"^[a-z]{2}$")] = "es"


class MessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: Annotated[str, Field(min_length=1, max_length=4000)]


class ChatLine(BaseModel):
    role: Literal["client", "agent"]
    text: str


class IntakeSession(BaseModel):
    id: UUID
    repo: str
    state: Literal["talking", "proposed", "confirmed"]
    language: str
    messages: list[ChatLine]  # the platform's notes to the agent are not shown
    spec: Spec | None
    workitem_id: UUID | None
    trace_id: str


class Reply(BaseModel):
    reply: str
    session: IntakeSession


def get_intake(settings: Annotated[Settings, Depends(get_settings)]) -> Intake:
    if settings.litellm_master_key is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the intake has no model key")
    model = LiteLLMChat(
        settings.litellm_url,
        settings.litellm_master_key.get_secret_value(),
        tier=settings.intake_tier,
    )
    return Intake(model)


IntakeDep = Annotated[Intake, Depends(get_intake)]


def _out(row: IntakeSessionRow) -> IntakeSession:
    lines = [
        ChatLine(role=m["role"], text=m["text"])
        for m in row.messages
        if m["role"] in ("client", "agent")
    ]
    return IntakeSession(
        id=row.id,
        repo=row.repo,
        state=row.state,
        language=row.language,
        messages=lines,
        spec=Spec.model_validate(row.spec) if row.spec else None,
        workitem_id=row.workitem_id,
        trace_id=row.trace_id,
    )


def _state(row: IntakeSessionRow) -> SessionState:
    return SessionState(
        repo=row.repo,
        state=row.state,  # type: ignore[arg-type]
        messages=[Message.model_validate(m) for m in row.messages],
        language=row.language,
        summary=row.summary,
        spec=Spec.model_validate(row.spec) if row.spec else None,
    )


def _own(db: Session, session_id: UUID, principal: Principal) -> IntakeSessionRow:
    """A session is its client's: same tenant and same user."""
    row = db.scalar(
        select(IntakeSessionRow).where(
            IntakeSessionRow.id == session_id,
            IntakeSessionRow.tenant_id == principal.tenant_id,
            IntakeSessionRow.user_id == principal.user_id,
        )
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "intake session not found")
    return row


def _audit(
    db: Session, row: IntakeSessionRow, principal: Principal, action: str, payload: dict[str, Any]
) -> None:
    audit.record(
        db,
        tenant_id=row.tenant_id,
        actor_type="user",
        actor_id=str(principal.user_id),
        action=action,
        target=f"intake:{row.id}",
        trace_id=row.trace_id,
        payload=payload,
    )


repositories = APIRouter(prefix="/repositories", tags=["repositories"])


@repositories.get("")
def list_repositories(principal: CurrentPrincipal, db: DbSession) -> list[str]:
    """The tenant's repositories, by name: what a client can ask changes for."""
    return list(
        db.scalars(
            select(Repository.full_name)
            .where(Repository.tenant_id == principal.tenant_id)
            .order_by(Repository.full_name)
        )
    )


@router.post("", status_code=status.HTTP_201_CREATED)
def start_session(body: SessionCreate, principal: ClientPrincipal, db: DbSession) -> Reply:
    """A new conversation about one of the tenant's repositories, with its own trace."""
    return open_session(body, principal, db, channel="chat")


def open_session(body: SessionCreate, principal: Principal, db: Session, *, channel: str) -> Reply:
    known = db.scalar(
        select(Repository.id).where(
            Repository.tenant_id == principal.tenant_id, Repository.full_name == body.repo
        )
    )
    if known is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "repository not found")
    session_id = uuid4()
    greeting = Intake.greeting(body.language)
    with tracer.start_as_current_span(
        "intake",
        context=Context(),  # a root: the session owns its trace, later the Work Item's too
        attributes={
            "tenant_id": str(principal.tenant_id),
            "intake_session_id": str(session_id),
            "langfuse.trace.name": f"intake: {body.repo}",
            "langfuse.user.id": str(principal.user_id),
            "langfuse.trace.tags": ["intake"],
        },
    ) as span:
        row = IntakeSessionRow(
            id=session_id,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            repo=body.repo,
            state="talking",
            language=body.language,
            messages=[{"role": "agent", "text": greeting}],
            trace_id=format_trace_id(span.get_span_context().trace_id),
        )
        db.add(row)
        _audit(db, row, principal, "intake.started", {"repo": body.repo, "channel": channel})
        db.commit()
    return Reply(reply=greeting, session=_out(row))


@router.get("/{session_id}")
def get_session(session_id: UUID, principal: ClientPrincipal, db: DbSession) -> IntakeSession:
    return _out(_own(db, session_id, principal))


@router.post("/{session_id}/messages")
async def send_message(
    session_id: UUID,
    body: MessageIn,
    principal: ClientPrincipal,
    db: DbSession,
    intake: IntakeDep,
    orchestrator: OrchestratorDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> Reply:
    """One turn: the client's words in, the agent's reply out. On "yes", the Work Item."""
    row = _own(db, session_id, principal)
    return await take_turn(row, body.text, principal, db, intake, orchestrator, settings)


async def take_turn(
    row: IntakeSessionRow,
    text: str,
    principal: Principal,
    db: Session,
    intake: Intake,
    orchestrator: Orchestrator,
    settings: Settings,
) -> Reply:
    """A turn of any channel: the portal's chat, the voice agent, `sfai-intake chat`."""
    if row.state == "confirmed":
        raise HTTPException(status.HTTP_409_CONFLICT, "this session is already confirmed")
    before = len(row.messages)

    def turn() -> Any:
        with tracer.start_as_current_span(
            "intake.message",
            context=trace_context(row.trace_id),
            attributes={
                "tenant_id": str(row.tenant_id),
                "intake_session_id": str(row.id),
                "langfuse.observation.input": text,
            },
        ) as span:
            outcome = intake.handle(_state(row), text)
            span.set_attribute("langfuse.observation.output", outcome.reply)
            return outcome

    try:
        outcome = await run_in_threadpool(turn)
    except ModelError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "the intake model did not answer; send it again"
        ) from exc

    db.refresh(row, with_for_update=True)
    if len(row.messages) != before:  # another message was answered meanwhile
        raise HTTPException(status.HTTP_409_CONFLICT, "the session moved on; read it again")
    s = outcome.session
    row.state, row.language, row.summary = s.state, s.language, s.summary
    row.messages = [m.model_dump() for m in s.messages]
    row.spec = s.spec.model_dump(mode="json") if s.spec else None
    if s.state == "proposed":
        spec = s.spec
        assert spec is not None  # noqa: S101  # proposed always carries the Spec
        _audit(
            db,
            row,
            principal,
            "intake.spec_proposed",
            {
                "title": spec.title,
                "type": spec.type.value,
                "criteria": len(spec.acceptance_criteria),
            },
        )
    item: WorkItemRow | None = None
    if outcome.confirmed is not None:
        item = new_work_item(
            db, principal, row.repo, outcome.confirmed, settings, trace_id=row.trace_id
        )
        db.flush()
        row.workitem_id = item.id
    db.commit()
    if item is not None:
        await confirm(db, item, principal, orchestrator)  # the M3 flow takes over
    return Reply(reply=outcome.reply, session=_out(row))
