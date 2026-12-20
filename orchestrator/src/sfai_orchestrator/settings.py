from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    """The worker runs on the platform side, with the Developer runner's credentials."""

    model_config = SettingsConfigDict(env_prefix="SFAI_", extra="ignore")

    temporal_address: str = "127.0.0.1:17233"
    temporal_namespace: str = "sfai"
    max_concurrent_runs: int = 1
    # Previews (ADR 14). The image is the repository's toolchain: one for now, as for tests.
    preview_image: str = "sfai/whiteboard-sandbox:dev"
    preview_network: str = "sfai_preview"
    preview_dir: Path = ROOT / ".work" / "previews"
    preview_gateway: str = "http://127.0.0.1:18090"
    preview_public_url: str = "http://{key}.preview.localhost:18090"


@lru_cache
def get_settings() -> Settings:
    return Settings()
