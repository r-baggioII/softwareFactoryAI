"""One turn of an intake session (ADR 19). No database: the API stores the state.

talking  ── a summary that becomes a valid Spec ──▶ proposed (the Spec is read back)
proposed ── the client says yes ──────────────────▶ confirmed (the API creates the Work Item)
proposed ── anything else ─────────────────────────▶ talking, or a new proposal
"""

from dataclasses import dataclass, field, replace
from typing import Literal

from opentelemetry import trace
from sfai_schemas import Spec

from sfai_intake.conversation import Message, next_turn
from sfai_intake.llm import ChatModel
from sfai_intake.writer import SpecProblem, readback, write_spec

tracer = trace.get_tracer("sfai.intake")

State = Literal["talking", "proposed", "confirmed"]

GREETING = {
    "es": "Hola. Contame qué te gustaría cambiar en la aplicación, o qué problema encontraste.",
    "en": "Hi. Tell me what you would like to change in the application, or what problem "
    "you found.",
}
DONE = {
    "es": "Listo: ya está en manos del equipo de desarrollo. Podés seguirlo en el portal.",
    "en": "Done: it is with the development team now. You can follow it in the portal.",
}


@dataclass(frozen=True)
class SessionState:
    repo: str
    state: State = "talking"
    messages: list[Message] = field(default_factory=list)
    language: str = "es"
    summary: str | None = None
    spec: Spec | None = None


@dataclass(frozen=True)
class Outcome:
    session: SessionState
    reply: str
    confirmed: Spec | None = None  # set on the turn the client says yes


class Intake:
    def __init__(self, model: ChatModel) -> None:
        self.model = model

    @staticmethod
    def greeting(language: str = "es") -> str:
        return GREETING.get(language, GREETING["en"])

    def handle(self, s: SessionState, text: str) -> Outcome:
        """The client said `text`. Raises ModelError if the model cannot be reached."""
        if s.state == "confirmed":
            raise ValueError("this session is already confirmed")
        with tracer.start_as_current_span("intake.turn", attributes={"state": s.state}) as span:
            outcome = self._handle(s, text)
            span.set_attribute("next_state", outcome.session.state)
            return outcome

    def _handle(self, s: SessionState, text: str) -> Outcome:
        heard = [*s.messages, Message(role="client", text=text)]
        turn = next_turn(self.model, s.repo, heard)
        if s.state == "proposed" and s.spec is not None and turn.confirmed:
            reply = DONE.get(s.language, DONE["en"])
            done = replace(s, state="confirmed", messages=[*heard, _agent(reply)])
            return Outcome(done, reply, confirmed=s.spec)
        if turn.summary:
            try:
                spec = write_spec(self.model, turn.summary, turn.language)
            except SpecProblem as problem:
                note = Message(
                    role="platform",
                    text=(
                        "Your summary could not become a specification: "
                        + str(problem)
                        + ". Ask the client, in one question, for what is missing. "
                        "Answer with summary null."
                    ),
                )
                again = next_turn(self.model, s.repo, [*heard, note])
                talking = replace(
                    s,
                    state="talking",
                    language=turn.language,
                    messages=[*heard, note, _agent(again.reply)],
                    summary=None,
                    spec=None,
                )
                return Outcome(talking, again.reply)
            reply = readback(spec)
            proposed = replace(
                s,
                state="proposed",
                language=turn.language,
                messages=[*heard, _agent(reply)],
                summary=turn.summary,
                spec=spec,
            )
            return Outcome(proposed, reply)
        talking = replace(
            s,
            state="talking",
            language=turn.language,
            messages=[*heard, _agent(turn.reply)],
            summary=None,
            spec=None,
        )
        return Outcome(talking, turn.reply)


def _agent(text: str) -> Message:
    return Message(role="agent", text=text)
