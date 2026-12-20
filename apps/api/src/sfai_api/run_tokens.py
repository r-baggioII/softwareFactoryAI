"""Per-run tokens for the MCP servers (ADR 17), until agentgateway issues them (M5).

The runner signs one per agent run with `SFAI_MCP_TOKEN_SECRET`, which the platform holds
and the sandbox never sees; the sandbox gets only the token. It expires with the run, and
the servers also refuse it once the run is recorded finished.
"""

from datetime import UTC, datetime, timedelta

import jwt
from pydantic import ValidationError
from sfai_schemas import RunClaims

ISSUER = "sfai-runner"
AUDIENCE = "sfai-mcp"


class InvalidRunToken(ValueError):
    pass


def mint(claims: RunClaims, secret: str, ttl_s: int) -> str:
    if len(secret) < 32:
        raise ValueError("the MCP token secret needs at least 32 characters")
    now = datetime.now(UTC)
    body = {
        **claims.model_dump(mode="json"),
        "sub": f"{claims.agent}:{claims.run_id}",
        "iss": ISSUER,
        "aud": AUDIENCE,
        "iat": now,
        "exp": now + timedelta(seconds=ttl_s),
    }
    return jwt.encode(body, secret, algorithm="HS256")


def verify(token: str, secret: str) -> RunClaims:
    try:
        body = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            audience=AUDIENCE,
            issuer=ISSUER,
            options={"require": ["exp", "sub", "aud", "iss"]},
        )
    except jwt.InvalidTokenError as exc:
        raise InvalidRunToken(str(exc)) from exc
    try:
        return RunClaims.model_validate(
            {k: v for k, v in body.items() if k in RunClaims.model_fields}
        )
    except ValidationError as exc:
        raise InvalidRunToken("the token's claims are not a run's") from exc
