"""Each repository says where its test command leaves a JUnit XML report (ADR 11).

Rows still on the old Playwright default move to the JUnit form of the same command.

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

OLD_COMMAND = "npx playwright test"
# A copy of sfai_api.dev.WHITEABORD_TESTS: a migration must not change when the code does.
PLAYWRIGHT_COMMAND = (
    "PLAYWRIGHT_JUNIT_OUTPUT_NAME=test-results/junit.xml "
    "npx playwright test --reporter=list,junit --retries=0 --workers=2"
)
REPORT = "test-results/junit.xml"


def upgrade() -> None:
    op.add_column(
        "repositories",
        sa.Column("test_report", sa.String(), nullable=False, server_default=REPORT),
    )
    op.alter_column("repositories", "test_report", server_default=None)
    repositories = sa.table(
        "repositories", sa.column("test_command", sa.String()), sa.column("test_report")
    )
    op.execute(
        repositories.update()
        .where(repositories.c.test_command == OLD_COMMAND)
        .values(test_command=PLAYWRIGHT_COMMAND)
    )


def downgrade() -> None:
    repositories = sa.table("repositories", sa.column("test_command", sa.String()))
    op.execute(
        repositories.update()
        .where(repositories.c.test_command == PLAYWRIGHT_COMMAND)
        .values(test_command=OLD_COMMAND)
    )
    op.drop_column("repositories", "test_report")
