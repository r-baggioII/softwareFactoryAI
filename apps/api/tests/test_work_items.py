from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest
from sfai_api.dev import make_token
from sfai_api.settings import get_settings

BODY = {
    "repo": "acme/shop",
    "spec": {
        "type": "bug",
        "title": "Total is wrong",
        "description": "The cart total ignores the discount.",
        "acceptance_criteria": [{"id": "AC1", "then": "the total includes the discount"}],
        "reproduction_steps": ["Add an item", "Apply a discount"],
    },
}


def test_create_then_read(client, tenant, auth) -> None:
    headers = auth(tenant)
    response = client.post("/workitems", json=BODY, headers=headers)
    assert response.status_code == 201
    created = response.json()
    assert created["state"] == "draft"
    assert created["tenant_id"] == str(tenant)
    assert created["spec_version"] == 1
    assert created["budget_usd"] == "2.00"
    assert created["branch"] is None

    fetched = client.get(f"/workitems/{created['id']}", headers=headers).json()
    assert fetched["spec"] == created["spec"]
    assert fetched["trace_id"] == created["trace_id"]
    assert [i["id"] for i in client.get("/workitems", headers=headers).json()] == [created["id"]]


def test_tenants_cannot_see_each_other(client, tenant, other_tenant, auth) -> None:
    created = client.post("/workitems", json=BODY, headers=auth(tenant)).json()
    outsider = auth(other_tenant)
    assert client.get(f"/workitems/{created['id']}", headers=outsider).status_code == 404
    assert client.get("/workitems", headers=outsider).json() == []


def test_unregistered_repository_is_refused(client, tenant, auth) -> None:
    response = client.post("/workitems", json=BODY | {"repo": "someone/else"}, headers=auth(tenant))
    assert response.status_code == 404


@pytest.mark.parametrize("field", ["tenant_id", "budget_usd", "state"])
def test_server_controlled_fields_are_refused(client, tenant, auth, field) -> None:
    response = client.post("/workitems", json=BODY | {field: "x"}, headers=auth(tenant))
    assert response.status_code == 422


def test_only_client_roles_create(client, tenant, auth) -> None:
    headers = auth(tenant, roles=("factory_dev",))
    assert client.post("/workitems", json=BODY, headers=headers).status_code == 403


def test_bad_tokens_are_refused(client, tenant) -> None:
    settings = get_settings()
    claims = {
        "sub": str(uuid4()),
        "tenant_id": str(tenant),
        "roles": ["client_requester"],
        "aud": settings.jwt_audience,
        "iss": settings.jwt_issuer,
        "exp": datetime.now(UTC) + timedelta(hours=1),
    }
    secret = settings.jwt_secret.get_secret_value()
    no_tenant = {k: v for k, v in claims.items() if k != "tenant_id"}
    bad = [
        "garbage",
        jwt.encode(claims, "another-secret-that-is-32-chars-long", algorithm="HS256"),
        jwt.encode(claims, None, algorithm="none"),
        jwt.encode(claims | {"aud": "other"}, secret, algorithm="HS256"),
        jwt.encode(claims | {"exp": datetime.now(UTC) - timedelta(1)}, secret, algorithm="HS256"),
        jwt.encode(no_tenant, secret, algorithm="HS256"),
    ]
    assert client.get("/workitems").status_code == 401
    for token in bad:
        response = client.get("/workitems", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401


def test_dev_tokens_are_disabled_in_production() -> None:
    settings = get_settings().model_copy(update={"environment": "production"})
    with pytest.raises(RuntimeError):
        make_token(settings, tenant_id=uuid4(), user_id=uuid4(), roles=[])


def test_each_work_item_owns_one_trace(client, tenant, auth, spans) -> None:
    forged = "00-" + "a" * 32 + "-" + "b" * 16 + "-01"
    created = client.post(
        "/workitems", json=BODY, headers=auth(tenant) | {"traceparent": forged}
    ).json()
    assert created["trace_id"] != "a" * 32

    finished = {span.name: span for span in spans.get_finished_spans()}
    assert finished.keys() == {"work_item", "work_item.persist"}
    assert finished["work_item"].parent is None
    for span in finished.values():
        assert format(span.context.trace_id, "032x") == created["trace_id"]
        assert span.attributes["workitem_id"] == created["id"]
        assert span.attributes["tenant_id"] == str(tenant)
