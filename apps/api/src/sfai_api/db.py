from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from functools import lru_cache
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import Depends
from pgvector.sqlalchemy import Vector
from sfai_schemas import WorkItemState
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Engine,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    create_engine,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from sfai_api.settings import get_settings


class Base(DeclarativeBase):
    pass


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Repository(Base):
    __tablename__ = "repositories"
    __table_args__ = (UniqueConstraint("tenant_id", "full_name"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    full_name: Mapped[str] = mapped_column(String(200))
    default_branch: Mapped[str] = mapped_column(String(200))
    test_command: Mapped[str]
    # Where test_command leaves its JUnit XML report, relative to the repo root (ADR 11).
    test_report: Mapped[str]
    # The tests an agent may add to but not change: restored from the base before a run.
    test_paths: Mapped[list[str]] = mapped_column(ARRAY(String()), default=list)
    # How to serve a branch for review and QA (ADR 14); no command, no preview.
    preview_command: Mapped[str | None]
    preview_ready_path: Mapped[str] = mapped_column(String(200), default="/")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


_STATES = ", ".join(f"'{state}'" for state in WorkItemState)


class WorkItemRow(Base):
    __tablename__ = "work_items"
    __table_args__ = (
        # The database itself refuses a Work Item on another tenant's repository.
        ForeignKeyConstraint(
            ["tenant_id", "repo"], ["repositories.tenant_id", "repositories.full_name"]
        ),
        CheckConstraint(f"state IN ({_STATES})", name="work_items_state_check"),
        Index("ix_work_items_tenant_created", "tenant_id", "created_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID]
    repo: Mapped[str] = mapped_column(String(200))
    created_by: Mapped[UUID]
    state: Mapped[str] = mapped_column(String(32), default=WorkItemState.draft.value)
    spec: Mapped[dict[str, Any]] = mapped_column(JSONB)
    spec_version: Mapped[int] = mapped_column(default=1)
    classification: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    branch: Mapped[str | None] = mapped_column(String(200))
    pr_url: Mapped[str | None]
    preview_url: Mapped[str | None]
    iterations: Mapped[int] = mapped_column(default=0)
    budget_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    spent_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=Decimal(0))
    trace_id: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AgentRunRow(Base):
    """One agent run on a Work Item: tier, cost and what it handed back."""

    __tablename__ = "agent_runs"
    __table_args__ = (
        CheckConstraint("agent IN ('developer', 'qa')", name="agent_runs_agent_check"),
        Index("ix_agent_runs_tenant_workitem", "tenant_id", "workitem_id", "started_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    workitem_id: Mapped[UUID] = mapped_column(ForeignKey("work_items.id"))
    agent: Mapped[str] = mapped_column(String(16))
    iteration: Mapped[int]
    model_tier: Mapped[str] = mapped_column(String(16))
    outcome: Mapped[str | None] = mapped_column(String(32))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=Decimal(0))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class IntakeSessionRow(Base):
    """A conversation with a client that ends in a confirmed Spec (ADR 19)."""

    __tablename__ = "intake_sessions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "repo"], ["repositories.tenant_id", "repositories.full_name"]
        ),
        CheckConstraint(
            "state IN ('talking', 'proposed', 'confirmed')", name="intake_sessions_state_check"
        ),
        Index("ix_intake_sessions_tenant_user", "tenant_id", "user_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID]
    user_id: Mapped[UUID]
    repo: Mapped[str] = mapped_column(String(200))
    state: Mapped[str] = mapped_column(String(16), default="talking")
    language: Mapped[str] = mapped_column(String(8), default="es")
    messages: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    summary: Mapped[str | None]
    spec: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    workitem_id: Mapped[UUID | None] = mapped_column(ForeignKey("work_items.id"))
    trace_id: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class WorkItemNoteRow(Base):
    """A note an agent left through MCP `workitems.append_note` (ADR 17). Append only."""

    __tablename__ = "work_item_notes"
    __table_args__ = (
        Index("ix_work_item_notes_tenant_workitem", "tenant_id", "workitem_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    workitem_id: Mapped[UUID] = mapped_column(ForeignKey("work_items.id"))
    run_id: Mapped[UUID | None] = mapped_column(ForeignKey("agent_runs.id"))
    author: Mapped[str] = mapped_column(String(64))
    text: Mapped[str] = mapped_column(String(4000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditEventRow(Base):
    """One link of a tenant's hash chain (ADR 12). Append only: triggers refuse changes."""

    __tablename__ = "audit_events"
    __table_args__ = (
        CheckConstraint(
            "actor_type IN ('user', 'agent', 'system')", name="audit_events_actor_type_check"
        ),
        Index("ix_audit_events_tenant_id", "tenant_id", "id"),
        Index("ix_audit_events_tenant_target", "tenant_id", "target"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    actor_type: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[str] = mapped_column(String(200))
    action: Mapped[str] = mapped_column(String(100))
    target: Mapped[str] = mapped_column(String(300))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    trace_id: Mapped[str] = mapped_column(String(32))
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


EMBEDDING_DIMENSIONS = 1024


class CodeSnapshot(Base):
    """A repository at one commit, indexed by the Expander (spec §7.5)."""

    __tablename__ = "code_snapshots"
    __table_args__ = (UniqueConstraint("tenant_id", "repo", "commit_sha"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    repo: Mapped[str] = mapped_column(String(200))
    commit_sha: Mapped[str] = mapped_column(String(64))
    files: Mapped[int] = mapped_column(Integer, default=0)
    chunks: Mapped[int] = mapped_column(Integer, default=0)
    indexed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CodeChunk(Base):
    """A function, class or block of lines; its vector lives in ``chunk_embeddings``."""

    __tablename__ = "code_chunks"
    __table_args__ = (Index("ix_code_chunks_tenant_snapshot", "tenant_id", "snapshot_id"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    snapshot_id: Mapped[UUID] = mapped_column(ForeignKey("code_snapshots.id", ondelete="CASCADE"))
    path: Mapped[str] = mapped_column(String(500))
    start_line: Mapped[int]
    end_line: Mapped[int]
    kind: Mapped[str] = mapped_column(String(32))
    symbol: Mapped[str | None] = mapped_column(String(200))
    content_hash: Mapped[str] = mapped_column(String(64))
    text: Mapped[str]


class ChunkEmbedding(Base):
    """Vectors keyed by content, so unchanged code is not embedded again for a new commit."""

    __tablename__ = "chunk_embeddings"

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    model: Mapped[str] = mapped_column(String(100), primary_key=True)
    content_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS))


@lru_cache
def get_engine() -> Engine:
    return create_engine(get_settings().database_url.get_secret_value(), pool_pre_ping=True)


def get_session() -> Iterator[Session]:
    with Session(get_engine(), expire_on_commit=False) as session:
        yield session


DbSession = Annotated[Session, Depends(get_session)]
