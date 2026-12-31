"""HTTP error mapping (spec FR-009, data-model.md §2.13; contracts/openapi.yaml responses).

Every expected failure becomes the OpenAI-style envelope with the request id. Messages never echo
submitted values, provider text, or any model id other than the one the caller requested.
Unexpected exceptions are deliberately **not** handled here: the request middleware turns them into
a sanitized 500 inside the request context (research R20, finding H1).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from intelliroute.api.middleware import (
    STATE_CLIENT,
    STATE_REQUEST_ID,
    STATE_REQUESTED_MODEL,
    STATE_ROUTING_RECORD,
)
from intelliroute.api.schemas.errors import ErrorCode, ErrorResponse
from intelliroute.application.outcomes import ChatFailed
from intelliroute.application.records import RoutingRecord
from intelliroute.domain.errors import (
    ModelNotFoundError,
    NoAuthorizedModelsError,
    NoAvailableModelsError,
    NoEligibleModelError,
    UnsupportedCapabilityError,
)
from intelliroute.domain.models import ClientContext
from intelliroute.domain.types import ExclusionReason, ExecutionStatus

# Pydantic location segments that name a union member or validator rather than a field.
_UNION_TAGS = frozenset({"str", "int", "float", "bool", "none", "list", "dict"})
_VALUE_ERROR_PREFIX = "Value error, "


class InvalidRequestError(Exception):
    """A 400 `invalid_request` with a safe message and the offending field path."""

    def __init__(self, message: str, param: str | None) -> None:
        self.message = message
        self.param = param
        super().__init__(message)


class RequestLimitError(InvalidRequestError):
    """A configured request limit was exceeded (spec FR-001.8; finding L1)."""


class MessageLimitExceeded(RequestLimitError):
    def __init__(self, max_messages: int) -> None:
        super().__init__(f"messages must contain at most {max_messages} items", "messages")


class ImageLimitExceeded(RequestLimitError):
    def __init__(self, max_images: int, message_index: int, part_index: int) -> None:
        super().__init__(
            f"requests may contain at most {max_images} image parts",
            f"messages.{message_index}.content.{part_index}",
        )


class AuthenticationFailed(Exception):
    """Missing, malformed, unknown, or disabled API key; one response for every case."""

    MESSAGE = "Invalid or missing API key"


def describe_validation_error(exc: ValidationError) -> tuple[str | None, str]:
    """`(param, message)` for the first error; never includes the submitted value."""
    return describe_errors(
        exc.errors(include_input=False, include_context=False, include_url=False)
    )


def describe_errors(errors: Sequence[Any], skip_leading: int = 0) -> tuple[str | None, str]:
    """`(param, message)` from Pydantic error dicts, reading only `loc`, `type`, and `msg`."""
    if not errors:
        return None, "The request is invalid."
    first = errors[0]
    kind = first["type"]
    segments = [
        str(part)
        for part in tuple(first["loc"])[skip_leading:]
        if isinstance(part, int) or (part not in _UNION_TAGS and "[" not in part)
    ]
    param = ".".join(segments) if segments and kind != "json_invalid" else None
    if kind == "value_error":
        message = str(first["msg"]).removeprefix(_VALUE_ERROR_PREFIX)
    elif param is None:
        message = "The request body is not a valid JSON object."
    else:
        message = f"Invalid value for '{param}'."
    return param, message


def _no_eligible_message(failed: NoEligibleModelError) -> str:
    counts = [
        f"{reason.value}={failed.excluded_counts[reason]}"
        for reason in ExclusionReason
        if failed.excluded_counts.get(reason)
    ]
    return "No eligible model: " + ", ".join(counts) if counts else "No eligible model"


def chat_failure(failed: ChatFailed) -> tuple[int, ErrorCode, str, str | None]:
    """`(HTTP status, code, message, param)`, chosen by cause type first (data-model.md §2.13)."""
    cause = failed.cause
    if isinstance(cause, NoAvailableModelsError):
        return 503, "no_available_models", "No models are currently available", None
    if isinstance(cause, ModelNotFoundError):
        message = f"The model '{cause.model_id}' does not exist or you do not have access to it."
        return 404, "model_not_found", message, "model"
    if isinstance(cause, NoAuthorizedModelsError):
        return 403, "no_eligible_model", str(cause), None
    if isinstance(cause, UnsupportedCapabilityError):
        return 422, "unsupported_capability", str(cause), None
    if isinstance(cause, NoEligibleModelError):
        return 503, "no_eligible_model", _no_eligible_message(cause), None
    if failed.status is ExecutionStatus.PROVIDER_TIMEOUT:
        return 504, "provider_timeout", "The model provider did not respond in time.", None
    return 502, "provider_error", "The model provider failed to complete the request.", None


def error_response(
    request: Request,
    status: int,
    code: ErrorCode,
    message: str,
    param: str | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    request_id = str(getattr(request.state, STATE_REQUEST_ID, ""))
    envelope = ErrorResponse.build(code, message, request_id, param)
    return JSONResponse(envelope.model_dump(mode="json"), status_code=status, headers=headers)


def _minimal_record(request: Request, status: ExecutionStatus) -> None:
    client = getattr(request.state, STATE_CLIENT, None)
    if isinstance(client, ClientContext):
        setattr(
            request.state,
            STATE_ROUTING_RECORD,
            RoutingRecord.minimal(
                str(getattr(request.state, STATE_REQUEST_ID, "")),
                client.client_id,
                status,
                str(getattr(request.state, STATE_REQUESTED_MODEL, "")),
            ),
        )


async def _authentication_failed(request: Request, exc: Exception) -> JSONResponse:
    return error_response(request, 401, "invalid_api_key", AuthenticationFailed.MESSAGE)


async def _invalid_request(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, InvalidRequestError)
    _minimal_record(request, ExecutionStatus.INVALID_REQUEST)
    return error_response(request, 400, "invalid_request", exc.message, exc.param)


async def _request_validation_failed(request: Request, exc: Exception) -> JSONResponse:
    """FastAPI's own parameter validation: 400 `invalid_request` instead of its default 422."""
    assert isinstance(exc, RequestValidationError)
    param, message = describe_errors(exc.errors(), skip_leading=1)  # drop "body"/"query"/...
    return await _invalid_request(request, InvalidRequestError(message, param))


async def _chat_failed(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ChatFailed)
    setattr(request.state, STATE_ROUTING_RECORD, exc.record)
    status, code, message, param = chat_failure(exc)
    return error_response(request, status, code, message, param, exc.record.headers())


_HTTP_MESSAGES = {
    404: "The requested endpoint was not found.",
    405: "Method not allowed for this endpoint.",
}


async def _http_exception(request: Request, exc: Exception) -> JSONResponse:
    """Framework 404/405 responses in the standard envelope, without echoing the path (T090)."""
    assert isinstance(exc, StarletteHTTPException)
    message = _HTTP_MESSAGES.get(exc.status_code, "The request could not be completed.")
    headers = dict(exc.headers) if exc.headers else None
    return error_response(request, exc.status_code, "invalid_request", message, None, headers)


def register_error_handlers(app: FastAPI) -> None:
    handlers: dict[type[Exception], Any] = {
        AuthenticationFailed: _authentication_failed,
        InvalidRequestError: _invalid_request,
        RequestValidationError: _request_validation_failed,
        ChatFailed: _chat_failed,
        StarletteHTTPException: _http_exception,
    }
    for exc_type, handler in handlers.items():
        app.add_exception_handler(exc_type, handler)
