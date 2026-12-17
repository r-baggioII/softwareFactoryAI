"""Local development helpers: a demo tenant and a token for it. Refused in production."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from sfai_api.db import Repository, Tenant, get_engine
from sfai_api.settings import Settings, get_settings

DEMO_TENANT_ID = UUID("00000000-0000-4000-8000-000000000001")
DEMO_USER_ID = UUID("00000000-0000-4000-8000-000000000002")
DEMO_REPO = "r-baggioII/whiteabord"


def make_token(
    settings: Settings, *, tenant_id: UUID, user_id: UUID, roles: list[str], hours: int = 12
) -> str:
    if settings.environment == "production":
        raise RuntimeError("development tokens are disabled in production")
    claims = {
        "sub": str(user_id),
        "tenant_id": str(tenant_id),
        "roles": roles,
        "aud": settings.jwt_audience,
        "iss": settings.jwt_issuer,
        "exp": datetime.now(UTC) + timedelta(hours=hours),
    }
    return jwt.encode(claims, settings.jwt_secret.get_secret_value(), algorithm="HS256")


def seed(session: Session) -> None:
    if session.get(Tenant, DEMO_TENANT_ID) is None:
        session.add(Tenant(id=DEMO_TENANT_ID, name="Demo Commerce"))
        session.flush()
    known = session.scalar(
        select(Repository.id).where(
            Repository.tenant_id == DEMO_TENANT_ID, Repository.full_name == DEMO_REPO
        )
    )
    if known is None:
        session.add(
            Repository(
                tenant_id=DEMO_TENANT_ID,
                full_name=DEMO_REPO,
                default_branch="develop",
                test_command="npx playwright test",
            )
        )
    session.commit()


def seed_main() -> None:
    with Session(get_engine()) as session:
        seed(session)
    print(f"Seeded the demo tenant with {DEMO_REPO}")


def token_main() -> None:
    print(
        make_token(
            get_settings(),
            tenant_id=DEMO_TENANT_ID,
            user_id=DEMO_USER_ID,
            roles=["client_requester"],
        )
    )
