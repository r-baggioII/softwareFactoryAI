from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class A2ASettings(BaseSettings):
    """Shared by the Orchestrator (client) and the agents (servers)."""

    model_config = SettingsConfigDict(env_prefix="SFAI_", extra="ignore")

    # The Orchestrator's bearer token: agentgateway's per-run tokens replace it in M5.
    a2a_token: SecretStr = SecretStr("")
    developer_agent_url: str = "http://127.0.0.1:18110"
    qa_agent_url: str = "http://127.0.0.1:18111"
    # How often the Orchestrator asks a running agent for its task.
    a2a_poll_s: float = 5.0


@lru_cache
def get_settings() -> A2ASettings:
    return A2ASettings()
