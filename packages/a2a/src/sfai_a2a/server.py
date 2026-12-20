"""An agent as an A2A server: one skill, one blocking job, JSON in and out (ADR 16).

The Orchestrator sends the job's input as the message's only JSON part; the server answers
at once with a task, runs the job in a thread, one at a time, and puts its output in the
task's `result` artifact. JSON travels as text with media type `application/json`, not as
A2A data parts: those are protobuf Structs, which keep every number as a double.

Inputs and outputs are pydantic-validated on both sides, and the Agent Card publishes their
JSON Schemas so a client can refuse a server it disagrees with.
"""

import asyncio
import hashlib
import hmac
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import uvicorn
from a2a.helpers import new_task_from_user_message, new_text_message
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentExtension,
    AgentInterface,
    AgentProvider,
    AgentSkill,
    HTTPAuthSecurityScheme,
    Part,
    SecurityRequirement,
    SecurityScheme,
    StringList,
    TaskNotCancelableError,
)
from google.protobuf.json_format import MessageToDict
from opentelemetry import propagate, trace
from pydantic import TypeAdapter, ValidationError
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("sfai.a2a")

SCHEMA_EXTENSION = "urn:sfai:a2a:schemas:v1"
RESULT = "result"
JSON = "application/json"
BEARER = "orchestrator"


def json_part(text: str) -> Part:
    return Part(text=text, media_type=JSON)


def json_texts(parts: Any) -> list[str]:
    return [p.text for p in parts if p.HasField("text") and p.media_type == JSON]


class Rejected(ValueError):
    """The input is well formed, but this server will not run it."""


@dataclass(frozen=True)
class Skill[I, O]:
    """What an agent does: `run` is blocking (sandboxes, models) and may take an hour."""

    id: str
    name: str
    description: str
    input_type: type[I]
    output_type: type[O]
    run: Callable[[I], O]
    # Checks an input before the run starts; raises Rejected.
    check: Callable[[I], None] = lambda _: None
    tags: list[str] = field(default_factory=list)


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def schema_digest(kind: type[Any]) -> str:
    return hashlib.sha256(canonical(TypeAdapter(kind).json_schema()).encode()).hexdigest()


def agent_card[I, O](skill: Skill[I, O], *, name: str, description: str, url: str,
                     version: str = "0.1.0") -> AgentCard:  # fmt: skip
    """Spec §10: name, skill, input and output schemas, auth."""
    return AgentCard(
        name=name,
        description=description,
        version=version,
        provider=AgentProvider(organization="Software Factory AI", url=url),
        supported_interfaces=[
            AgentInterface(
                url=url.rstrip("/") + "/", protocol_binding="JSONRPC", protocol_version="1.0"
            ),
        ],
        capabilities=AgentCapabilities(
            streaming=False,
            push_notifications=False,
            extensions=[
                AgentExtension(
                    uri=SCHEMA_EXTENSION,
                    description="JSON Schemas of the skill's input (the message's JSON part) "
                    f"and output (the task's `{RESULT}` artifact), with their SHA-256.",
                    required=False,
                    params={
                        "skill": skill.id,
                        "input": TypeAdapter(skill.input_type).json_schema(),
                        "output": TypeAdapter(skill.output_type).json_schema(),
                        "input_sha256": schema_digest(skill.input_type),
                        "output_sha256": schema_digest(skill.output_type),
                    },
                )
            ],
        ),
        security_schemes={
            BEARER: SecurityScheme(
                http_auth_security_scheme=HTTPAuthSecurityScheme(
                    scheme="Bearer", description="The Orchestrator's token (SFAI_A2A_TOKEN)."
                )
            )
        },
        security_requirements=[SecurityRequirement(schemes={BEARER: StringList(list=[])})],
        default_input_modes=[JSON],
        default_output_modes=[JSON],
        skills=[
            AgentSkill(
                id=skill.id,
                name=skill.name,
                description=skill.description,
                tags=skill.tags,
                input_modes=[JSON],
                output_modes=[JSON],
            ),
        ],
    )


class JobExecutor[I, O](AgentExecutor):
    def __init__(self, skill: Skill[I, O]) -> None:
        self.skill = skill
        self.input: TypeAdapter[I] = TypeAdapter(skill.input_type)
        self.output: TypeAdapter[O] = TypeAdapter(skill.output_type)
        self.lock = asyncio.Lock()  # one run at a time: the laptop has one sandbox slot

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        message = context.message
        if message is None:
            return
        task = context.current_task or new_task_from_user_message(message)
        await event_queue.enqueue_event(task)
        updater = TaskUpdater(event_queue, task.id, task.context_id)

        def say(text: str) -> Any:
            return new_text_message(text[:4000], context_id=task.context_id, task_id=task.id)

        texts = json_texts(message.parts)
        if len(texts) != 1:
            await updater.reject(say(f"send exactly one {JSON} part: the skill's input"))
            return
        try:
            request = self.input.validate_json(texts[0])
            self.skill.check(request)
        except (ValidationError, Rejected) as exc:
            await updater.reject(say(f"{type(exc).__name__}: {exc}"))
            return
        carrier = {
            k: v for k, v in MessageToDict(message.metadata).items() if isinstance(v, str)
        }  # the client's trace context (W3C traceparent)
        async with self.lock:
            await updater.start_work()
            with tracer.start_as_current_span(
                f"a2a.{self.skill.id}",
                context=propagate.extract(carrier),
                kind=trace.SpanKind.SERVER,
                attributes={"a2a.task_id": task.id, "a2a.context_id": task.context_id},
            ):
                try:
                    result = await asyncio.to_thread(self.skill.run, request)
                except Exception as exc:
                    logger.exception("task %s failed", task.id)
                    await updater.failed(say(f"{type(exc).__name__}: {exc}"))
                    return
        await updater.add_artifact(
            [json_part(self.output.dump_json(result).decode())],
            name=RESULT,
        )
        await updater.complete()

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        # A run in a sandbox has no cancellation hook yet (ADR 13).
        raise TaskNotCancelableError


class BearerAuth:
    """Every call but GET (the Agent Card) needs the Orchestrator's token."""

    def __init__(self, app: ASGIApp, token: str) -> None:
        if not token:
            raise ValueError("SFAI_A2A_TOKEN is empty: run scripts/bootstrap-env.sh")
        self.app = app
        self.expected = f"Bearer {token}".encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] != "GET":
            given = dict(scope["headers"]).get(b"authorization", b"")
            if not hmac.compare_digest(given, self.expected):
                response = JSONResponse({"error": "unauthorized"}, status_code=401,
                                        headers={"WWW-Authenticate": "Bearer"})  # fmt: skip
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def build_app[I, O](skill: Skill[I, O], card: AgentCard, token: str) -> ASGIApp:
    handler = DefaultRequestHandler(
        agent_executor=JobExecutor(skill), task_store=InMemoryTaskStore(), agent_card=card
    )
    app = Starlette(routes=[*create_agent_card_routes(card), *create_jsonrpc_routes(handler, "/")])
    return BearerAuth(app, token)


def serve(app: ASGIApp, url: str) -> None:
    """Listen where the Agent Card says the agent is."""
    parts = urlsplit(url)
    uvicorn.run(app, host=parts.hostname or "127.0.0.1", port=parts.port or 80,
                log_level="info")  # fmt: skip
