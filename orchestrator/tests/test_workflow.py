"""The §9 state machine, run on Temporal's dev server (`make up`) with fake activities."""

import asyncio
import os
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from sfai_orchestrator.types import DevInput, DevOutcome, Move, Ref, Triage
from sfai_orchestrator.workflows import WorkItemWorkflow
from sfai_schemas import WORKFLOW, HumanAction, QAReport, Signal, WorkflowInput, WorkItemState
from temporalio import activity
from temporalio.client import Client, WorkflowHandle
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.exceptions import ApplicationError
from temporalio.worker import Worker

S = WorkItemState
ADDRESS = os.environ.get("SFAI_TEMPORAL_ADDRESS", "127.0.0.1:17233")
ME = HumanAction(by="factory_dev:test")
pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"  # Temporal's client and worker need asyncio


def green(iterations: int, budget: str = "1") -> DevOutcome:
    return DevOutcome(
        outcome="pushed",
        green=True,
        next_state=S.qa,
        iterations=iterations,
        budget_left_usd=Decimal(budget),
    )


@dataclass
class Fakes:
    """Scripted activities: what the workflow asked for, in order."""

    dev_results: list[DevOutcome] = field(default_factory=list)
    triage_result: Triage = field(
        default_factory=lambda: Triage(
            complexity="S",
            risk="low",
            human_review_required=False,
            needs_scope_approval=False,
            budget_usd=Decimal(2),
        )
    )
    moves: list[str] = field(default_factory=list)
    dev_inputs: list[DevInput] = field(default_factory=list)
    marked_ready: int = 0
    previews: list[str] = field(default_factory=list)
    preview_fails: bool = False

    def activities(self) -> list[Callable[..., Any]]:
        @activity.defn(name="move")
        async def move(m: Move) -> str:
            self.moves.append(f"{m.to.value}" + (f" ({m.reason})" if m.reason else ""))
            return m.to.value

        @activity.defn(name="triage")
        async def triage(ref: Ref) -> Triage:
            return self.triage_result

        @activity.defn(name="run_developer")
        async def run_developer(run: DevInput) -> DevOutcome:
            self.dev_inputs.append(run)
            return self.dev_results.pop(0)

        @activity.defn(name="mark_pr_ready")
        async def mark_pr_ready(ref: Ref) -> str:
            self.marked_ready += 1
            return "https://github.com/acme/shop/pull/1"

        @activity.defn(name="deploy_preview")
        async def deploy_preview(ref: Ref) -> str | None:
            if self.preview_fails:
                raise ApplicationError("the preview did not answer", non_retryable=True)
            self.previews.append("deployed")
            return f"http://sfai-preview-{ref.workitem_id.hex}:8080"

        @activity.defn(name="remove_preview")
        async def remove_preview(ref: Ref) -> None:
            self.previews.append("removed")

        return [move, triage, run_developer, mark_pr_ready, deploy_preview, remove_preview]

    def states(self) -> list[str]:
        return [m.split(" ")[0] for m in self.moves]


@pytest.fixture
async def client() -> Client:
    try:
        return await Client.connect(
            ADDRESS, namespace="sfai", data_converter=pydantic_data_converter
        )
    except RuntimeError as exc:
        pytest.fail(f"Temporal is not reachable at {ADDRESS}: run `make up` ({exc})")


@dataclass
class Running:
    fakes: Fakes
    start: Callable[..., Any]


@pytest.fixture
async def env(client: Client) -> AsyncIterator[Running]:
    fakes = Fakes()
    queue = f"test-{uuid4()}"
    async with Worker(
        client, task_queue=queue, workflows=[WorkItemWorkflow], activities=fakes.activities()
    ):

        async def start(**kwargs: Any) -> WorkflowHandle[Any, Any]:
            start = WorkflowInput(workitem_id=uuid4(), tenant_id=uuid4(), **kwargs)
            return await client.start_workflow(
                WORKFLOW, start, id=f"test-{start.workitem_id}", task_queue=queue
            )

        yield Running(fakes, start)


async def reach(handle: WorkflowHandle[Any, Any], state: WorkItemState) -> None:
    for _ in range(200):
        if await handle.query("state") == state.value:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"never reached {state}; at {await handle.query('state')}")


async def test_dev_qa_fail_dev_qa_pass_pr_ready_merged_done(env: Running) -> None:
    """The "done when" of M3, with a person giving the QA verdicts until slice 4."""
    env.fakes.dev_results = [green(1), green(2)]
    handle = await env.start()
    await reach(handle, S.qa)
    report = QAReport(verdict="fail", failures=["the badge says 0"], source="human")
    await handle.signal(Signal.QA_VERDICT, report)
    await reach(handle, S.developing)
    await reach(handle, S.qa)
    await handle.signal(Signal.QA_VERDICT, QAReport(verdict="pass"))
    await reach(handle, S.pr_ready)
    await handle.signal(Signal.MERGED, ME)
    await reach(handle, S.merged)
    await handle.signal(Signal.ACCEPTED, ME)
    assert await handle.result() == "done"
    assert env.fakes.states() == [
        "developing", "qa", "developing", "qa", "pr_ready", "merged", "accepted", "done",
    ]  # fmt: skip
    # The second run got QA's report; the first had none.
    assert env.fakes.dev_inputs[0].qa_report is None
    assert env.fakes.dev_inputs[1].qa_report == report
    assert env.fakes.marked_ready == 1
    # A fresh preview for each version QA saw; removed when the workflow ended.
    assert env.fakes.previews == ["deployed", "deployed", "removed"]


async def test_a_preview_that_does_not_start_escalates(env: Running) -> None:
    env.fakes.dev_results = [green(1)]
    env.fakes.preview_fails = True
    handle = await env.start()
    assert await handle.result() == "escalated"
    assert env.fakes.moves[-1].startswith("escalated (the preview failed")
    assert env.fakes.previews == ["removed"]


async def test_qa_fails_past_the_iteration_cap_escalates(env: Running) -> None:
    env.fakes.dev_results = [green(1), green(2)]
    handle = await env.start(max_iterations=2)
    for _ in range(2):
        await reach(handle, S.qa)
        await handle.signal(Signal.QA_VERDICT, QAReport(verdict="fail", failures=["no"]))
        await asyncio.sleep(0.2)
    assert await handle.result() == "escalated"
    assert env.fakes.moves[-1] == "escalated (QA failed and 2 of 2 iterations are used)"
    assert env.fakes.marked_ready == 0


async def test_qa_fails_with_no_budget_left_escalates(env: Running) -> None:
    env.fakes.dev_results = [green(1, budget="0")]
    handle = await env.start()
    await reach(handle, S.qa)
    await handle.signal(Signal.QA_VERDICT, QAReport(verdict="fail"))
    assert await handle.result() == "escalated"
    assert "budget is spent" in env.fakes.moves[-1]


async def test_a_large_feature_waits_for_scope_approval(env: Running) -> None:
    env.fakes.triage_result = env.fakes.triage_result.model_copy(
        update={"complexity": "L", "needs_scope_approval": True}
    )
    env.fakes.dev_results = [green(1)]
    handle = await env.start()
    await reach(handle, S.awaiting_scope_approval)
    await asyncio.sleep(0.3)
    assert env.fakes.dev_inputs == []  # nothing runs before the approval
    await handle.signal(Signal.APPROVE_SCOPE, ME)
    await reach(handle, S.qa)
    await handle.signal(Signal.CANCEL, ME)
    assert await handle.result() == "cancelled"


@pytest.mark.parametrize(
    ("outcome", "state", "final"),
    [("failed", S.escalated, "escalated"), ("error", S.failed, "failed")],
)
async def test_a_run_without_green_tests_ends_the_workflow(
    env: Running, outcome: str, state: WorkItemState, final: str
) -> None:
    env.fakes.dev_results = [
        DevOutcome(
            outcome=outcome, green=False, next_state=state, iterations=1,
            budget_left_usd=Decimal(1), error="tests failed",
        )
    ]  # fmt: skip
    handle = await env.start()
    assert await handle.result() == final
    assert env.fakes.moves == ["developing", f"{final} (tests failed)"]
    assert env.fakes.previews == ["removed"]  # nothing to remove, and that is fine


async def test_changes_requested_go_back_to_the_developer(env: Running) -> None:
    env.fakes.dev_results = [green(1), green(2)]
    handle = await env.start()
    await reach(handle, S.qa)
    await handle.signal(Signal.QA_VERDICT, QAReport(verdict="pass"))
    await reach(handle, S.pr_ready)
    await handle.signal(Signal.REQUEST_CHANGES, HumanAction(by="reviewer", note="use the API"))
    await reach(handle, S.qa)
    feedback = env.fakes.dev_inputs[1].qa_report
    assert feedback is not None
    assert (feedback.source, feedback.failures) == ("human", ["use the API"])
    assert "changes_requested" in env.fakes.states()
    await handle.signal(Signal.CANCEL, ME)
    assert await handle.result() == "cancelled"


async def test_a_verdict_outside_qa_is_ignored(env: Running) -> None:
    env.fakes.triage_result = env.fakes.triage_result.model_copy(
        update={"needs_scope_approval": True}
    )
    handle = await env.start()
    await reach(handle, S.awaiting_scope_approval)
    await handle.signal(Signal.QA_VERDICT, QAReport(verdict="pass"))
    await handle.signal(Signal.MERGED, ME)
    await handle.signal(Signal.CANCEL, ME)
    assert await handle.result() == "cancelled"
    assert env.fakes.marked_ready == 0
