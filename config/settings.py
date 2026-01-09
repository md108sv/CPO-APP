"""
Configuration settings for CPO Analytics Platform.

Uses pydantic-settings for type-safe configuration with environment variable support.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, PostgresDsn, RedisDsn
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseSettings):
    """Database connection settings."""

    model_config = SettingsConfigDict(env_prefix="DB_")

    host: str = "localhost"
    port: int = 5432
    user: str = "cpo_user"
    password: str = "cpo_password"
    name: str = "cpo_analytics"

    # Connection pool settings
    pool_size: int = 10
    max_overflow: int = 20
    pool_timeout: int = 30

    @property
    def async_url(self) -> str:
        """Async database URL for asyncpg."""
        return f"postgresql+asyncpg://{self.user}:{self.password}@{self.host}:{self.port}/{self.name}"

    @property
    def sync_url(self) -> str:
        """Sync database URL for psycopg2."""
        return f"postgresql://{self.user}:{self.password}@{self.host}:{self.port}/{self.name}"


class RedisSettings(BaseSettings):
    """Redis connection settings for caching and task queues."""

    model_config = SettingsConfigDict(env_prefix="REDIS_")

    host: str = "localhost"
    port: int = 6379
    db: int = 0
    password: str | None = None

    @property
    def url(self) -> str:
        """Redis connection URL."""
        auth = f":{self.password}@" if self.password else ""
        return f"redis://{auth}{self.host}:{self.port}/{self.db}"


class IngestionSettings(BaseSettings):
    """Settings for data ingestion."""

    model_config = SettingsConfigDict(env_prefix="INGEST_")

    # Polling intervals (seconds)
    default_poll_interval: int = 300  # 5 minutes
    min_poll_interval: int = 60  # 1 minute minimum
    max_poll_interval: int = 900  # 15 minutes maximum

    # Rate limiting
    requests_per_minute: int = 30
    burst_limit: int = 10

    # Retry settings
    max_retries: int = 3
    retry_backoff_base: float = 2.0
    retry_backoff_max: float = 60.0

    # Request settings
    request_timeout: int = 30
    user_agent: str = "CPO-Analytics/1.0 (Research; contact@example.com)"

    # Storage
    store_raw_responses: bool = True
    raw_storage_days: int = 30


class DashboardSettings(BaseSettings):
    """Dashboard configuration."""

    model_config = SettingsConfigDict(env_prefix="DASHBOARD_")

    host: str = "0.0.0.0"
    port: int = 8501
    debug: bool = False

    # Map settings
    map_center_lat: float = 53.5  # UK center
    map_center_lon: float = -1.5
    map_default_zoom: int = 6


class Settings(BaseSettings):
    """Main application settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Application
    app_name: str = "CPO Analytics Platform"
    app_version: str = "1.0.0"
    environment: Literal["development", "staging", "production"] = "development"
    debug: bool = False

    # Paths
    base_dir: Path = Path(__file__).parent.parent
    data_dir: Path = Field(default_factory=lambda: Path(__file__).parent.parent / "data")
    log_dir: Path = Field(default_factory=lambda: Path(__file__).parent.parent / "logs")

    # Logging
    log_level: str = "INFO"
    log_format: Literal["json", "console"] = "console"

    # Sub-settings
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    redis: RedisSettings = Field(default_factory=RedisSettings)
    ingestion: IngestionSettings = Field(default_factory=IngestionSettings)
    dashboard: DashboardSettings = Field(default_factory=DashboardSettings)


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()
