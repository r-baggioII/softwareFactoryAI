"""Notes agents leave on a Work Item through the MCP `workitems` server (ADR 17).

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "work_item_notes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id"),
                  nullable=False),
        sa.Column("workitem_id", sa.Uuid(), sa.ForeignKey("work_items.id"),
                  nullable=False),
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("agent_runs.id"),
                  nullable=True),
        sa.Column("author", sa.String(length=64), nullable=False),
        sa.Column("text", sa.String(length=4000), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
    )  # fmt: skip
    op.create_index(
        "ix_work_item_notes_tenant_workitem",
        "work_item_notes",
        ["tenant_id", "workitem_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_work_item_notes_tenant_workitem", table_name="work_item_notes")
    op.drop_table("work_item_notes")
