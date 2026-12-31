"""The single retry mechanism: same model, bounded attempts, absolute deadline (research R2)."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from intelliroute.domain.errors import MALFORMED_RESPONSE_ERROR_CLASS, ProviderError
from intelliroute.domain.ports import Clock
from intelliroute.domain.routing_types import ExecutionResult
from intelliroute.domain.types import (
    ExecutionStatus,
    ProviderErrorCategory,
    ProviderExecutionStatus,
)

AttemptCall = Callable[[float], Awaitable[ExecutionResult]]


@dataclass(frozen=True)
class ExecutionOutcome:
    """The provider phase of one request: the result or the last error, plus measurements."""

    result: ExecutionResult | None
    error: ProviderError | None
    attempts: int
    provider_execution_status: ProviderExecutionStatus
    provider_status_code: int | None
    provider_phase_ms: float

    @property
    def status(self) -> ExecutionStatus:
        """`success`, or the client-facing outcome of the final failure (research R12)."""
        if self.result is not None:
            return ExecutionStatus.SUCCESS
        if self.error is None or self.error.category is ProviderErrorCategory.TRANSIENT_TIMEOUT:
            return ExecutionStatus.PROVIDER_TIMEOUT
        return ExecutionStatus.PROVIDER_ERROR


def _execution_status(error: ProviderError) -> ProviderExecutionStatus:
    if error.category is ProviderErrorCategory.TRANSIENT_TIMEOUT:
        return ProviderExecutionStatus.TIMEOUT
    if error.category is ProviderErrorCategory.TRANSIENT:
        return ProviderExecutionStatus.TRANSIENT_ERROR
    if error.error_class == MALFORMED_RESPONSE_ERROR_CLASS:
        return ProviderExecutionStatus.MALFORMED_RESPONSE
    return ProviderExecutionStatus.PERMANENT_ERROR


class RetryPolicy:
    """Built from plain values and the `Clock` port by the composition root; stores no deadline.

    The `call` passed to `run` must reuse the same model and `ProviderRequest` for every attempt
    (research R11 lifecycle contract); this policy never changes the model.
    """

    def __init__(self, retry_count: int, backoff_base_s: float, clock: Clock) -> None:
        if retry_count < 0:
            raise ValueError("retry_count must be >= 0")
        if backoff_base_s < 0:
            raise ValueError("backoff_base_s must be >= 0")
        self._retry_count = retry_count
        self._backoff_base_s = backoff_base_s
        self._clock = clock

    async def run(
        self, call: AttemptCall, deadline: float, attempt_timeout_s: float
    ) -> ExecutionOutcome:
        started = self._clock.monotonic()
        attempts = 0
        last_error: ProviderError | None = None

        for retry in range(self._retry_count + 1):
            remaining = deadline - self._clock.monotonic()
            if remaining <= 0:
                break
            attempts += 1
            timeout_s = min(attempt_timeout_s, remaining)
            try:
                # The executor enforces `timeout_s` itself; `wait_for` only guarantees the
                # deadline if an executor overruns.
                result = await asyncio.wait_for(call(timeout_s), timeout_s)
            except ProviderError as error:
                last_error = error
            except TimeoutError:
                last_error = ProviderError(ProviderErrorCategory.TRANSIENT_TIMEOUT, "TimeoutError")
            else:
                return self._outcome(started, attempts, result=result)

            if not last_error.retryable or retry == self._retry_count:
                break
            wait_s = self._backoff_base_s * 2**retry
            if last_error.retry_after_s is not None:
                wait_s = max(wait_s, last_error.retry_after_s)
            if self._clock.monotonic() + wait_s >= deadline:
                break
            await self._clock.sleep(wait_s)

        return self._outcome(started, attempts, error=last_error)

    def _outcome(
        self,
        started: float,
        attempts: int,
        *,
        result: ExecutionResult | None = None,
        error: ProviderError | None = None,
    ) -> ExecutionOutcome:
        phase_ms = (self._clock.monotonic() - started) * 1000
        if result is not None:
            status = ProviderExecutionStatus.SUCCEEDED
        elif error is None:
            status = ProviderExecutionStatus.NOT_EXECUTED
        else:
            status = _execution_status(error)
        return ExecutionOutcome(
            result=result,
            error=error,
            attempts=attempts,
            provider_execution_status=status,
            provider_status_code=error.status_code if error is not None else None,
            provider_phase_ms=phase_ms,
        )
