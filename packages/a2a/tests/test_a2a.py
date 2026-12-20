"""A real A2A server on a free port, with a fake skill: no sandbox, no model."""

import socket
import threading
import time
from collections.abc import Iterator
from decimal import Decimal
from uuid import UUID, uuid4

import httpx
import pytest
import uvicorn
from opentelemetry import trace
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags
from pydantic import BaseModel
from sfai_a2a import A2AError, Rejected, RemoteSkill, Skill, agent_card, build_app
from sfai_a2a.server import SCHEMA_EXTENSION, schema_digest

TOKEN = "a2a-test-token"


class Job(BaseModel):
    workitem_id: UUID
    budget_usd: Decimal
    say: str = ""


class Done(BaseModel):
    workitem_id: UUID
    left_usd: Decimal
    trace_id: int = 0


class Other(BaseModel):
    something: int


def run(job: Job) -> Done:
    if job.say == "boom":
        raise RuntimeError("the sandbox fell over")
    if job.say == "slow":
        time.sleep(0.3)
    trace_id = trace.get_current_span().get_span_context().trace_id
    return Done(workitem_id=job.workitem_id, left_usd=job.budget_usd / 3, trace_id=trace_id)


def check(job: Job) -> None:
    if job.say == "no":
        raise Rejected("not this one")


SKILL = Skill(
    id="echo", name="Echo", description="Returns what it got.", input_type=Job,
    output_type=Done, run=run, check=check, tags=["test"],
)  # fmt: skip


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def url() -> Iterator[str]:
    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    card = agent_card(SKILL, name="Echo Agent", description="test", url=url)
    app = build_app(SKILL, card, TOKEN)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    yield url
    server.should_exit = True
    thread.join(5)


def remote(url: str, **kw: object) -> RemoteSkill[Job, Done]:
    args: dict[str, object] = {"url": url, "token": TOKEN, "skill_id": "echo",
                               "input_type": Job, "output_type": Done, "poll_s": 0.05}  # fmt: skip
    args.update(kw)
    return RemoteSkill(**args)  # type: ignore[arg-type]


def test_the_card_is_public_and_publishes_the_schemas(url: str) -> None:
    card = httpx.get(f"{url}/.well-known/agent-card.json").json()
    assert card["name"] == "Echo Agent"
    assert [s["id"] for s in card["skills"]] == ["echo"]
    assert card["supportedInterfaces"][0]["protocolBinding"] == "JSONRPC"
    assert card["securitySchemes"]["orchestrator"]["httpAuthSecurityScheme"]["scheme"] == "Bearer"
    (ext,) = card["capabilities"]["extensions"]
    assert ext["uri"] == SCHEMA_EXTENSION
    assert ext["params"]["input_sha256"] == schema_digest(Job)
    assert ext["params"]["output_sha256"] == schema_digest(Done)
    assert "budget_usd" in ext["params"]["input"]["properties"]


@pytest.mark.parametrize("header", [None, "Bearer wrong", f"Basic {TOKEN}"])
def test_calls_need_the_token(url: str, header: str | None) -> None:
    headers = {"Authorization": header} if header else {}
    body = {"jsonrpc": "2.0", "id": 1, "method": "GetTask", "params": {"id": "x"}}
    response = httpx.post(f"{url}/", json=body, headers=headers)
    assert response.status_code == 401


def test_a_call_returns_the_typed_result(url: str) -> None:
    polls: list[str] = []
    item = uuid4()
    done = remote(url).call(Job(workitem_id=item, budget_usd=Decimal("7.50"), say="slow"),
                            on_poll=polls.append)  # fmt: skip
    assert done.workitem_id == item
    assert done.left_usd == Decimal("2.5")
    assert polls and len(set(polls)) == 1  # one task, polled until it completed


def test_the_trace_context_reaches_the_job(url: str) -> None:
    trace_id = 0x5F2C0FFEE0000000000000000000ABCD
    parent = SpanContext(trace_id=trace_id, span_id=0xABC, is_remote=False,
                         trace_flags=TraceFlags(TraceFlags.SAMPLED))  # fmt: skip
    with trace.use_span(NonRecordingSpan(parent)):
        done = remote(url).call(Job(workitem_id=uuid4(), budget_usd=Decimal(1)))
    assert done.trace_id == trace_id


def test_a_failing_job_fails_the_task(url: str) -> None:
    with pytest.raises(A2AError, match="the sandbox fell over") as exc:
        remote(url).call(Job(workitem_id=uuid4(), budget_usd=Decimal(1), say="boom"))
    assert exc.value.state == "TASK_STATE_FAILED"


def test_a_rejected_input_never_runs(url: str) -> None:
    with pytest.raises(A2AError, match="not this one") as exc:
        remote(url).call(Job(workitem_id=uuid4(), budget_usd=Decimal(1), say="no"))
    assert exc.value.state == "TASK_STATE_REJECTED"


def test_the_client_refuses_an_agent_with_other_schemas(url: str) -> None:
    with pytest.raises(A2AError, match="input schema differs"):
        remote(url, input_type=Other).call(Other(something=1))  # type: ignore[arg-type]
    with pytest.raises(A2AError, match="no skill 'develop'"):
        remote(url, skill_id="develop").call(Job(workitem_id=uuid4(), budget_usd=Decimal(1)))


def test_the_server_needs_a_token() -> None:
    card = agent_card(SKILL, name="x", description="x", url="http://127.0.0.1:1")
    with pytest.raises(ValueError, match="SFAI_A2A_TOKEN"):
        build_app(SKILL, card, "")
