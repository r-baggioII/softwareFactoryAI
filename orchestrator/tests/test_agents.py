"""The Orchestrator's A2A clients against the agents' real skills and cards, with fake runs.

No sandbox and no model: each server's `run` is replaced, everything else is the real
thing (card, schemas, input checks, JSON over HTTP, polling).
"""

import dataclasses
import socket
import threading
import time
from collections.abc import Callable, Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
import uvicorn
from sfai_a2a import Skill, agent_card, build_app
from sfai_developer import agent_server as developer_server
from sfai_developer.run import RunRequest
from sfai_orchestrator.agents import RemoteDeveloper, RemoteQA
from sfai_qa import agent_server as qa_server
from sfai_qa.run import QARequest
from sfai_schemas import (
    DeveloperResult,
    QAOutcome,
    QAReport,
    QAResult,
    RunOutcome,
    Spec,
    TestConfig,
    TestSummary,
    Usage,
)

TOKEN = "orchestrator-test-token"
SPEC = Spec.model_validate(
    {
        "type": "change",
        "title": "Count the elements",
        "description": "Show how many elements the board has.",
        "acceptance_criteria": [{"id": "AC1", "then": "the toolbar shows the number"}],
    }
)
TESTS = TestConfig(command="npm test", report="out/junit.xml", paths=["tests"])


def dev_request(**overrides: Any) -> RunRequest:
    fields: dict[str, Any] = {
        "workitem_id": uuid4(), "tenant_id": uuid4(), "repo": "acme/shop",
        "base_branch": "main", "tests": TESTS, "spec": SPEC,
        "budget_usd": Decimal("7.123456"), "trace_id": "ab" * 16, "iteration": 2,
        "qa_report": QAReport(verdict="fail", failures=["AC1 fail: shows 0"]),
    }  # fmt: skip
    return RunRequest(**(fields | overrides))


def qa_request(**overrides: Any) -> QARequest:
    fields: dict[str, Any] = {
        "workitem_id": uuid4(), "tenant_id": uuid4(), "repo": "acme/shop",
        "base_branch": "main", "tests": TESTS, "spec": SPEC, "tier": "medium",
        "budget_usd": Decimal(3), "trace_id": "ab" * 16,
        "preview_url": "http://sfai-preview-0123456789abcdef0123456789abcdef:8080",
    }  # fmt: skip
    return QARequest(**(fields | overrides))


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def serve() -> Iterator[Callable[[Skill[Any, Any], str], str]]:
    servers: list[tuple[uvicorn.Server, threading.Thread]] = []

    def start(skill: Skill[Any, Any], name: str) -> str:
        port = _free_port()
        url = f"http://127.0.0.1:{port}"
        card = agent_card(skill, name=name, description="test", url=url)
        app = build_app(skill, card, TOKEN)
        server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        )
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        while not server.started:
            time.sleep(0.02)
        servers.append((server, thread))
        return url

    yield start
    for server, thread in servers:
        server.should_exit = True
        thread.join(5)


def test_the_developer_gets_the_request_and_returns_its_result(serve) -> None:
    got: list[RunRequest] = []
    result = DeveloperResult(
        outcome=RunOutcome.pushed, model_tier="medium", branch="ai/x", commits=["c1"],
        tests=TestSummary(passed=3, failed=0),
        usage=Usage(input_tokens=2**60, cost_usd=Decimal("0.0123456")),
    )  # fmt: skip

    def run(req: RunRequest) -> DeveloperResult:
        got.append(req)
        return result

    url = serve(dataclasses.replace(developer_server.SKILL, run=run), "Developer Agent")
    req = dev_request()
    assert RemoteDeveloper(url, TOKEN, poll_s=0.05).run(req) == result
    assert got == [req]  # Spec, test config, QA report and Decimals arrive intact


def test_the_agents_side_joins_the_work_items_trace(serve) -> None:
    from opentelemetry import trace

    seen: list[int] = []

    def run(req: RunRequest) -> DeveloperResult:
        seen.append(trace.get_current_span().get_span_context().trace_id)
        return DeveloperResult(outcome=RunOutcome.pushed, model_tier="medium")

    url = serve(dataclasses.replace(developer_server.SKILL, run=run), "Developer Agent")
    req = dev_request(trace_id="5f2c" * 8)
    RemoteDeveloper(url, TOKEN, poll_s=0.05).run(req)
    assert seen == [int(req.trace_id, 16)]


def test_the_developer_refuses_a_local_repository(serve) -> None:
    url = serve(developer_server.SKILL, "Developer Agent")  # the real run: must never start
    result = RemoteDeveloper(url, TOKEN, poll_s=0.05).run(dev_request(local_repo=Path("/etc")))
    assert result.outcome is RunOutcome.error
    assert result.error is not None
    assert "TASK_STATE_REJECTED" in result.error and "local_repo" in result.error


def test_a_developer_that_is_down_is_an_error_result() -> None:
    result = RemoteDeveloper(f"http://127.0.0.1:{_free_port()}", TOKEN).run(dev_request())
    assert result.outcome is RunOutcome.error
    assert result.error is not None and result.error.startswith("Developer Agent over A2A")


def test_the_developer_must_be_the_developer(serve) -> None:
    """The QA Agent at the Developer's address: its card has no `develop` skill."""
    url = serve(qa_server.SKILL, "QA Agent")
    result = RemoteDeveloper(url, TOKEN, poll_s=0.05).run(dev_request())
    assert result.outcome is RunOutcome.error
    assert result.error is not None and "no skill 'develop'" in result.error


def test_qa_gets_the_request_and_returns_its_verdict(serve) -> None:
    got: list[QARequest] = []
    verdict = QAResult(
        outcome=QAOutcome.reported, model_tier="medium",
        report=QAReport(verdict="pass"), added_tests=["tests/qa-count.spec.mjs"],
    )  # fmt: skip

    def run(req: QARequest) -> QAResult:
        got.append(req)
        return verdict

    url = serve(dataclasses.replace(qa_server.SKILL, run=run), "QA Agent")
    req = qa_request()
    assert RemoteQA(url, TOKEN, poll_s=0.05).run(req) == verdict
    assert got == [req]


def test_a_qa_run_that_crashes_is_an_error_without_a_verdict(serve) -> None:
    def run(req: QARequest) -> QAResult:
        raise RuntimeError("docker is gone")

    url = serve(dataclasses.replace(qa_server.SKILL, run=run), "QA Agent")
    result = RemoteQA(url, TOKEN, poll_s=0.05).run(qa_request())
    assert result.outcome is QAOutcome.error
    assert result.report is None  # the workflow escalates: nobody judged the branch
    assert result.error is not None and "docker is gone" in result.error
