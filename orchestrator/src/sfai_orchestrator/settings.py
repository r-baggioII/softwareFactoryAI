from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """The worker runs on the platform side, with the Developer runner's credentials."""

    model_config = SettingsConfigDict(env_prefix="SFAI_", extra="ignore")

    temporal_address: str = "127.0.0.1:17233"
    temporal_namespace: str = "sfai"
    max_concurrent_runs: int = 1


@lru_cache
def get_settings() -> Settings:
    return Settings()
