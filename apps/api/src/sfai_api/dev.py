"""Local development helpers: a demo tenant and a token for it. Refused in production."""

import argparse
import os
import sys
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx
import jwt
from sfai_schemas import PreviewConfig, TestConfig
from sqlalchemy import select
from sqlalchemy.orm import Session

from sfai_api.db import Repository, Tenant, get_engine
from sfai_api.settings import Settings, get_settings

DEMO_TENANT_ID = UUID("00000000-0000-4000-8000-000000000001")
DEMO_USER_ID = UUID("00000000-0000-4000-8000-000000000002")
DEMO_REPO = "r-baggioII/whiteabord"
DEMO_BRANCH = "main"
# Playwright writes JUnit XML too, so whiteabord needs no special case (ADR 11). Migration 0004
# holds a copy of these values: keep both in step.
WHITEABORD_TESTS = TestConfig(
    command=(
        "PLAYWRIGHT_JUNIT_OUTPUT_NAME=test-results/junit.xml "
        "npx playwright test --reporter=list,junit --retries=0 --workers=2"
    ),
    report="test-results/junit.xml",
    paths=["tests", "playwright.config.mjs"],
)
# The platform's static server (platform/preview), serving the branch's web/ (ADR 14).
WHITEABORD_PREVIEW = PreviewConfig(command="node /opt/sfai/preview/static-server.mjs web")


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
    repo = session.scalar(
        select(Repository).where(
            Repository.tenant_id == DEMO_TENANT_ID, Repository.full_name == DEMO_REPO
        )
    )
    if repo is None:
        repo = Repository(tenant_id=DEMO_TENANT_ID, full_name=DEMO_REPO)
        session.add(repo)
    # The demo repository always matches the code, so `make seed` also updates an old row.
    repo.default_branch = DEMO_BRANCH
    repo.test_command = WHITEABORD_TESTS.command
    repo.test_report = WHITEABORD_TESTS.report
    repo.test_paths = list(WHITEABORD_TESTS.paths)
    repo.preview_command = WHITEABORD_PREVIEW.command
    repo.preview_ready_path = WHITEABORD_PREVIEW.ready_path
    session.commit()


def seed_main() -> None:
    with Session(get_engine()) as session:
        seed(session)
    print(f"Seeded the demo tenant with {DEMO_REPO}")


def keycloak_token(settings: Settings, user: str, password: str) -> str:
    """A real Keycloak token for a demo user, through the local-only `sfai-dev-cli` client."""
    response = httpx.post(
        f"{settings.keycloak_issuer}/protocol/openid-connect/token",
        data={
            "grant_type": "password",
            "client_id": "sfai-dev-cli",
            "username": user,
            "password": password,
            "scope": "openid",
        },
        timeout=30,
    )
    response.raise_for_status()
    return str(response.json()["access_token"])


def token_main() -> None:
    """`make token`: a dev token; `make token ARGS=--keycloak` (or `--user dev`): Keycloak's."""
    parser = argparse.ArgumentParser(description=token_main.__doc__)
    parser.add_argument("--keycloak", action="store_true", help="a real token from Keycloak")
    parser.add_argument("--user", default="cliente", help="Keycloak demo user: cliente or dev")
    args = parser.parse_args()
    settings = get_settings()
    if args.keycloak or args.user != "cliente":
        password = os.environ.get("SFAI_KEYCLOAK_DEMO_PASSWORD")
        if not password:
            sys.exit("SFAI_KEYCLOAK_DEMO_PASSWORD is not set: run scripts/bootstrap-env.sh")
        print(keycloak_token(settings, args.user, password))
        return
    print(
        make_token(
            settings, tenant_id=DEMO_TENANT_ID, user_id=DEMO_USER_ID, roles=["client_requester"]
        )
    )
