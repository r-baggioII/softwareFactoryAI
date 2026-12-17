from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from functools import lru_cache
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import Depends
from sfai_schemas import WorkItemState
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Engine,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    create_engine,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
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


@lru_cache
def get_engine() -> Engine:
    return create_engine(get_settings().database_url.get_secret_value(), pool_pre_ping=True)


def get_session() -> Iterator[Session]:
    with Session(get_engine(), expire_on_commit=False) as session:
        yield session


DbSession = Annotated[Session, Depends(get_session)]
