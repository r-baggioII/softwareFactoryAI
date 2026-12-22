"""`sfai-voice`: the Voice Agent's worker (spec §7.3, ADR 22).

LiveKit dispatches it into a call's room by name (`sfai-intake`). It listens to the client,
with Cartesia's speech-to-text and Silero's voice activity detection, and speaks with
Cartesia's text-to-speech. It has no model of its own: each time the client finishes
speaking, the transcript goes to the API's intake (`POST /voice/sessions/{id}/turns`), and the
reply is what it says. The conversation, the Spec and the Work Item are the intake's.

`sfai-voice dev` (or `start`) needs LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET and
CARTESIA_API_KEY in the environment (`make voice` loads them from .env).
"""

import asyncio
import json
import logging
from dataclasses import dataclass

import httpx
from livekit.agents import Agent, AgentServer, AgentSession, JobContext, cli, llm
from livekit.agents.voice.events import UserInputTranscribedEvent
from livekit.plugins import cartesia, silero
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger("sfai.voice")

AGENT_NAME = "sfai-intake"
SORRY = {
    "es": "Perdón, no te escuché bien. ¿Me lo repetís?",
    "en": "Sorry, I did not catch that. Could you say it again?",
}
ONE_MOMENT = {
    "es": "Un momento, lo anoto.",
    "en": "One moment, I am writing it down.",
}
THINKING_S = 3.0  # say ONE_MOMENT if the intake takes longer than this
GOODBYE = {
    "es": "Gracias. Podés seguir tu pedido en el portal. ¡Hasta luego!",
    "en": "Thank you. You can follow your request in the portal. Goodbye!",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SFAI_", extra="ignore")

    api_url: str = "http://127.0.0.1:18000"
    voice_tts_voice: str = "3597a26f-80ef-4bd5-8101-9699bc764917"  # Cartesia's "Ximena", es
    voice_tts_model: str = "sonic-3"


@dataclass(frozen=True)
class Call:
    """What the API put in the dispatch: one intake session, and a token for it."""

    session_id: str
    voice_token: str
    greeting: str
    language: str

    @classmethod
    def from_metadata(cls, metadata: str) -> "Call":
        m = json.loads(metadata)
        return cls(m["intake_session_id"], m["voice_token"], m["greeting"], m.get("language", "es"))


class IntakeApi:
    def __init__(
        self, base_url: str, call: Call, transport: httpx.AsyncBaseTransport | None = None
    ):
        self.call = call
        self.http = httpx.AsyncClient(
            base_url=base_url,
            headers={"Authorization": f"Bearer {call.voice_token}"},
            timeout=180,  # a turn that writes the Spec takes ~20 s on Qwen4
            transport=transport,
        )

    async def turn(self, text: str) -> tuple[str, str]:
        """The intake's reply to what the client said, and the session's state after it."""
        r = await self.http.post(
            f"/voice/sessions/{self.call.session_id}/turns", json={"text": text}
        )
        r.raise_for_status()
        body = r.json()
        return str(body["reply"]), str(body["session"]["state"])


def speakable(text: str) -> str:
    """The read-back is written for the eye: drop list numbers' periods and quote marks."""
    return text.replace("«", "").replace("»", "").replace("\n\n", "\n")


class IntakeVoice(Agent):
    def __init__(self, api: IntakeApi) -> None:
        super().__init__(instructions="Unused: the intake writes every reply.")
        self.api = api
        self.done = False

    async def on_enter(self) -> None:
        self.session.say(self.api.call.greeting, allow_interruptions=False)

    async def on_user_turn_completed(
        self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage
    ) -> None:
        """The client finished speaking. With no LLM in the session, nothing else replies."""
        text = (new_message.text_content or "").strip()
        logger.info("turn completed: %d characters", len(text))
        if not text or self.done:
            return
        language = self.api.call.language
        pending = asyncio.ensure_future(self.api.turn(text))
        try:
            try:
                reply, state = await asyncio.wait_for(asyncio.shield(pending), THINKING_S)
            except TimeoutError:
                # Writing the Spec takes ~20-40 s on Qwen4: silence that long sounds like a
                # dropped call.
                self.session.say(ONE_MOMENT.get(language, ONE_MOMENT["en"]))
                reply, state = await pending
        except httpx.HTTPError:
            logger.exception("intake turn failed")
            self.session.say(SORRY.get(language, SORRY["en"]))
            return
        self.session.say(speakable(reply))
        if state == "confirmed":
            self.done = True
            self.session.say(GOODBYE.get(language, GOODBYE["en"]), allow_interruptions=False)


server = AgentServer()


@server.rtc_session(agent_name=AGENT_NAME)
async def entrypoint(ctx: JobContext) -> None:
    settings = Settings()
    call = Call.from_metadata(ctx.job.metadata)
    language = call.language
    session: AgentSession[None] = AgentSession(
        stt=cartesia.STT(language=language),
        tts=cartesia.TTS(
            model=settings.voice_tts_model, voice=settings.voice_tts_voice, language=language
        ),
        vad=silero.VAD.load(),
        # Everything local and explicit. Left to choose, the session sends the call's audio to
        # LiveKit Cloud's turn and interruption detectors (seen in the first call). People
        # pause between sentences: a turn ends after 1.2 s of silence, not 0.5 s. What the
        # client says over the greeting is kept, not dropped.
        turn_handling={
            "turn_detection": "vad",
            "endpointing": {"mode": "fixed", "min_delay": 1.2, "max_delay": 6.0},
            "interruption": {"mode": "vad", "discard_audio_if_uninterruptible": False},
            "preemptive_generation": {"enabled": False},
        },
    )

    @session.on("user_input_transcribed")
    def _transcribed(event: UserInputTranscribedEvent) -> None:
        # What the client said is already in the session; this shows what was lost and when.
        if event.is_final:
            logger.info("transcribed: %s", event.transcript)

    await session.start(agent=IntakeVoice(IntakeApi(settings.api_url, call)), room=ctx.room)


def main() -> None:
    cli.run_app(server)
