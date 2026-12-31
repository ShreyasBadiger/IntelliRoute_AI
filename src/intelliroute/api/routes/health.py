"""`GET /health` (spec FR-001.4): unauthenticated; counts only, never model ids."""

from __future__ import annotations

from fastapi import APIRouter, Request

from intelliroute import __version__
from intelliroute.api.schemas.health import HealthResponse
from intelliroute.domain.registry import ModelRegistry

router = APIRouter()


@router.get("/health", response_model=HealthResponse, tags=["health"])
async def health(request: Request) -> HealthResponse:
    registry: ModelRegistry = request.app.state.registry
    available = registry.available_count()
    return HealthResponse(
        status="ok" if available > 0 else "degraded",
        models_total=len(registry.models),
        models_available=available,
        version=__version__,
    )
