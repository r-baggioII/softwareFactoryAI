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
    # Signs local development tokens. Keycloak's public keys replace it in M4.
    jwt_secret: SecretStr = Field(min_length=32)
    jwt_audience: str = "sfai-api"
    jwt_issuer: str = "sfai-dev"

    # Until the classifier runs, every Work Item gets the S budget (spec section 9).
    default_budget_usd: Decimal = Decimal("2.00")

    langfuse_host: str | None = None
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None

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
    def _no_demo_fault_in_production(self) -> "Settings":
        if self.demo_fault and self.environment == "production":
            raise ValueError("SFAI_DEMO_FAULT is for local demos, never production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
