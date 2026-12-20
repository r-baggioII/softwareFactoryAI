import os
from collections.abc import Callable
from pathlib import Path
from uuid import UUID, uuid4

# Set before sfai_api is imported; the same values as apps/api/tests/conftest.py.
os.environ["SFAI_ENVIRONMENT"] = "test"
os.environ["SFAI_DATABASE_URL"] = os.environ.get(
    "SFAI_TEST_DATABASE_URL", "postgresql+psycopg://sfai:sfai@127.0.0.1:15432/sfai_test"
)
os.environ["SFAI_JWT_SECRET"] = "test-secret-that-is-at-least-32-chars"

import pytest
from alembic import command
from alembic.config import Config
from sfai_api.db import Repository, Tenant, WorkItemRow, get_engine
from sqlalchemy.orm import Session

ROOT = Path(__file__).parents[2]
SPEC = {
    "type": "bug",
    "title": "Zoom has no limit",
    "description": "Zooming in never stops.",
    "acceptance_criteria": [{"id": "AC1", "then": "zoom stays between 10% and 600%"}],
    "reproduction_steps": ["Press Ctrl++ twenty times"],
}


@pytest.fixture(scope="session")
def database() -> None:
    command.upgrade(Config(ROOT / "apps/api/alembic.ini"), "head")


@pytest.fixture
def sessions(database: None) -> Callable[[], Session]:
    return lambda: Session(get_engine(), expire_on_commit=False)


@pytest.fixture
def workitem(database: None) -> Callable[..., tuple[UUID, UUID]]:
    """A tenant with whiteabord-like settings and one Work Item in the given state."""

    def make(
        state: str = "spec_confirmed", spec: dict[str, object] | None = None
    ) -> tuple[UUID, UUID]:
        tenant_id, item_id = uuid4(), uuid4()
        with Session(get_engine()) as session:
            session.add(Tenant(id=tenant_id, name=f"tenant-{tenant_id}"))
            session.flush()
            session.add(
                Repository(
                    tenant_id=tenant_id, full_name="acme/shop", default_branch="main",
                    test_command="true", test_report="junit.xml", test_paths=["tests"],
                )
            )  # fmt: skip
            session.flush()
            session.add(
                WorkItemRow(
                    id=item_id, tenant_id=tenant_id, repo="acme/shop", created_by=uuid4(),
                    state=state, spec=spec or SPEC, budget_usd=2, trace_id="ab" * 16,
                )
            )  # fmt: skip
            session.commit()
        return tenant_id, item_id

    return make
