from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SFAI_GIT_PROXY_")

    # Callers that may register runs and open PRs (the runner, later the Orchestrator).
    admin_token: SecretStr = Field(min_length=32)
    # GitHub credential: contents and pull requests on the target repos, nothing else.
    github_token: SecretStr | None = None
    github_api: str = "https://api.github.com"
    # Where the mirrors fetch from and push to. A template, so tests can use local repos.
    upstream_url: str = "https://github.com/{repo}.git"
    # How sandboxes reach this service.
    public_url: str = "http://git-proxy:8080"
    # Sandboxes' git traffic is served on `port`. With `admin_port` set, the admin endpoints
    # are served only there and the git endpoints only on `port`, so a network policy can let
    # sandboxes reach git and nothing else (ADR 26). Unset, one port serves both (Compose).
    port: int = 8080
    admin_port: int | None = None
    data_dir: Path = Path("/data")
    rules_file: Path = Path(__file__).parents[2] / "rules.yaml"
    max_push_bytes: int = 50 * 1024 * 1024
    run_ttl_minutes: int = 120

    @field_validator("github_token", mode="before")
    @classmethod
    def _empty_is_none(cls, value: object) -> object:
        return value or None


@lru_cache
def get_settings() -> Settings:
    return Settings()
