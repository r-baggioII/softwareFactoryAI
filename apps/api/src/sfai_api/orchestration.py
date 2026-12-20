"""The API's side of the Orchestrator (ADR 13): start and signal Work Item workflows.

It starts workflows by name, so the API carries no workflow code. Tests replace
``get_orchestrator`` with a fake.
"""

import asyncio
from typing import Annotated, Protocol
from uuid import UUID

from fastapi import Depends
from pydantic import BaseModel
from pydantic_settings import BaseSettings, SettingsConfigDict
from sfai_schemas import TASK_QUEUE, WORKFLOW, WorkflowInput, workflow_id
from temporalio.client import Client
from temporalio.common import WorkflowIDReusePolicy
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.exceptions import WorkflowAlreadyStartedError


class OrchestratorUnavailable(RuntimeError):
    pass


class Orchestrator(Protocol):
    async def start(self, start: WorkflowInput) -> bool:
        """Start the Work Item's workflow. False when it is already running."""
        ...

    async def signal(self, workitem_id: UUID, name: str, arg: BaseModel) -> None: ...


class TemporalSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SFAI_", extra="ignore")

    temporal_address: str = "127.0.0.1:17233"
    temporal_namespace: str = "sfai"


class TemporalOrchestrator:
    def __init__(self, settings: TemporalSettings) -> None:
        self.settings = settings
        self._client: Client | None = None
        self._lock = asyncio.Lock()

    async def client(self) -> Client:
        async with self._lock:
            if self._client is None:
                try:
                    self._client = await Client.connect(
                        self.settings.temporal_address,
                        namespace=self.settings.temporal_namespace,
                        data_converter=pydantic_data_converter,
                    )
                except RuntimeError as exc:
                    raise OrchestratorUnavailable(str(exc)) from exc
            return self._client

    async def start(self, start: WorkflowInput) -> bool:
        client = await self.client()
        try:
            await client.start_workflow(
                WORKFLOW,
                start,
                id=workflow_id(start.workitem_id),
                task_queue=TASK_QUEUE,
                # A Work Item has one workflow, ever: a second confirm finds the first.
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
            )
        except WorkflowAlreadyStartedError:
            return False
        return True

    async def signal(self, workitem_id: UUID, name: str, arg: BaseModel) -> None:
        client = await self.client()
        await client.get_workflow_handle(workflow_id(workitem_id)).signal(name, arg)


_orchestrator: TemporalOrchestrator | None = None


def get_orchestrator() -> Orchestrator:
    global _orchestrator
    if _orchestrator is None:
        _orchestrator = TemporalOrchestrator(TemporalSettings())
    return _orchestrator


OrchestratorDep = Annotated[Orchestrator, Depends(get_orchestrator)]
