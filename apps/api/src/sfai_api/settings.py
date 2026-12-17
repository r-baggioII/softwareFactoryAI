from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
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


@lru_cache
def get_settings() -> Settings:
    return Settings()
