"""The Developer and QA Agents as the workflow's activities see them: A2A clients (ADR 16).

A remote failure (the agent is down, its task failed, its card does not match) comes back
as an `error` result, so the activity still records the run it booked and the workflow
takes the usual path (`failed` for the Developer, `escalated` for QA).
"""

from collections.abc import Callable

import httpx
from a2a.client import A2AClientError
from opentelemetry import context
from sfai_a2a import A2AError, RemoteSkill
from sfai_developer.run import RunRequest, work_item_context
from sfai_qa.run import QARequest
from sfai_schemas import DeveloperResult, QAOutcome, QAResult, RunOutcome
from temporalio import activity

REMOTE_ERRORS = (A2AError, A2AClientError, httpx.HTTPError)


def in_trace[T](trace_id: str, call: Callable[[], T]) -> T:
    """The A2A call joins the Work Item's trace, and so does the agent's side of it."""
    token = context.attach(work_item_context(trace_id))
    try:
        return call()
    finally:
        context.detach(token)


def heartbeat(task_id: str) -> None:
    """Each poll tells Temporal the activity is alive (and which A2A task it waits on)."""
    if activity.in_activity():
        activity.heartbeat(task_id)


class RemoteDeveloper:
    def __init__(self, url: str, token: str, poll_s: float = 5.0) -> None:
        self.remote = RemoteSkill(url, token, "develop", RunRequest, DeveloperResult, poll_s)

    def run(self, req: RunRequest) -> DeveloperResult:
        try:
            return in_trace(
                req.trace_id,
                lambda: self.remote.call(req, on_poll=heartbeat, context_id=str(req.workitem_id)),
            )
        except REMOTE_ERRORS as exc:
            return DeveloperResult(
                outcome=RunOutcome.error,
                model_tier=req.tier or "small",  # unknown: the agent did not say
                error=f"Developer Agent over A2A: {exc}"[:2000],
            )


class RemoteQA:
    def __init__(self, url: str, token: str, poll_s: float = 5.0) -> None:
        self.remote = RemoteSkill(url, token, "judge", QARequest, QAResult, poll_s)

    def run(self, req: QARequest) -> QAResult:
        try:
            return in_trace(
                req.trace_id,
                lambda: self.remote.call(req, on_poll=heartbeat, context_id=str(req.workitem_id)),
            )
        except REMOTE_ERRORS as exc:
            return QAResult(
                outcome=QAOutcome.error,
                model_tier=req.tier,
                error=f"QA Agent over A2A: {exc}"[:2000],
            )
