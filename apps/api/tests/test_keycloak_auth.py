"""Keycloak's RS256 tokens (ADR 20), with a key made here playing the realm's."""

import time
from typing import Any
from uuid import UUID, uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sfai_api import auth
from sfai_api.settings import Settings, get_settings

ISSUER = "http://localhost:18180/realms/sfai"
REALM_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeJWKS:
    """What PyJWKClient gives back: the realm's public key."""

    class Signing:
        key = REALM_KEY.public_key()

    def get_signing_key_from_jwt(self, token: str) -> "FakeJWKS.Signing":
        return self.Signing()


@pytest.fixture
def realm(monkeypatch) -> None:
    monkeypatch.setattr(auth, "jwks_client", lambda settings: FakeJWKS())
    monkeypatch.setattr(get_settings(), "keycloak_issuer", ISSUER)


def keycloak_token(tenant: UUID, *, key: Any = REALM_KEY, **overrides: Any) -> str:
    claims: dict[str, Any] = {
        "iss": ISSUER,
        "aud": "sfai-api",
        "sub": str(uuid4()),
        "tenant_id": str(tenant),
        "roles": ["client_requester"],
        "exp": int(time.time()) + 300,
        "azp": "sfai-portal",
    }
    claims.update(overrides)
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "realm-key"})


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_a_keycloak_token_gets_in_with_its_tenant(client, tenant, realm) -> None:
    response = client.get("/workitems", headers=bearer(keycloak_token(tenant)))
    assert response.status_code == 200


@pytest.mark.parametrize(
    "overrides",
    [
        {"aud": "another-api"},
        {"iss": "http://localhost:18180/realms/other"},
        {"exp": int(time.time()) - 10},
        {"key": OTHER_KEY},
    ],
    ids=["audience", "issuer", "expired", "another key"],
)
def test_a_bad_keycloak_token_is_refused(client, tenant, realm, overrides) -> None:
    token = keycloak_token(tenant, **overrides)
    assert client.get("/workitems", headers=bearer(token)).status_code == 401


def test_an_unsigned_token_is_refused(client, tenant, realm) -> None:
    claims = {
        "iss": ISSUER,
        "aud": "sfai-api",
        "sub": str(uuid4()),
        "tenant_id": str(tenant),
        "roles": ["client_requester"],
        "exp": int(time.time()) + 300,
    }
    token = jwt.encode(claims, None, algorithm="none")
    assert client.get("/workitems", headers=bearer(token)).status_code == 401


def test_roles_come_from_the_token(client, tenant, realm) -> None:
    dev = keycloak_token(tenant, roles=["factory_dev"])
    body = {
        "repo": "acme/shop",
        "spec": {
            "type": "change",
            "title": "t",
            "description": "d",
            "acceptance_criteria": [{"id": "AC1", "then": "x"}],
        },
    }
    assert client.post("/workitems", json=body, headers=bearer(dev)).status_code == 403


def test_dev_tokens_work_until_they_are_turned_off(client, tenant, auth, monkeypatch) -> None:
    assert client.get("/workitems", headers=auth(tenant)).status_code == 200
    monkeypatch.setattr(get_settings(), "dev_tokens", False)
    assert client.get("/workitems", headers=auth(tenant)).status_code == 401


def test_production_takes_keycloak_tokens_only() -> None:
    with pytest.raises(ValueError, match="Keycloak tokens only"):
        Settings(environment="production", jwt_secret="x" * 32)
    Settings(environment="production", jwt_secret="x" * 32, dev_tokens=False)
