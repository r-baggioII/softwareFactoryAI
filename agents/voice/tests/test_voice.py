"""The voice worker without LiveKit or Cartesia: a fake API and a fake session."""

import json

import httpx
import pytest
from livekit.agents import llm
from sfai_voice.worker import Call, IntakeApi, IntakeVoice, speakable

pytestmark = pytest.mark.anyio

META = json.dumps(
    {
        "intake_session_id": "s1",
        "voice_token": "vt",
        "language": "es",
        "greeting": "Esta llamada se transcribe para armar tu pedido. Hola.",
    }
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class FakeSession:
    def __init__(self) -> None:
        self.said: list[str] = []

    def say(self, text: str, **kwargs: object) -> None:
        self.said.append(text)


def voice(
    monkeypatch, replies: list[tuple[int, dict[str, object]]]
) -> tuple[IntakeVoice, FakeSession, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        status, body = replies.pop(0)
        return httpx.Response(status, json=body)

    api = IntakeApi("http://api", Call.from_metadata(META), transport=httpx.MockTransport(handler))
    agent = IntakeVoice(api)
    session = FakeSession()
    monkeypatch.setattr(IntakeVoice, "session", property(lambda self: session))
    return agent, session, seen


def heard(text: str) -> llm.ChatMessage:
    return llm.ChatMessage(role="user", content=[text])


async def test_it_greets_with_the_consent_notice(monkeypatch) -> None:
    agent, session, _ = voice(monkeypatch, [])
    await agent.on_enter()
    assert session.said == ["Esta llamada se transcribe para armar tu pedido. Hola."]


async def test_each_turn_goes_to_the_intake_and_the_reply_is_spoken(monkeypatch) -> None:
    agent, session, seen = voice(
        monkeypatch, [(200, {"reply": "¿En qué pantalla?", "session": {"state": "talking"}})]
    )
    await agent.on_user_turn_completed(llm.ChatContext(), heard("quiero buscar tableros"))
    assert session.said == ["¿En qué pantalla?"]
    request = seen[0]
    assert request.url.path == "/voice/sessions/s1/turns"
    assert request.headers["authorization"] == "Bearer vt"
    assert json.loads(request.content) == {"text": "quiero buscar tableros"}


async def test_a_confirmation_ends_with_a_goodbye_and_no_more_turns(monkeypatch) -> None:
    agent, session, seen = voice(
        monkeypatch,
        [
            (
                200,
                {"reply": "Listo: ya está en manos del equipo.", "session": {"state": "confirmed"}},
            )
        ],
    )
    await agent.on_user_turn_completed(llm.ChatContext(), heard("sí"))
    assert session.said[-1].startswith("Gracias. Podés seguir tu pedido")
    await agent.on_user_turn_completed(llm.ChatContext(), heard("algo más"))
    assert len(seen) == 1


async def test_an_api_error_asks_the_client_to_repeat(monkeypatch) -> None:
    agent, session, _ = voice(monkeypatch, [(502, {"detail": "the model did not answer"})])
    await agent.on_user_turn_completed(llm.ChatContext(), heard("hola"))
    assert session.said == ["Perdón, no te escuché bien. ¿Me lo repetís?"]


async def test_silence_is_not_a_turn(monkeypatch) -> None:
    agent, session, seen = voice(monkeypatch, [])
    await agent.on_user_turn_completed(llm.ChatContext(), heard("   "))
    assert seen == [] and session.said == []


def test_the_read_back_is_made_speakable() -> None:
    assert (
        speakable("Dice «Buscar tableros».\n\nLo vamos a dar")
        == "Dice Buscar tableros.\nLo vamos a dar"
    )


async def test_a_slow_reply_is_announced(monkeypatch) -> None:
    import asyncio

    from sfai_voice import worker

    monkeypatch.setattr(worker, "THINKING_S", 0.05)
    agent, session, _ = voice(
        monkeypatch, [(200, {"reply": "Esto es lo que entendí.", "session": {"state": "proposed"}})]
    )
    slow = agent.api.http._transport  # delay the fake API past THINKING_S
    original = slow.handle_async_request

    async def late(request):  # type: ignore[no-untyped-def]
        await asyncio.sleep(0.2)
        return await original(request)

    monkeypatch.setattr(slow, "handle_async_request", late)
    await agent.on_user_turn_completed(llm.ChatContext(), heard("eso es todo"))
    assert session.said == ["Un momento, lo anoto.", "Esto es lo que entendí."]
