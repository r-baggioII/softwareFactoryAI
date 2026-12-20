"""Who is calling, and for which tenant. Only the verified token decides both."""

from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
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


def get_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Principal:
    if credentials is None:
        raise _unauthorized()
    try:
        claims = jwt.decode(
            credentials.credentials,
            settings.jwt_secret.get_secret_value(),
            algorithms=["HS256"],
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            options={"require": ["exp", "sub", "aud", "iss"]},
        )
        return Principal(
            user_id=claims["sub"],
            tenant_id=claims.get("tenant_id"),
            roles=claims.get("roles", []),
        )
    except (jwt.InvalidTokenError, ValidationError) as error:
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
