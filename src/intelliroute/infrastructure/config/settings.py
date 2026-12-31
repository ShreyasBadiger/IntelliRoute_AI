"""Environment settings (data-model.md §3.1 `Settings`).

Only the composition root (`intelliroute.api.app`) reads `Settings`; it passes plain values inward.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="INTELLIROUTE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    models_file: Path = Path("config/models.yaml")
    routing_file: Path = Path("config/routing.yaml")
    clients_file: Path
    default_timeout_s: float = Field(default=30.0, gt=0)
    retry_count: int = Field(default=2, ge=0, le=2)
    retry_backoff_base_s: float = Field(default=0.5, ge=0)
    total_deadline_s: float = Field(default=60.0, gt=0)
    max_request_bytes: int = Field(default=1_048_576, gt=0)
    max_messages: int = Field(default=256, ge=1)
    max_images: int = Field(default=0, ge=0)
    log_queue_capacity: int = Field(default=10_000, ge=1)
    log_level: str = "INFO"
    docs_enabled: bool = True
    host: str = "0.0.0.0"
    port: int = 8000
