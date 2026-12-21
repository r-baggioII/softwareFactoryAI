from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from the environment; locally, `make` loads the repository's .env."""

    model_config = SettingsConfigDict(env_prefix="SFAI_", extra="ignore")

    environment: Literal["local", "test", "production"] = "local"
    database_url: SecretStr
    # Signs local development tokens (`make token`, tests). Off in production (ADR 20).
    jwt_secret: SecretStr = Field(min_length=32)
    jwt_audience: str = "sfai-api"
    jwt_issuer: str = "sfai-dev"
    dev_tokens: bool = True

    # Keycloak (ADR 20): the realm's issuer, as tokens state it, and the audience they carry.
    keycloak_issuer: str | None = "http://localhost:18180/realms/sfai"
    keycloak_audience: str = "sfai-api"

    @property
    def keycloak_jwks_url(self) -> str:
        return f"{self.keycloak_issuer}/protocol/openid-connect/certs"

    # Until the classifier runs, every Work Item gets the S budget (spec section 9).
    default_budget_usd: Decimal = Decimal("2.00")

    langfuse_host: str | None = None
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None

    # The portal (ADR 21): its origin may call the API from the browser.
    cors_origins: list[str] = ["http://localhost:13100"]
    # Live updates (SSE): how often the stream looks for changes, and how long it stays open
    # before the browser reconnects.
    events_poll_s: float = 2.0
    events_max_s: float = 600.0

    # Voice (ADR 22): LiveKit as the browser reaches it, its keys, the worker's name, and
    # the secret that signs the worker's per-call tokens.
    livekit_url: str = "ws://127.0.0.1:17880"
    livekit_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("SFAI_LIVEKIT_API_KEY", "LIVEKIT_API_KEY")
    )
    livekit_api_secret: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("SFAI_LIVEKIT_API_SECRET", "LIVEKIT_API_SECRET"),
    )
    voice_agent_name: str = "sfai-intake"
    voice_token_secret: SecretStr | None = None

    # The intake (ADR 19): one LiteLLM tier for the conversation and the Spec writer.
    litellm_url: str = "http://127.0.0.1:14000"
    litellm_master_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("SFAI_LITELLM_MASTER_KEY", "LITELLM_MASTER_KEY"),
    )
    intake_tier: Literal["classifier", "small", "medium", "frontier"] = "medium"

    # How confirming a Work Item starts its workflow (ADR 18): operator settings, never the
    # client's. A forced tier for both agents, and the demo's fault injection (local only).
    workflow_tier: Literal["small", "medium", "frontier"] | None = None
    demo_fault: bool = False

    @model_validator(mode="after")
    def _no_demo_settings_in_production(self) -> "Settings":
        if self.environment == "production":
            if self.demo_fault:
                raise ValueError("SFAI_DEMO_FAULT is for local demos, never production")
            if self.dev_tokens:
                raise ValueError("production takes Keycloak tokens only: SFAI_DEV_TOKENS=false")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
