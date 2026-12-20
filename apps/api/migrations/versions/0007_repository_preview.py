"""How each repository serves a branch for review and QA (ADR 14).

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("repositories", sa.Column("preview_command", sa.String(), nullable=True))
    op.add_column(
        "repositories",
        sa.Column("preview_ready_path", sa.String(length=200), nullable=False, server_default="/"),
    )
    op.alter_column("repositories", "preview_ready_path", server_default=None)


def downgrade() -> None:
    op.drop_column("repositories", "preview_ready_path")
    op.drop_column("repositories", "preview_command")
