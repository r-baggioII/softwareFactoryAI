"""Intake sessions through the API (ADR 19), with a scripted model and a fake Orchestrator."""

from collections.abc import Iterator
from typing import Any
from uuid import UUID

import pytest
from sfai_api.intake import get_intake
from sfai_api.main import app
from sfai_api.orchestration import get_orchestrator
from sfai_intake import Intake, ModelError
from sfai_schemas import WorkflowInput

SUMMARY = "El cliente quiere un campo de búsqueda arriba de la lista que filtre por nombre."
FIELDS = {
    "type": "feature",
    "title": "Buscar tableros",
    "acceptance_criteria": [
        {"given": None, "when": "escribo «plan»", "then": "se ven solo los tableros con «plan»"}
    ],
    "reproduction_steps": [],
    "out_of_scope": [],
    "affected_area": "Lista de tableros",
}


def turn(reply: str = "", summary: str | None = None, confirmed: bool = False) -> dict[str, Any]:
    return {"reply": reply, "summary": summary, "confirmed": confirmed, "language": "es"}


class Scripted:
    def __init__(self) -> None:
        self.answers: dict[str, list[dict[str, Any]]] = {"intake_turn": [], "spec_fields": []}
        self.down = False

    def complete_json(
        self,
        messages: list[dict[str, str]],
        *,
        name: str,
        schema: dict[str, Any],
        max_tokens: int = 1200,
    ) -> dict[str, Any]:
        if self.down:
            raise ModelError("the model is off")
        return self.answers[name].pop(0)


class FakeOrchestrator:
    def __init__(self) -> None:
        self.started: list[WorkflowInput] = []

    async def start(self, start: WorkflowInput) -> bool:
        self.started.append(start)
        return True

    async def signal(self, workitem_id: UUID, name: str, arg: object) -> None:
        pass


@pytest.fixture
def model(client) -> Iterator[Scripted]:
    scripted = Scripted()
    orchestrator = FakeOrchestrator()
    app.dependency_overrides[get_intake] = lambda: Intake(scripted)
    app.dependency_overrides[get_orchestrator] = lambda: orchestrator
    scripted.orchestrator = orchestrator  # type: ignore[attr-defined]
    yield scripted
    app.dependency_overrides.pop(get_intake, None)
    app.dependency_overrides.pop(get_orchestrator, None)


def test_a_conversation_becomes_a_confirmed_work_item(client, tenant, auth, model) -> None:
    me = auth(tenant)  # one user: a session is theirs only
    started = client.post("/intake/sessions", json={"repo": "acme/shop"}, headers=me)
    assert started.status_code == 201
    session = started.json()["session"]
    assert started.json()["reply"].startswith("Hola")
    sid = session["id"]

    model.answers["intake_turn"] += [
        turn("¿Qué querés buscar?"),
        turn("", SUMMARY),
        turn("", confirmed=True),
    ]
    model.answers["spec_fields"] += [FIELDS]
    first = client.post(
        f"/intake/sessions/{sid}/messages", json={"text": "tengo muchos tableros"}, headers=me
    ).json()
    assert first["reply"] == "¿Qué querés buscar?" and first["session"]["state"] == "talking"
    proposed = client.post(
        f"/intake/sessions/{sid}/messages", json={"text": "por nombre"}, headers=me
    ).json()
    assert proposed["session"]["state"] == "proposed"
    assert SUMMARY in proposed["reply"] and "se ven solo los tableros" in proposed["reply"]
    assert proposed["session"]["spec"]["description"] == SUMMARY
    done = client.post(f"/intake/sessions/{sid}/messages", json={"text": "sí"}, headers=me).json()
    assert done["session"]["state"] == "confirmed"

    item_id = done["session"]["workitem_id"]
    item = client.get(f"/workitems/{item_id}", headers=me).json()
    assert item["state"] == "spec_confirmed"
    assert item["spec"]["title"] == "Buscar tableros"
    assert item["trace_id"] == session["trace_id"]  # the conversation and the work: one trace
    assert [s.workitem_id for s in model.orchestrator.started] == [UUID(item_id)]  # type: ignore[attr-defined]
    actions = [e["action"] for e in client.get(f"/workitems/{item_id}/audit", headers=me).json()]
    assert actions == ["workitem.created", "workitem.state_changed"]
    # The client sees only their conversation, in order.
    roles = [
        m["role"] for m in client.get(f"/intake/sessions/{sid}", headers=me).json()["messages"]
    ]
    assert roles == ["agent", "client", "agent", "client", "agent", "client", "agent"]
    again = client.post(f"/intake/sessions/{sid}/messages", json={"text": "otra cosa"}, headers=me)
    assert again.status_code == 409


def test_sessions_belong_to_their_user_and_tenant(
    client, tenant, other_tenant, auth, model
) -> None:
    me = auth(tenant)
    sid = client.post("/intake/sessions", json={"repo": "acme/shop"}, headers=me).json()["session"][
        "id"
    ]
    for outsider in (auth(tenant), auth(other_tenant)):  # another user; another tenant
        assert client.get(f"/intake/sessions/{sid}", headers=outsider).status_code == 404
    unknown = client.post("/intake/sessions", json={"repo": "acme/other"}, headers=me)
    assert unknown.status_code == 404


def test_a_model_that_does_not_answer_changes_nothing(client, tenant, auth, model) -> None:
    me = auth(tenant)
    sid = client.post("/intake/sessions", json={"repo": "acme/shop"}, headers=me).json()["session"][
        "id"
    ]
    model.down = True
    response = client.post(f"/intake/sessions/{sid}/messages", json={"text": "hola"}, headers=me)
    assert response.status_code == 502
    assert len(client.get(f"/intake/sessions/{sid}", headers=me).json()["messages"]) == 1


def test_factory_roles_cannot_open_sessions(client, tenant, auth, model) -> None:
    dev = auth(tenant, roles=("factory_dev",))
    assert (
        client.post("/intake/sessions", json={"repo": "acme/shop"}, headers=dev).status_code == 403
    )
