import asyncio

import uvicorn

from sfai_git_proxy.app import create_app
from sfai_git_proxy.settings import get_settings


def main() -> None:
    """One port, or two: git for sandboxes on `port`, admin on `admin_port` (ADR 26)."""
    settings = get_settings()
    app = create_app()
    ports = [settings.port] + ([settings.admin_port] if settings.admin_port else [])
    servers = [
        uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=port))  # noqa: S104  # in its container
        for port in ports
    ]
    asyncio.run(_serve(servers))


async def _serve(servers: list[uvicorn.Server]) -> None:
    await asyncio.gather(*(server.serve() for server in servers))
