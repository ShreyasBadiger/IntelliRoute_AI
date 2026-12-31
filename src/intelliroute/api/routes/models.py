"""`GET /v1/models` (spec FR-001.5, FR-010.7): only the models the caller may use."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from intelliroute.api.dependencies import require_client
from intelliroute.api.middleware import STATE_REQUEST_ID, STATE_ROUTING_RECORD
from intelliroute.api.schemas.models import ModelInfo, ModelList
from intelliroute.application.records import RoutingRecord
from intelliroute.domain.models import ClientContext
from intelliroute.domain.registry import ModelRegistry
from intelliroute.domain.types import ExecutionStatus

router = APIRouter()


@router.get("/v1/models", response_model=ModelList, tags=["models"])
async def list_models(
    request: Request, client: Annotated[ClientContext, Depends(require_client)]
) -> ModelList:
    registry: ModelRegistry = request.app.state.registry
    models = sorted(registry.authorized_for(client.policies), key=lambda m: m.model_id)
    setattr(
        request.state,
        STATE_ROUTING_RECORD,
        RoutingRecord.minimal(
            str(getattr(request.state, STATE_REQUEST_ID)),
            client.client_id,
            ExecutionStatus.SUCCESS,
        ),
    )
    created = int(request.app.state.started_at)
    return ModelList(data=[ModelInfo.from_definition(m, created) for m in models])
