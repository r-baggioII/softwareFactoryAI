"""Voice calls through the API (ADR 22): the room, its token, and the worker's turns."""

import json
from collections.abc import Iterator
from typing import Any
from uuid import UUID, uuid4

import jwt
import pytest
from sfai_api.intake import get_intake
from sfai_api.main import app
from sfai_api.orchestration import get_orchestrator
from sfai_api.settings import get_settings
from sfai_intake import Intake
from sfai_schemas import WorkflowInput

LK_KEY, LK_SECRET = "lk-test-key", "lk-test-secret-that-is-long-enough-000"
VOICE_SECRET = "voice-test-secret-that-is-long-enough-00"


class Scripted:
    def __init__(self) -> None:
        self.answers: list[dict[str, Any]] = []

    def complete_json(
        self,
        messages: list[dict[str, str]],
        *,
        name: str,
        schema: dict[str, Any],
        max_tokens: int = 4000,
    ) -> dict[str, Any]:
        return self.answers.pop(0)


class FakeOrchestrator:
    async def start(self, start: WorkflowInput) -> bool:
        return True

    async def signal(self, workitem_id: UUID, name: str, arg: object) -> None:
        pass


@pytest.fixture
def voice(client, monkeypatch) -> Iterator[Scripted]:
    settings = get_settings()
    for name, value in [
        ("livekit_api_key", LK_KEY),
        ("livekit_api_secret", LK_SECRET),
        ("voice_token_secret", VOICE_SECRET),
    ]:
        from pydantic import SecretStr

        monkeypatch.setattr(settings, name, SecretStr(value))
    model = Scripted()
    app.dependency_overrides[get_intake] = lambda: Intake(model)
    app.dependency_overrides[get_orchestrator] = lambda: FakeOrchestrator()
    yield model
    app.dependency_overrides.pop(get_intake, None)
    app.dependency_overrides.pop(get_orchestrator, None)


def start(client, headers) -> dict[str, Any]:
    response = client.post("/voice/sessions", json={"repo": "acme/shop"}, headers=headers)
    assert response.status_code == 201, response.text
    return dict(response.json())


def test_a_call_gets_a_room_that_dispatches_the_worker(client, tenant, auth, voice) -> None:
    call = start(client, auth(tenant))
    sid = call["session"]["id"]
    assert call["room"] == f"intake-{sid}" and call["url"].startswith("ws")
    claims = jwt.decode(
        call["token"], LK_SECRET, algorithms=["HS256"], options={"verify_aud": False}
    )
    assert claims["video"]["roomJoin"] is True and claims["video"]["room"] == call["room"]
    (agent,) = claims["roomConfig"]["agents"]
    assert agent["agentName"] == "sfai-intake"
    meta = json.loads(agent["metadata"])
    assert meta["intake_session_id"] == sid
    assert meta["greeting"].startswith("Esta llamada se transcribe")  # consent first
    worker = jwt.decode(
        meta["voice_token"], VOICE_SECRET, algorithms=["HS256"], audience="sfai-voice"
    )
    assert worker["intake_session_id"] == sid and worker["tenant_id"] == str(tenant)


def test_the_worker_takes_turns_for_its_session_only(client, tenant, auth, voice) -> None:
    me = auth(tenant)
    call = start(client, me)
    sid = call["session"]["id"]
    agent = jwt.decode(
        call["token"], LK_SECRET, algorithms=["HS256"], options={"verify_aud": False}
    )["roomConfig"]["agents"][0]
    worker = {"Authorization": f"Bearer {json.loads(agent['metadata'])['voice_token']}"}
    voice.answers.append(
        {"reply": "¿En qué pantalla?", "summary": None, "confirmed": False, "language": "es"}
    )
    turn = client.post(
        f"/voice/sessions/{sid}/turns", json={"text": "quiero buscar"}, headers=worker
    )
    assert turn.status_code == 200 and turn.json()["reply"] == "¿En qué pantalla?"
    # The client sees the call's words in the same session.
    lines = client.get(f"/intake/sessions/{sid}", headers=me).json()["messages"]
    assert [m["text"] for m in lines[-2:]] == ["quiero buscar", "¿En qué pantalla?"]
    # The token is good for this session only, and a client's own token is not a voice token.
    other = start(client, me)["session"]["id"]
    assert (
        client.post(
            f"/voice/sessions/{other}/turns", json={"text": "x"}, headers=worker
        ).status_code
        == 403
    )
    assert (
        client.post(f"/voice/sessions/{sid}/turns", json={"text": "x"}, headers=me).status_code
        == 401
    )
    assert client.post(f"/voice/sessions/{uuid4()}/turns", json={"text": "x"}).status_code == 401


def test_voice_needs_its_settings(client, tenant, auth, monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "voice_token_secret", None)
    response = client.post("/voice/sessions", json={"repo": "acme/shop"}, headers=auth(tenant))
    assert response.status_code == 503
