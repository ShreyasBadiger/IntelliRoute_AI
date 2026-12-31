"""OpenAI-style error envelope (data-model.md §4 `ErrorResponse`; spec FR-009.2)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator

ErrorCode = Literal[
    "invalid_api_key",
    "payload_too_large",
    "invalid_request",
    "model_not_found",
    "unsupported_capability",
    "no_eligible_model",
    "no_available_models",
    "provider_timeout",
    "provider_error",
    "internal_error",
]

ErrorType = Literal[
    "invalid_request_error",
    "authentication_error",
    "model_not_found",
    "unsupported_capability",
    "no_eligible_model",
    "no_available_models",
    "provider_timeout",
    "provider_error",
    "internal_error",
]

_TYPE_OVERRIDES: dict[str, ErrorType] = {
    "invalid_api_key": "authentication_error",
    "invalid_request": "invalid_request_error",
    "payload_too_large": "invalid_request_error",
}


def error_type_for(code: ErrorCode) -> ErrorType:
    """`type` equals `code`, except for 401 (authentication) and 400/413 (invalid request)."""
    override = _TYPE_OVERRIDES.get(code)
    if override is not None:
        return override
    return code  # type: ignore[return-value]


class ErrorBody(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    message: str
    type: ErrorType
    code: ErrorCode
    param: str | None = None
    request_id: str

    @model_validator(mode="after")
    def _type_matches_code(self) -> ErrorBody:
        if self.type != error_type_for(self.code):
            raise ValueError("ErrorResponse.type does not match ErrorResponse.code")
        return self


class ErrorResponse(BaseModel):
    """`{"error": {"message", "type", "code", "param", "request_id"}}`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    error: ErrorBody

    @classmethod
    def build(
        cls, code: ErrorCode, message: str, request_id: str, param: str | None = None
    ) -> ErrorResponse:
        return cls(
            error=ErrorBody(
                message=message,
                type=error_type_for(code),
                code=code,
                param=param,
                request_id=request_id,
            )
        )
