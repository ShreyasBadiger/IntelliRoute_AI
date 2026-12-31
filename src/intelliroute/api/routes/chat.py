"""`POST /v1/chat/completions` (spec FR-001, FR-007, FR-008; contracts/openapi.yaml).

Processing order (research R21): the middleware enforces the body limit, `require_client`
authenticates, and only then is the body read and validated. There is no Pydantic body parameter,
so FastAPI never parses the body before authentication; the OpenAPI request body is declared by
`request_body_openapi`.
"""

from __future__ import annotations

import time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from intelliroute.api.dependencies import require_client
from intelliroute.api.errors import InvalidRequestError, describe_validation_error
from intelliroute.api.mappers import RequestLimits, to_domain
from intelliroute.api.middleware import (
    STATE_REQUEST_ID,
    STATE_REQUESTED_MODEL,
    STATE_ROUTING_RECORD,
    STATE_T0,
)
from intelliroute.api.schemas.chat import ChatCompletionRequest, ChatCompletionResponse
from intelliroute.application.chat_service import ChatCompletionService
from intelliroute.application.outcomes import ChatOutcome
from intelliroute.domain.models import ClientContext
from intelliroute.domain.ports import Clock

router = APIRouter()

COMPONENTS_REF = "#/components/schemas/{model}"


def request_body_openapi() -> tuple[dict[str, Any], dict[str, Any]]:
    """`(requestBody, component schemas)` for `ChatCompletionRequest`."""
    schema = ChatCompletionRequest.model_json_schema(ref_template=COMPONENTS_REF)
    components = schema.pop("$defs", {})
    components["ChatCompletionRequest"] = schema
    body = {
        "required": True,
        "content": {
            "application/json": {
                "schema": {"$ref": COMPONENTS_REF.format(model="ChatCompletionRequest")}
            }
        },
    }
    return body, components


def response_id(outcome: ChatOutcome, request_id: str) -> str:
    """The provider id when non-empty, else `chatcmpl-` + the request id after `req_` (L4)."""
    provider_id = outcome.result.provider_response_id
    return provider_id if provider_id else "chatcmpl-" + request_id.removeprefix("req_")


def build_response(outcome: ChatOutcome, request_id: str, latency_ms: float) -> dict[str, Any]:
    result = outcome.result
    message: dict[str, Any] = {"role": "assistant", "content": result.message.content}
    if result.message.tool_calls is not None:
        message["tool_calls"] = [dict(call) for call in result.message.tool_calls]
    usage = result.usage
    return {
        "id": response_id(outcome, request_id),
        "object": "chat.completion",
        "created": int(time.time()),
        "model": outcome.selected.model_id,
        "choices": [{"index": 0, "message": message, "finish_reason": result.finish_reason}],
        "usage": (
            None
            if usage is None
            else {
                "prompt_tokens": usage.prompt_tokens,
                "completion_tokens": usage.completion_tokens,
                "total_tokens": usage.total_tokens,
            }
        ),
        "intelliroute": outcome.record.to_client_metadata(latency_ms),
    }


@router.post(
    "/v1/chat/completions",
    tags=["chat"],
    response_model=ChatCompletionResponse,
    openapi_extra={"requestBody": request_body_openapi()[0]},
)
async def create_chat_completion(
    request: Request, client: Annotated[ClientContext, Depends(require_client)]
) -> JSONResponse:
    state = request.state
    request_id = str(getattr(state, STATE_REQUEST_ID))
    try:
        chat = ChatCompletionRequest.model_validate_json(await request.body())
    except ValidationError as exc:
        param, message = describe_validation_error(exc)
        raise InvalidRequestError(message, param) from None
    setattr(state, STATE_REQUESTED_MODEL, chat.model)

    app_state = request.app.state
    limits: RequestLimits = app_state.limits
    routing_request, provider_request = to_domain(chat, limits)

    service: ChatCompletionService = app_state.service
    clock: Clock = app_state.clock
    t0 = float(getattr(state, STATE_T0))
    deadline = t0 + float(app_state.total_deadline_s)
    outcome = await service.complete(
        routing_request, provider_request, client, request_id, deadline
    )
    setattr(state, STATE_ROUTING_RECORD, outcome.record)

    latency_ms = (clock.monotonic() - t0) * 1000.0
    return JSONResponse(
        build_response(outcome, request_id, latency_ms), headers=outcome.record.headers()
    )
