"""Who is calling, and for which tenant. Only the verified token decides both."""

from functools import lru_cache
from typing import Annotated, Any
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient
from jwt.types import Options
from pydantic import BaseModel, ConfigDict, ValidationError

from sfai_api.settings import Settings, get_settings

_bearer = HTTPBearer(auto_error=False)

CLIENT_ROLES = frozenset({"client_requester", "client_admin"})
FACTORY_DEV = "factory_dev"


class Principal(BaseModel):
    model_config = ConfigDict(frozen=True)

    user_id: UUID
    tenant_id: UUID
    roles: frozenset[str]


def _unauthorized() -> HTTPException:
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        "invalid or missing bearer token",
        headers={"WWW-Authenticate": "Bearer"},
    )


@lru_cache
def _jwks(url: str) -> PyJWKClient:
    return PyJWKClient(url, cache_keys=True, lifespan=600)


def jwks_client(settings: Settings) -> PyJWKClient:
    """Keycloak's public keys, fetched once and cached (tests replace this)."""
    return _jwks(settings.keycloak_jwks_url)


def verify(token: str, settings: Settings) -> dict[str, Any]:
    """Keycloak's RS256 tokens (ADR 20); local dev tokens (HS256) unless they are off."""
    required: Options = {"require": ["exp", "sub", "aud", "iss"]}
    alg = jwt.get_unverified_header(token).get("alg")
    if alg == "RS256" and settings.keycloak_issuer:
        key = jwks_client(settings).get_signing_key_from_jwt(token).key
        return jwt.decode(
            token, key, algorithms=["RS256"], audience=settings.keycloak_audience,
            issuer=settings.keycloak_issuer, options=required,
        )  # fmt: skip
    if alg == "HS256" and settings.dev_tokens:
        return jwt.decode(
            token, settings.jwt_secret.get_secret_value(), algorithms=["HS256"],
            audience=settings.jwt_audience, issuer=settings.jwt_issuer, options=required,
        )  # fmt: skip
    raise jwt.InvalidTokenError(f"tokens signed with {alg} are not accepted here")


def get_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Principal:
    if credentials is None:
        raise _unauthorized()
    try:
        claims = verify(credentials.credentials, settings)
        return Principal(
            user_id=claims["sub"],
            tenant_id=claims.get("tenant_id"),
            roles=claims.get("roles", []),
        )
    except (jwt.InvalidTokenError, jwt.PyJWKClientError, ValidationError) as error:
        raise _unauthorized() from error


def require_client(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
    if not principal.roles & CLIENT_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "a client role is required")
    return principal


def require_factory_dev(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
    if FACTORY_DEV not in principal.roles:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "the factory_dev role is required")
    return principal


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]
FactoryDevPrincipal = Annotated[Principal, Depends(require_factory_dev)]
ClientPrincipal = Annotated[Principal, Depends(require_client)]
