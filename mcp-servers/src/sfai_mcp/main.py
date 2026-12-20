"""`sfai-mcp`: the MCP servers, in Compose on the sandbox network (ADR 17)."""

import uvicorn
from pydantic import SecretStr
from sfai_api.settings import Settings as ApiSettings
from sfai_api.telemetry import configure_telemetry
from sfai_developer.expander.embedder import Embedder
from sfai_developer.git_proxy import GitProxy
from sqlalchemy import create_engine

from sfai_mcp.app import build_app
from sfai_mcp.gateway import Platform
from sfai_mcp.settings import get_settings


def main() -> None:
    s = get_settings()
    platform = Platform(
        engine=create_engine(s.database_url.get_secret_value(), pool_pre_ping=True),
        embedder=Embedder(s.litellm_url, s.litellm_master_key.get_secret_value()),
        files=GitProxy(s.git_proxy_url, s.git_proxy_admin_token.get_secret_value()),
        token_secret=s.mcp_token_secret.get_secret_value(),
    )
    # Only for the Langfuse settings: this service never signs or reads API tokens.
    api = ApiSettings(jwt_secret=SecretStr("the-mcp-servers-never-use-the-api-jwt-secret"))
    provider = configure_telemetry(api, service_name="sfai-mcp")
    try:
        uvicorn.run(
            build_app(platform, s.mcp_allowed_hosts),
            host=s.mcp_host,
            port=s.mcp_port,
            log_level="info",
        )
    finally:
        provider.shutdown()
