"""What agentgateway will do in M5 (spec §7.8), done in the servers until then (ADR 17).

- Authenticate the caller with its per-run token, and refuse it once the run is finished.
- Take tenant, Work Item, repository and agent from the token, never from arguments.
- Show and allow each agent only its tools (`sfai_schemas.MCP_TOOLS`, spec §11).
- Record every call in the audit log, with a span in the Work Item's trace.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

import anyio
from mcp.server.context import CallNext, HandlerResult, ServerRequestContext
from mcp.server.mcpserver import Context
from mcp.shared.exceptions import MCPError
from opentelemetry import trace
from sfai_api import audit
from sfai_api.db import AgentRunRow, Repository, WorkItemRow
from sfai_api.run_tokens import InvalidRunToken, verify
from sfai_developer.run import work_item_context
from sfai_schemas import RunClaims, allowed
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

tracer = trace.get_tracer("sfai.mcp")
FORBIDDEN = -32003


class EmbedderLike(Protocol):
    model_id: str

    def embed_query(self, text: str) -> list[float]: ...


class FilesLike(Protocol):
    def read_file(self, repo: str, branch: str, path: str) -> bytes | None: ...


@dataclass(frozen=True)
class Platform:
    """What the tools reach, on the platform side of the gateway."""

    engine: Engine
    embedder: EmbedderLike
    files: FilesLike
    token_secret: str


@dataclass(frozen=True)
class Caller:
    claims: RunClaims
    trace_id: str
    base_branch: str  # the repository's default branch

    @property
    def work_branch(self) -> str:
        return f"ai/{self.claims.workitem_id}"


def find_caller(engine: Engine, claims: RunClaims) -> Caller | None:
    """The run must exist for this tenant, Work Item and agent, and not be finished."""
    with Session(engine) as db:
        row = db.execute(
            select(AgentRunRow.finished_at, WorkItemRow.trace_id, Repository.default_branch)
            .join(WorkItemRow, WorkItemRow.id == AgentRunRow.workitem_id)
            .join(
                Repository,
                (Repository.tenant_id == WorkItemRow.tenant_id)
                & (Repository.full_name == WorkItemRow.repo),
            )
            .where(
                AgentRunRow.id == claims.run_id,
                AgentRunRow.tenant_id == claims.tenant_id,
                AgentRunRow.workitem_id == claims.workitem_id,
                AgentRunRow.agent == claims.agent,
                WorkItemRow.tenant_id == claims.tenant_id,
                WorkItemRow.repo == claims.repo,
            )
        ).first()
    if row is None or row.finished_at is not None:
        return None
    return Caller(claims, row.trace_id, row.default_branch)


class RunAuth:
    """ASGI: a valid per-run token on every request, or 401."""

    def __init__(self, app: ASGIApp, platform: Platform) -> None:
        self.app = app
        self.platform = platform

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        header = dict(scope["headers"]).get(b"authorization", b"").decode(errors="replace")
        caller = None
        if header.lower().startswith("bearer "):
            try:
                claims = verify(header[7:].strip(), self.platform.token_secret)
                caller = await anyio.to_thread.run_sync(find_caller, self.platform.engine, claims)
            except InvalidRunToken:
                caller = None
        if caller is None:
            response = JSONResponse(
                {"error": "a valid token of a running agent run is needed"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await response(scope, receive, send)
            return
        scope.setdefault("state", {})["caller"] = caller
        await self.app(scope, receive, send)


def _caller_of(request: Any) -> Caller:
    caller = getattr(getattr(request, "state", None), "caller", None)
    if not isinstance(caller, Caller):  # only RunAuth puts it there
        raise MCPError(FORBIDDEN, "no authenticated run")
    return caller


def caller(ctx: Context) -> Caller:
    """For tools: who is calling, as the gateway established it."""
    return _caller_of(ctx.request_context.request)


def _summary(arguments: Any) -> dict[str, Any]:
    """What the audit log keeps of a call's arguments: short strings, no blobs."""
    if not isinstance(arguments, dict):
        return {}
    return {
        str(k): (v[:300] if isinstance(v, str) else v)
        for k, v in arguments.items()
        if isinstance(v, (str, int, float, bool)) or v is None
    }


def _record(
    engine: Engine, c: Caller, server: str, tool: str, args: dict[str, Any], ok: bool, error: str
) -> None:
    with Session(engine) as db:
        audit.record(
            db,
            tenant_id=c.claims.tenant_id,
            actor_type="agent",
            actor_id=c.claims.agent,
            action="mcp.call",
            target=f"workitem:{c.claims.workitem_id}",
            trace_id=c.trace_id,
            payload={
                "server": server,
                "tool": tool,
                "arguments": args,
                "ok": ok,
                "error": error[:300],
                "run_id": str(c.claims.run_id),
            },
        )
        db.commit()


def _tool_name(tool: Any) -> str:
    return str(tool["name"] if isinstance(tool, dict) else tool.name)


def guard(server: str, engine: Engine) -> Callable[..., Any]:
    """MCP middleware: filter `tools/list`, check and record `tools/call`."""

    async def middleware(ctx: ServerRequestContext[Any, Any], call_next: CallNext) -> HandlerResult:
        if ctx.method not in ("tools/list", "tools/call"):
            return await call_next(ctx)
        c = _caller_of(ctx.request)
        if ctx.method == "tools/list":
            result = await call_next(ctx)
            tools = result["tools"] if isinstance(result, dict) else getattr(result, "tools", [])
            keep = [t for t in tools if allowed(c.claims.agent, server, _tool_name(t))]
            if isinstance(result, dict):
                result["tools"] = keep
            elif result is not None:
                result.tools = keep  # type: ignore[attr-defined]
            return result
        params = ctx.params or {}
        tool = str(params.get("name", ""))
        args = _summary(params.get("arguments"))
        if not allowed(c.claims.agent, server, tool):
            await anyio.to_thread.run_sync(
                _record, engine, c, server, tool, args, False, "not allowed"
            )
            raise MCPError(FORBIDDEN, f"the {c.claims.agent} agent may not call {server}.{tool}")
        with tracer.start_as_current_span(
            f"mcp.{server}.{tool}",
            context=work_item_context(c.trace_id),
            kind=trace.SpanKind.SERVER,
            attributes={
                "workitem_id": str(c.claims.workitem_id),
                "tenant_id": str(c.claims.tenant_id),
                "agent": c.claims.agent,
                "mcp.arguments": json.dumps(args)[:1000],
            },
        ) as span:
            try:
                result = await call_next(ctx)
            except Exception as exc:
                span.record_exception(exc)
                await anyio.to_thread.run_sync(
                    _record, engine, c, server, tool, args, False, f"{type(exc).__name__}: {exc}"
                )
                raise
        is_error = bool(result.get("isError")) if isinstance(result, dict) else False
        await anyio.to_thread.run_sync(_record, engine, c, server, tool, args, not is_error, "")
        return result

    return middleware


def as_uuid(value: object) -> UUID:
    return value if isinstance(value, UUID) else UUID(str(value))
