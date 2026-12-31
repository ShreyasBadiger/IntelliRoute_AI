"""`GET /health` response (data-model.md §4 `HealthResponse`; contracts/openapi.yaml)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class HealthResponse(BaseModel):
    """Readiness summary: counts only, never model ids."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: Literal["ok", "degraded"]
    models_total: int = Field(ge=0)
    models_available: int = Field(ge=0)
    version: str
