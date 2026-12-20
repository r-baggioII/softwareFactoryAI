from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """The MCP service holds what the sandboxes must not: the database, the embedder's key,
    the Git proxy's admin token, and the secret that signs per-run tokens (spec §7.8)."""

    model_config = SettingsConfigDict(env_prefix="SFAI_", extra="ignore")

    database_url: SecretStr
    mcp_token_secret: SecretStr
    litellm_url: str = "http://127.0.0.1:14000"
    litellm_master_key: SecretStr
    git_proxy_url: str = "http://127.0.0.1:18081"
    git_proxy_admin_token: SecretStr
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 18083
    # Host headers the servers answer to (DNS-rebinding protection): `mcp` is the Compose name.
    mcp_allowed_hosts: list[str] = ["127.0.0.1:*", "localhost:*", "mcp:*"]


@lru_cache
def get_settings() -> Settings:
    return Settings()
