from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration from environment variables (see .env.example)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://cameras:cameras@localhost:5432/cameras"
    max_channels: int = 32
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
