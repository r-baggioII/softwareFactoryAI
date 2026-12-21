"""Intake sessions: a conversation that ends in a confirmed Spec (ADR 19).

Revision ID: 0009
Revises: 0008
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "intake_sessions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("repo", sa.String(length=200), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("language", sa.String(length=8), nullable=False),
        sa.Column("messages", JSONB(), nullable=False),
        sa.Column("summary", sa.String(), nullable=True),
        sa.Column("spec", JSONB(), nullable=True),
        sa.Column("workitem_id", sa.Uuid(), sa.ForeignKey("work_items.id"), nullable=True),
        sa.Column("trace_id", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "repo"],
                                ["repositories.tenant_id", "repositories.full_name"]),
        sa.CheckConstraint("state IN ('talking', 'proposed', 'confirmed')",
                           name="intake_sessions_state_check"),
    )  # fmt: skip
    op.create_index(
        "ix_intake_sessions_tenant_user", "intake_sessions", ["tenant_id", "user_id", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_intake_sessions_tenant_user", table_name="intake_sessions")
    op.drop_table("intake_sessions")
