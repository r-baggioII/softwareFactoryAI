from functools import lru_cache

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """The runner runs on the platform side: it may hold gateway admin credentials.

    None of these reach a sandbox. A sandbox gets a per-run LLM key and a per-run Git
    proxy token, both revoked when the run ends.
    """

    model_config = SettingsConfigDict(env_prefix="SFAI_")

    litellm_url: str = "http://127.0.0.1:14000"
    litellm_master_key: SecretStr = Field(
        validation_alias=AliasChoices("SFAI_LITELLM_MASTER_KEY", "LITELLM_MASTER_KEY")
    )
    git_proxy_url: str = "http://127.0.0.1:18081"
    git_proxy_admin_token: SecretStr
    # As seen from inside a sandbox.
    sandbox_llm_url: str = "http://litellm:4000/v1"
    sandbox_image: str = "sfai/whiteboard-sandbox:dev"
    sandbox_network: str = "sfai_sandbox"
    # QA's sandbox also joins the previews' network (ADR 14, 15); the Orchestrator uses it too.
    preview_network: str = "sfai_preview"
    sandbox_cpus: float = 2
    sandbox_memory: str = "3g"
    run_timeout_s: int = 30 * 60
    test_timeout_s: int = 10 * 60
    langfuse_public_url: str = "http://localhost:13000/project/sfai"
    # The MCP servers (ADR 17), as seen from inside a sandbox, and the secret that signs a
    # run's token for them. Without the secret, runs get no MCP servers.
    sandbox_mcp_url: str = "http://mcp:8080"
    mcp_token_secret: SecretStr | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
