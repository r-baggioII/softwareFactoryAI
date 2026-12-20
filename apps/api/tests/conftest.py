import os
from collections.abc import Callable, Iterator
from pathlib import Path
from uuid import UUID, uuid4

# Set before sfai_api is imported. The default matches docker-compose.yml.
os.environ["SFAI_ENVIRONMENT"] = "test"
os.environ["SFAI_DATABASE_URL"] = os.environ.get(
    "SFAI_TEST_DATABASE_URL", "postgresql+psycopg://sfai:sfai@127.0.0.1:15432/sfai_test"
)
os.environ["SFAI_JWT_SECRET"] = "test-secret-that-is-at-least-32-chars"
for name in ("SFAI_LANGFUSE_HOST", "SFAI_LANGFUSE_PUBLIC_KEY", "SFAI_LANGFUSE_SECRET_KEY"):
    os.environ.pop(name, None)

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sfai_api.db import Repository, Tenant, get_engine
from sfai_api.dev import make_token
from sfai_api.main import app
from sfai_api.settings import get_settings
from sqlalchemy.orm import Session

REPO = "acme/shop"


@pytest.fixture(scope="session")
def client() -> Iterator[TestClient]:
    config = Config(Path(__file__).parents[1] / "alembic.ini")
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def _exporter(client: TestClient) -> InMemorySpanExporter:
    from opentelemetry import trace

    exporter = InMemorySpanExporter()
    trace.get_tracer_provider().add_span_processor(SimpleSpanProcessor(exporter))  # type: ignore[attr-defined]
    return exporter


@pytest.fixture
def spans(_exporter: InMemorySpanExporter) -> InMemorySpanExporter:
    _exporter.clear()
    return _exporter


@pytest.fixture
def tenant(client: TestClient) -> UUID:
    return _new_tenant()


@pytest.fixture
def other_tenant(client: TestClient) -> UUID:
    return _new_tenant()


def _new_tenant() -> UUID:
    tenant_id = uuid4()
    with Session(get_engine()) as session:
        session.add(Tenant(id=tenant_id, name=f"tenant-{tenant_id}"))
        session.flush()
        session.add(
            Repository(
                tenant_id=tenant_id,
                full_name=REPO,
                default_branch="main",
                test_command="true",
                test_report="junit.xml",
            )
        )
        session.commit()
    return tenant_id


@pytest.fixture
def auth() -> Callable[..., dict[str, str]]:
    def headers(tenant_id: UUID, roles: tuple[str, ...] = ("client_requester",)) -> dict[str, str]:
        token = make_token(get_settings(), tenant_id=tenant_id, user_id=uuid4(), roles=list(roles))
        return {"Authorization": f"Bearer {token}"}

    return headers
