"""Confirm, approve scope and cancel: the API's side of the Orchestrator (ADR 13)."""

from collections.abc import Iterator
from uuid import UUID

import pytest
from pydantic import BaseModel
from sfai_api.db import WorkItemRow, get_engine
from sfai_api.main import app
from sfai_api.orchestration import OrchestratorUnavailable, get_orchestrator
from sfai_api.settings import Settings, get_settings
from sfai_schemas import WorkflowInput
from sqlalchemy.orm import Session

BODY = {
    "repo": "acme/shop",
    "spec": {
        "type": "change",
        "title": "Rename the button",
        "description": "Save, not Submit.",
        "acceptance_criteria": [{"id": "AC1", "then": "the button says Save"}],
    },
}


class FakeOrchestrator:
    def __init__(self) -> None:
        self.started: list[WorkflowInput] = []
        self.signals: list[tuple[UUID, str, BaseModel]] = []
        self.down = False
        self.running: set[UUID] = set()

    async def start(self, start: WorkflowInput) -> bool:
        if self.down:
            raise OrchestratorUnavailable("down")
        self.started.append(start)
        new = start.workitem_id not in self.running
        self.running.add(start.workitem_id)
        return new

    async def signal(self, workitem_id: UUID, name: str, arg: BaseModel) -> None:
        self.signals.append((workitem_id, name, arg))


@pytest.fixture
def orchestrator(client) -> Iterator[FakeOrchestrator]:
    fake = FakeOrchestrator()
    app.dependency_overrides[get_orchestrator] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_orchestrator, None)


def _create(client, headers) -> dict[str, object]:
    response = client.post("/workitems", json=BODY, headers=headers)
    assert response.status_code == 201
    return dict(response.json())


def _set_state(workitem_id: object, state: str) -> None:
    with Session(get_engine()) as session:
        session.get_one(WorkItemRow, UUID(str(workitem_id))).state = state
        session.commit()


def test_confirm_starts_the_workflow_with_the_token_tenant(
    client, tenant, auth, orchestrator
) -> None:
    item = _create(client, auth(tenant))
    response = client.post(f"/workitems/{item['id']}/confirm", headers=auth(tenant))
    assert response.status_code == 202
    assert response.json()["state"] == "spec_confirmed"
    assert orchestrator.started == [WorkflowInput(workitem_id=item["id"], tenant_id=tenant)]
    events = client.get(f"/workitems/{item['id']}/audit", headers=auth(tenant)).json()
    assert events[-1]["action"] == "workitem.state_changed"
    assert events[-1]["actor_type"] == "user"
    assert events[-1]["payload"] == {"from": "draft", "to": "spec_confirmed"}
    # Again: safe, and no second state change.
    assert client.post(f"/workitems/{item['id']}/confirm", headers=auth(tenant)).status_code == 202
    assert len(client.get(f"/workitems/{item['id']}/audit", headers=auth(tenant)).json()) == 2


def test_confirm_when_the_orchestrator_is_down_can_be_retried(
    client, tenant, auth, orchestrator
) -> None:
    item = _create(client, auth(tenant))
    orchestrator.down = True
    assert client.post(f"/workitems/{item['id']}/confirm", headers=auth(tenant)).status_code == 503
    assert client.get(f"/workitems/{item['id']}", headers=auth(tenant)).json()["state"] == (
        "spec_confirmed"
    )
    orchestrator.down = False
    assert client.post(f"/workitems/{item['id']}/confirm", headers=auth(tenant)).status_code == 202
    assert len(orchestrator.started) == 1


def test_confirm_checks_tenant_role_and_state(
    client, tenant, other_tenant, auth, orchestrator
) -> None:
    item = _create(client, auth(tenant))
    url = f"/workitems/{item['id']}/confirm"
    assert client.post(url, headers=auth(other_tenant)).status_code == 404
    assert client.post(url, headers=auth(tenant, roles=("factory_dev",))).status_code == 403
    _set_state(item["id"], "developing")
    assert client.post(url, headers=auth(tenant)).status_code == 409
    assert orchestrator.started == []


def test_only_a_factory_dev_approves_scope(client, tenant, auth, orchestrator) -> None:
    item = _create(client, auth(tenant))
    url = f"/workitems/{item['id']}/approve-scope"
    dev = auth(tenant, roles=("factory_dev",))
    assert client.post(url, headers=dev).status_code == 409  # still a draft
    _set_state(item["id"], "awaiting_scope_approval")
    assert client.post(url, headers=auth(tenant)).status_code == 403
    assert client.post(url, headers=dev).status_code == 202
    [(workitem_id, name, _)] = orchestrator.signals
    assert (str(workitem_id), name) == (item["id"], "approve_scope")
    events = client.get(f"/workitems/{item['id']}/audit", headers=auth(tenant)).json()
    assert events[-1]["action"] == "scope.approved"


def test_cancel_a_draft_at_once_and_a_running_item_by_signal(
    client, tenant, auth, orchestrator
) -> None:
    draft = _create(client, auth(tenant))
    response = client.post(
        f"/workitems/{draft['id']}/cancel", json={"reason": "not needed"}, headers=auth(tenant)
    )
    assert response.json()["state"] == "cancelled"
    assert orchestrator.signals == []

    running = _create(client, auth(tenant))
    _set_state(running["id"], "developing")
    response = client.post(f"/workitems/{running['id']}/cancel", headers=auth(tenant))
    assert response.status_code == 202
    assert response.json()["state"] == "developing"  # the workflow moves it
    assert orchestrator.signals[0][1] == "cancel"

    _set_state(running["id"], "done")
    assert (
        client.post(f"/workitems/{running['id']}/cancel", headers=auth(tenant)).status_code == 409
    )


def test_the_operator_can_force_a_tier_and_the_demo_fault(
    client, tenant, auth, orchestrator, monkeypatch
) -> None:
    """ADR 18: workflow options come from the API's settings, never from the client."""
    settings = get_settings()
    monkeypatch.setattr(settings, "workflow_tier", "medium")
    monkeypatch.setattr(settings, "demo_fault", True)
    item = _create(client, auth(tenant))
    assert client.post(f"/workitems/{item['id']}/confirm", headers=auth(tenant)).status_code == 202
    (started,) = orchestrator.started
    assert (started.tier, started.demo_fault) == ("medium", True)


def test_production_refuses_the_demo_fault() -> None:
    with pytest.raises(ValueError, match="never production"):
        Settings(environment="production", demo_fault=True, jwt_secret="x" * 32)
