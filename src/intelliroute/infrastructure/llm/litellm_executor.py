"""The LiteLLM execution adapter (research R1, R12, R13, R24).

Every non-mock provider is called the same way, through `litellm.acompletion`, with the
configured `provider_model`, `api_key`, and `api_base`. Retries are disabled here (`num_retries=0`,
`max_retries=0`); the application `RetryPolicy` is the only retry mechanism (research R2).
"""

from __future__ import annotations

import logging
import math
import os
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

# The gateway only ever contacts operator-configured provider endpoints. LiteLLM must not fetch its
# own catalogs, tokenizers, or remote settings (the cost map at import, among others): prices come
# from configuration, and an unrequested network call would break offline tests (research R18).
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
os.environ.setdefault("LITELLM_OFFLINE_MODE", "true")

import litellm  # noqa: E402
from litellm.exceptions import APIConnectionError, RateLimitError, Timeout  # noqa: E402

from intelliroute.domain.errors import MALFORMED_RESPONSE_ERROR_CLASS, ProviderError  # noqa: E402
from intelliroute.domain.models import ModelDefinition  # noqa: E402
from intelliroute.domain.ports import ProviderRequest  # noqa: E402
from intelliroute.domain.routing_types import (  # noqa: E402
    AssistantMessage,
    ExecutionResult,
    TokenUsage,
)
from intelliroute.domain.types import ProviderErrorCategory  # noqa: E402

Completion = Callable[..., Awaitable[Any]]

TIMEOUT = ProviderErrorCategory.TRANSIENT_TIMEOUT
TRANSIENT = ProviderErrorCategory.TRANSIENT
PERMANENT = ProviderErrorCategory.PERMANENT
LITELLM_LOGGERS = ("LiteLLM", "LiteLLM Router", "LiteLLM Proxy")

# Research R12, in one place. Classes are checked first, in order (`Timeout` subclasses
# `APIConnectionError`), then the HTTP status. Anything else is permanent.
_CLASS_CATEGORIES: tuple[tuple[type[BaseException], ProviderErrorCategory], ...] = (
    (Timeout, TIMEOUT),
    (TimeoutError, TIMEOUT),
    (APIConnectionError, TRANSIENT),
    (RateLimitError, TRANSIENT),
)
_STATUS_CATEGORIES: Mapping[int, ProviderErrorCategory] = {
    408: TIMEOUT,
    429: TRANSIENT,
    500: TRANSIENT,
    502: TRANSIENT,
    503: TRANSIENT,
    504: TRANSIENT,
    529: TRANSIENT,
}
# Errors raised before any HTTP response exists; LiteLLM still gives them a placeholder status.
_NO_HTTP_RESPONSE: tuple[type[BaseException], ...] = (APIConnectionError, TimeoutError)


def harden_litellm() -> None:
    """Stop LiteLLM from printing or exporting request content (research R13). Call at startup."""
    litellm.suppress_debug_info = True
    setattr(litellm, "telemetry", False)  # noqa: B010 - not declared by every LiteLLM version
    litellm.success_callback = []
    litellm.failure_callback = []
    for name in LITELLM_LOGGERS:
        logger = logging.getLogger(name)
        logger.setLevel(logging.WARNING)
        logger.handlers.clear()  # the gateway's JSON root handler stays the only writer
        logger.propagate = True


def parse_retry_after(value: str | None, now: datetime | None = None) -> float | None:
    """`Retry-After` as seconds or an HTTP date, never negative; `None` if absent or unparseable."""
    if value is None or not value.strip():
        return None
    text = value.strip()
    try:
        seconds = float(text)
    except ValueError:
        try:
            when = parsedate_to_datetime(text)
        except (TypeError, ValueError, IndexError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        seconds = (when - (now or datetime.now(UTC))).total_seconds()
    if not math.isfinite(seconds):
        return None
    return max(0.0, seconds)


def _header(headers: Any, name: str) -> str | None:
    if headers is None:
        return None
    try:
        items: Iterable[tuple[Any, Any]] = headers.items()
    except AttributeError:
        return None
    for key, value in items:
        if str(key).lower() == name:
            return str(value)
    return None


def _retry_after(exc: BaseException) -> float | None:
    sources = (
        getattr(exc, "headers", None),
        getattr(exc, "litellm_response_headers", None),
        getattr(getattr(exc, "response", None), "headers", None),
    )
    for headers in sources:
        value = _header(headers, "retry-after")
        if value is not None:
            return parse_retry_after(value)
    return None


def map_exception(exc: BaseException) -> ProviderError:
    """Translate any provider-call exception into a `ProviderError` with no provider text."""
    raw_status = getattr(exc, "status_code", None)
    status = raw_status if isinstance(raw_status, int) else None
    category = next((c for cls, c in _CLASS_CATEGORIES if isinstance(exc, cls)), None)
    if category is None:
        category = _STATUS_CATEGORIES.get(status, PERMANENT) if status is not None else PERMANENT
    if isinstance(exc, _NO_HTTP_RESPONSE) and not isinstance(exc, Timeout):
        status = None
    retry_after = _retry_after(exc) if category is not PERMANENT else None
    return ProviderError(category, type(exc).__name__, status, retry_after)


def _plain(value: Any) -> Any:
    """A deep, mutable copy, so LiteLLM can never modify the shared `ProviderRequest`."""
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    return value


def _as_mapping(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        dumped = dump()
        if isinstance(dumped, Mapping):
            return dict(dumped)
    return dict(vars(value))


def _malformed() -> ProviderError:
    return ProviderError(PERMANENT, MALFORMED_RESPONSE_ERROR_CLASS)


def _usage(raw: Any) -> TokenUsage | None:
    if raw is None:
        return None
    prompt = getattr(raw, "prompt_tokens", None)
    completion = getattr(raw, "completion_tokens", None)
    if not isinstance(prompt, int) or not isinstance(completion, int):
        return None
    total = getattr(raw, "total_tokens", None)
    return TokenUsage(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=total if isinstance(total, int) else prompt + completion,
    )


def normalize_response(response: Any, attempt_latency_ms: float) -> ExecutionResult:
    """Map a LiteLLM (OpenAI-format) response to `ExecutionResult`; tool calls pass through."""
    choices = getattr(response, "choices", None)
    if not choices:
        raise _malformed()
    choice = choices[0]
    message = getattr(choice, "message", None)
    if message is None:
        raise _malformed()
    content = getattr(message, "content", None)
    tool_calls = getattr(message, "tool_calls", None)
    response_id = getattr(response, "id", None)
    return ExecutionResult(
        message=AssistantMessage(
            role="assistant",
            content=content if content is None or isinstance(content, str) else str(content),
            tool_calls=tuple(_as_mapping(call) for call in tool_calls) if tool_calls else None,
        ),
        finish_reason=str(getattr(choice, "finish_reason", None) or "stop"),
        usage=_usage(getattr(response, "usage", None)),
        attempt_latency_ms=attempt_latency_ms,
        provider_response_id=response_id if isinstance(response_id, str) else None,
    )


class LiteLLMExecutor:
    """Implements the `ModelExecutor` port for every non-mock provider. Never logs content."""

    def __init__(self, completion: Completion | None = None) -> None:
        self._completion = completion

    async def execute(
        self, model: ModelDefinition, request: ProviderRequest, timeout_s: float
    ) -> ExecutionResult:
        api_key: str | None = None
        key_env = model.execution.api_key_env
        if key_env is not None:
            # Read at call time; never fall back to LiteLLM's own environment lookups.
            api_key = os.environ.get(key_env) or None
            if api_key is None:
                raise ProviderError(PERMANENT, "CredentialsMissing")

        kwargs: dict[str, Any] = _plain(dict(request.params))
        if request.user is not None:
            kwargs["user"] = request.user
        kwargs.update(
            model=model.provider_model,
            messages=_plain(request.messages),
            api_key=api_key,
            api_base=model.execution.api_base,
            timeout=timeout_s,
            num_retries=0,
            max_retries=0,
        )
        completion = self._completion or litellm.acompletion
        started = time.perf_counter()
        try:
            response = await completion(**kwargs)
        except ProviderError:
            raise
        except Exception as exc:
            raise map_exception(exc) from None
        return normalize_response(response, (time.perf_counter() - started) * 1000)
