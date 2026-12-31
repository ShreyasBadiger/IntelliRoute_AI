"""Deterministic mock provider (spec FR-006.2, research R11). No credentials, no network."""

from __future__ import annotations

import asyncio
import time
import weakref
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from intelliroute.domain.errors import MALFORMED_RESPONSE_ERROR_CLASS, ProviderError
from intelliroute.domain.models import MockBehavior, ModelDefinition
from intelliroute.domain.ports import ProviderRequest
from intelliroute.domain.routing_types import AssistantMessage, ExecutionResult, TokenUsage
from intelliroute.domain.tokens import (
    USER_ROLE,
    count_message_parts,
    estimate_text_tokens,
    estimate_tokens,
    text_parts,
)
from intelliroute.domain.types import MockBehaviorKind, ProviderErrorCategory

Kind = MockBehaviorKind
DEFAULT_BEHAVIOR = MockBehavior(kind=Kind.ECHO)

# Failures each behavior raises; the classes mirror the LiteLLM exceptions they stand in for.
_FAILURES: Mapping[MockBehaviorKind, Callable[[MockBehavior], ProviderError]] = {
    Kind.CONNECTION_ERROR: lambda b: ProviderError(
        ProviderErrorCategory.TRANSIENT, "APIConnectionError"
    ),
    Kind.TRANSIENT: lambda b: ProviderError(
        ProviderErrorCategory.TRANSIENT, "ServiceUnavailableError", 503
    ),
    Kind.RATE_LIMITED: lambda b: ProviderError(
        ProviderErrorCategory.TRANSIENT, "RateLimitError", 429, b.retry_after_s
    ),
    Kind.ERROR: lambda b: ProviderError(ProviderErrorCategory.PERMANENT, "BadRequestError", 400),
    Kind.MALFORMED: lambda b: ProviderError(
        ProviderErrorCategory.PERMANENT, MALFORMED_RESPONSE_ERROR_CLASS
    ),
}


def _timeout() -> ProviderError:
    return ProviderError(ProviderErrorCategory.TRANSIENT_TIMEOUT, "Timeout", 408)


def echo_content(messages: Sequence[Mapping[str, Any]]) -> str:
    """The last user message's text parts joined by newlines, or "" (spec FR-006.2)."""
    for message in reversed(messages):
        if message.get("role") == USER_ROLE:
            return "\n".join(text_parts(message.get("content")))
    return ""


class MockModelExecutor:
    """Implements the `ModelExecutor` port for `provider: mock` models.

    `transient_then_success` state follows the research R11 lifecycle contract: one
    `ProviderRequest` object is one execution lifecycle, tracked by identity through weak
    references, so nothing is kept alive and independent or concurrent requests never interact.
    """

    def __init__(self) -> None:
        self._failed_once: dict[int, weakref.ref[ProviderRequest]] = {}

    @property
    def tracked_requests(self) -> int:
        return len(self._failed_once)

    async def execute(
        self, model: ModelDefinition, request: ProviderRequest, timeout_s: float
    ) -> ExecutionResult:
        behavior = model.execution.mock or DEFAULT_BEHAVIOR
        started = time.perf_counter()

        if behavior.kind is Kind.TIMEOUT:
            await asyncio.sleep(timeout_s)
            raise _timeout()
        latency_s = behavior.latency_ms / 1000
        if latency_s > timeout_s:
            await asyncio.sleep(timeout_s)
            raise _timeout()
        if latency_s:
            await asyncio.sleep(latency_s)

        failure = _FAILURES.get(behavior.kind)
        if failure is not None:
            raise failure(behavior)
        if behavior.kind is Kind.TRANSIENT_THEN_SUCCESS and self._first_attempt(request):
            raise ProviderError(ProviderErrorCategory.TRANSIENT, "ServiceUnavailableError", 503)

        if behavior.kind is Kind.FIXED:
            content = behavior.fixed_content or ""
        else:
            content = echo_content(request.messages)
        usage = None if behavior.kind is Kind.NO_USAGE else _usage(request, content)
        return ExecutionResult(
            message=AssistantMessage(content=content),
            finish_reason="stop",
            usage=usage,
            attempt_latency_ms=(time.perf_counter() - started) * 1000,
        )

    def _first_attempt(self, request: ProviderRequest) -> bool:
        """True (and remembered) on a request's first attempt; False, and forgotten, on its retry.

        No `await` happens here, so concurrent requests can't interleave inside the check.
        """
        key = id(request)
        ref = self._failed_once.get(key)
        if ref is not None and ref() is request:
            del self._failed_once[key]
            return False
        self._failed_once[key] = weakref.ref(request, self._forget(key))
        return True

    def _forget(self, key: int) -> Callable[[weakref.ref[ProviderRequest]], None]:
        def callback(dead: weakref.ref[ProviderRequest]) -> None:
            if self._failed_once.get(key) is dead:
                del self._failed_once[key]

        return callback


def _usage(request: ProviderRequest, content: str) -> TokenUsage:
    parts = count_message_parts(request.messages)
    prompt = estimate_tokens(parts.text_part_chars, parts.message_count, parts.image_count)
    completion = estimate_text_tokens(content)
    return TokenUsage(
        prompt_tokens=prompt, completion_tokens=completion, total_tokens=prompt + completion
    )
