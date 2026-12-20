"""One service, three servers: `/<server>/mcp`, Streamable HTTP, stateless, JSON answers."""

import contextlib
from collections.abc import AsyncIterator

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from sfai_mcp.gateway import Platform, RunAuth
from sfai_mcp.servers import code_search, docs, workitems

SERVERS = {"workitems": workitems, "code-search": code_search, "docs": docs}


def build_app(platform: Platform, allowed_hosts: list[str]) -> Starlette:
    servers: dict[str, MCPServer] = {name: make(platform) for name, make in SERVERS.items()}
    security = TransportSecuritySettings(allowed_hosts=allowed_hosts)

    @contextlib.asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        async with contextlib.AsyncExitStack() as stack:
            for server in servers.values():
                await stack.enter_async_context(server.session_manager.run())
            yield

    async def healthz(_: Request) -> JSONResponse:
        return JSONResponse({"ok": True, "servers": sorted(servers)})

    routes: list[Route | Mount] = [Route("/healthz", healthz)]
    for name, server in servers.items():
        inner = server.streamable_http_app(
            streamable_http_path="/mcp",
            stateless_http=True,
            json_response=True,
            transport_security=security,
        )
        routes.append(Mount(f"/{name}", app=RunAuth(inner, platform)))
    return Starlette(routes=routes, lifespan=lifespan)
