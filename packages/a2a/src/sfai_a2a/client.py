"""The Orchestrator's side: send a job to an agent, wait for its task, read the result.

Polling, not streaming: a Developer run lasts up to 75 minutes, and a poll is also when
the Temporal activity heartbeats. The client reads the Agent Card first and refuses an
agent whose skill or schemas differ from its own (ADR 16).
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
from a2a.client import A2ACardResolver, ClientConfig, ClientFactory
from a2a.helpers import get_message_text, new_message
from a2a.types import AgentCard, GetTaskRequest, Role, SendMessageRequest, Task, TaskState
from a2a.utils.constants import INTERRUPTED_TASK_STATES, TERMINAL_TASK_STATES
from google.protobuf.json_format import MessageToDict
from opentelemetry import propagate, trace
from pydantic import TypeAdapter

from sfai_a2a.server import RESULT, SCHEMA_EXTENSION, json_part, json_texts, schema_digest

tracer = trace.get_tracer("sfai.a2a")


class A2AError(RuntimeError):
    """The agent did not complete the task, or is not the agent we expected."""

    def __init__(self, message: str, state: str = "") -> None:
        super().__init__(f"{state}: {message}" if state else message)
        self.state = state


def check_card(card: AgentCard, skill_id: str, input_type: type[Any],
               output_type: type[Any]) -> None:  # fmt: skip
    if skill_id not in {s.id for s in card.skills}:
        raise A2AError(f"{card.name or 'the agent'} has no skill {skill_id!r}")
    for ext in card.capabilities.extensions:
        if ext.uri == SCHEMA_EXTENSION:
            params = MessageToDict(ext.params)
            if params.get("skill") != skill_id:
                continue
            if params.get("input_sha256") != schema_digest(input_type):
                raise A2AError(f"{card.name}: its input schema differs from ours")
            if params.get("output_sha256") != schema_digest(output_type):
                raise A2AError(f"{card.name}: its output schema differs from ours")
            return
    raise A2AError(f"{card.name}: its card does not publish the {skill_id!r} schemas")


def _status_text(task: Task) -> str:
    if task.status.HasField("message"):
        return get_message_text(task.status.message)
    return ""


@dataclass(frozen=True)
class RemoteSkill[I, O]:
    url: str
    token: str
    skill_id: str
    input_type: type[I]
    output_type: type[O]
    poll_s: float = 5.0
    # Polls that fail to reach the agent in a row before giving up.
    max_unreachable: int = 12

    def call(self, request: I, *, on_poll: Callable[[str], None] = lambda _: None,
             context_id: str | None = None) -> O:  # fmt: skip
        """Blocking: for the worker's thread pool."""
        return asyncio.run(self.acall(request, on_poll=on_poll, context_id=context_id))

    async def acall(self, request: I, *, on_poll: Callable[[str], None] = lambda _: None,
                    context_id: str | None = None) -> O:  # fmt: skip
        headers = {"Authorization": f"Bearer {self.token}"}
        async with httpx.AsyncClient(headers=headers, timeout=60) as http:
            card = await A2ACardResolver(http, self.url).get_agent_card()
            check_card(card, self.skill_id, self.input_type, self.output_type)
            config = ClientConfig(streaming=False, polling=True, httpx_client=http)
            client = ClientFactory(config).create(card)
            with tracer.start_as_current_span(
                f"a2a.send {self.skill_id}",
                kind=trace.SpanKind.CLIENT,
                attributes={"a2a.agent": card.name, "a2a.skill": self.skill_id},
            ) as span:
                body = TypeAdapter(self.input_type).dump_json(request).decode()
                message = new_message([json_part(body)], role=Role.ROLE_USER,
                                      context_id=context_id)  # fmt: skip
                carrier: dict[str, str] = {}
                propagate.inject(carrier)
                message.metadata.update(carrier)
                task: Task | None = None
                async for event in client.send_message(SendMessageRequest(message=message)):
                    if event.HasField("task"):
                        task = event.task
                if task is None:
                    raise A2AError(f"{card.name} answered without a task")
                span.set_attribute("a2a.task_id", task.id)
                task = await self._wait(client, task, on_poll)
                span.set_attribute("a2a.state", TaskState.Name(task.status.state))
            return self._result(card, task)

    async def _wait(self, client: Any, task: Task, on_poll: Callable[[str], None]) -> Task:
        unreachable = 0
        while task.status.state not in TERMINAL_TASK_STATES:
            if task.status.state in INTERRUPTED_TASK_STATES:
                # Spec §5 step 9 (a question for the client) comes with the portal (M4).
                raise A2AError(_status_text(task), TaskState.Name(task.status.state))
            on_poll(task.id)
            await asyncio.sleep(self.poll_s)
            try:
                task = await client.get_task(GetTaskRequest(id=task.id))
                unreachable = 0
            except httpx.TransportError as exc:
                unreachable += 1
                if unreachable >= self.max_unreachable:
                    raise A2AError(f"the agent stopped answering: {exc}") from exc
        return task

    def _result(self, card: AgentCard, task: Task) -> O:
        state = TaskState.Name(task.status.state)
        if task.status.state != TaskState.TASK_STATE_COMPLETED:
            raise A2AError(_status_text(task) or "no reason given", state)
        for artifact in task.artifacts:
            if artifact.name == RESULT:
                texts = json_texts(artifact.parts)
                if len(texts) == 1:
                    return TypeAdapter(self.output_type).validate_json(texts[0])
        raise A2AError(f"{card.name} completed without a {RESULT!r} artifact", state)
