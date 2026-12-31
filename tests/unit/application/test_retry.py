"""RetryPolicy: bounded same-model retries, absolute deadline (T049; FR-006.3, FR-009.4, R2)."""

from __future__ import annotations

import time
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

import pytest

from intelliroute.application.retry import ExecutionOutcome, RetryPolicy
from intelliroute.domain.errors import MALFORMED_RESPONSE_ERROR_CLASS, ProviderError
from intelliroute.domain.models import ExecutionTarget, MockBehavior, ModelDefinition
from intelliroute.domain.ports import ProviderRequest, SystemClock
from intelliroute.domain.routing_types import AssistantMessage, ExecutionResult
from intelliroute.domain.types import (
    AvailabilityReason,
    Capability,
    Classification,
    ExecutionStatus,
    MockBehaviorKind,
    Provider,
    ProviderErrorCategory,
    ProviderExecutionStatus,
)
from intelliroute.infrastructure.llm.mock_executor import MockModelExecutor

TIMEOUT = ProviderErrorCategory.TRANSIENT_TIMEOUT
TRANSIENT = ProviderErrorCategory.TRANSIENT
PERMANENT = ProviderErrorCategory.PERMANENT
OK = ExecutionResult(
    message=AssistantMessage(content="ok"), finish_reason="stop", usage=None, attempt_latency_ms=1.0
)
START = 1000.0


class FakeClock:
    """Virtual time: `sleep` advances instantly and records each wait."""

    def __init__(self, now: float = START) -> None:
        self.now = now
        self.waits: list[float] = []

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.now += seconds


class Slow:
    def __init__(self, seconds: float) -> None:
        self.seconds = seconds


Step = ExecutionResult | ProviderError | Slow


class ScriptedCall:
    """Plays back one step per attempt; a `Slow` step longer than the timeout times out."""

    def __init__(self, clock: FakeClock, steps: Sequence[Step]) -> None:
        self.clock = clock
        self.steps = list(steps)
        self.timeouts: list[float] = []
        self.started_at: list[float] = []

    async def __call__(self, timeout_s: float) -> ExecutionResult:
        self.timeouts.append(timeout_s)
        self.started_at.append(self.clock.now)
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if isinstance(step, Slow):
            if step.seconds > timeout_s:
                self.clock.now += timeout_s
                raise ProviderError(TIMEOUT, "Timeout", 408)
            self.clock.now += step.seconds
            return OK
        if isinstance(step, ProviderError):
            return _raise(step)
        return step


def _raise(error: ProviderError) -> ExecutionResult:
    raise error


def err(category: ProviderErrorCategory, status: int | None = None, **kwargs: Any) -> ProviderError:
    return ProviderError(category, kwargs.pop("error_class", "Err"), status, **kwargs)


async def run(
    steps: Sequence[Step],
    *,
    retry_count: int = 2,
    deadline_in: float = 60.0,
    attempt_timeout_s: float = 30.0,
    clock: FakeClock | None = None,
) -> tuple[ExecutionOutcome, ScriptedCall, FakeClock]:
    clock = clock or FakeClock()
    call = ScriptedCall(clock, steps)
    policy = RetryPolicy(retry_count=retry_count, backoff_base_s=0.5, clock=clock)
    outcome = await policy.run(call, clock.now + deadline_in, attempt_timeout_s)
    return outcome, call, clock


# --- retry budget ------------------------------------------------------------------------------


@pytest.mark.parametrize("retry_count", [0, 1, 2])
async def test_retryable_errors_use_exactly_the_budget(retry_count: int) -> None:
    outcome, _, _ = await run([err(TRANSIENT, 503)], retry_count=retry_count)
    assert outcome.attempts == retry_count + 1


@pytest.mark.parametrize(
    ("status", "error_class"),
    [
        (401, "AuthenticationError"),
        (403, "PermissionDeniedError"),
        (400, "BadRequestError"),
        (422, "UnprocessableEntityError"),
        (501, "APIError"),
    ],
)
async def test_non_retryable_errors_get_one_attempt(status: int, error_class: str) -> None:
    outcome, _, clock = await run([err(PERMANENT, status, error_class=error_class)])
    assert outcome.attempts == 1
    assert clock.waits == []
    assert outcome.status is ExecutionStatus.PROVIDER_ERROR
    assert outcome.provider_execution_status is ProviderExecutionStatus.PERMANENT_ERROR
    assert outcome.provider_status_code == status


@pytest.mark.parametrize(
    "first",
    [
        err(TRANSIENT, None, error_class="APIConnectionError"),
        err(TIMEOUT, 408),
        err(TRANSIENT, 429),
        err(TRANSIENT, 500),
        err(TRANSIENT, 502),
        err(TRANSIENT, 503),
        err(TRANSIENT, 504),
        err(TRANSIENT, 529),
    ],
)
async def test_each_retryable_class_is_retried(first: ProviderError) -> None:
    outcome, _, _ = await run([first, OK])
    assert outcome.attempts == 2
    assert outcome.result is OK
    assert outcome.status is ExecutionStatus.SUCCESS
    assert outcome.provider_execution_status is ProviderExecutionStatus.SUCCEEDED


async def test_slow_response_times_out_is_counted_and_retried() -> None:
    outcome, call, _ = await run([Slow(40.0), OK], attempt_timeout_s=10.0)
    assert outcome.attempts == 2
    assert call.timeouts[0] == 10.0
    assert outcome.result is OK


async def test_connection_timeouts_until_exhausted_give_provider_timeout() -> None:
    outcome, _, _ = await run([err(TIMEOUT, None, error_class="Timeout")])
    assert outcome.attempts == 3
    assert outcome.status is ExecutionStatus.PROVIDER_TIMEOUT
    assert outcome.provider_execution_status is ProviderExecutionStatus.TIMEOUT


async def test_retry_exhaustion_is_provider_error_with_transient_status() -> None:
    outcome, _, _ = await run([err(TRANSIENT, 503)])
    assert outcome.attempts == 3
    assert outcome.status is ExecutionStatus.PROVIDER_ERROR
    assert outcome.provider_execution_status is ProviderExecutionStatus.TRANSIENT_ERROR
    assert outcome.provider_status_code == 503
    assert isinstance(outcome.error, ProviderError)


async def test_malformed_response_status() -> None:
    outcome, _, _ = await run([err(PERMANENT, None, error_class=MALFORMED_RESPONSE_ERROR_CLASS)])
    assert outcome.provider_execution_status is ProviderExecutionStatus.MALFORMED_RESPONSE
    assert outcome.status is ExecutionStatus.PROVIDER_ERROR


# --- backoff and Retry-After ---------------------------------------------------------------------


async def test_default_backoff_waits() -> None:
    _, _, clock = await run([err(TRANSIENT, 503)])
    assert clock.waits == [0.5, 1.0]


async def test_retry_after_wins_when_longer_than_backoff() -> None:
    _, _, clock = await run([err(TRANSIENT, 429, retry_after_s=2.0)])
    assert clock.waits == [2.0, 2.0]
    _, _, clock = await run([err(TRANSIENT, 429, retry_after_s=0.1)])
    assert clock.waits == [0.5, 1.0]


async def test_retry_after_reaching_the_deadline_means_no_retry() -> None:
    outcome, _, clock = await run([err(TRANSIENT, 429, retry_after_s=10.0)], deadline_in=10.0)
    assert outcome.attempts == 1
    assert clock.waits == []
    assert outcome.provider_status_code == 429
    assert clock.now == START  # returned at once


# --- absolute deadline ---------------------------------------------------------------------------


async def test_each_attempt_gets_the_smaller_of_its_timeout_and_the_time_left() -> None:
    _, call, _ = await run([err(TRANSIENT, 503)], deadline_in=5.0, attempt_timeout_s=30.0)
    assert call.timeouts == [5.0, 4.5, 3.5]  # time left after waits of 0.5 s and then 1.0 s


async def test_no_attempt_starts_at_or_after_the_deadline() -> None:
    outcome, call, _ = await run([OK], deadline_in=0.0)
    assert outcome.attempts == 0
    assert call.timeouts == []
    assert outcome.status is ExecutionStatus.PROVIDER_TIMEOUT
    assert outcome.provider_execution_status is ProviderExecutionStatus.NOT_EXECUTED


async def test_a_retry_whose_wait_would_reach_the_deadline_is_not_started() -> None:
    outcome, call, clock = await run([err(TRANSIENT, 503)], deadline_in=1.2)
    # attempt 1 at t=0, wait 0.5, attempt 2 at t=0.5; a 1.0 s wait would end at 1.5 >= 1.2.
    assert outcome.attempts == 2
    assert clock.waits == [0.5]
    assert all(start < START + 1.2 for start in call.started_at)


async def test_phase_ends_by_the_deadline_even_when_it_starts_late() -> None:
    outcome, _, clock = await run([Slow(5.0)], deadline_in=0.8, attempt_timeout_s=30.0)
    assert clock.now <= START + 0.8
    assert outcome.status is ExecutionStatus.PROVIDER_TIMEOUT
    assert outcome.provider_phase_ms <= 800


async def test_budget_runs_out_before_the_deadline() -> None:
    outcome, _, clock = await run([err(TRANSIENT, 503)], retry_count=1, deadline_in=600.0)
    assert outcome.attempts == 2
    assert clock.now < START + 600.0


async def test_deadline_runs_out_before_the_budget() -> None:
    outcome, _, _ = await run([Slow(100.0)], retry_count=2, deadline_in=1.0, attempt_timeout_s=0.6)
    assert outcome.attempts == 1  # a 0.5 s wait after 0.6 s would reach the 1.0 s deadline


# --- reporting and same-model guarantee ----------------------------------------------------------


async def test_outcome_reports_everything_on_success() -> None:
    outcome, _, _ = await run([err(TRANSIENT, 503), OK])
    assert outcome.attempts == 2
    assert outcome.provider_status_code is None
    assert outcome.error is None
    assert outcome.provider_phase_ms == pytest.approx(500.0)


def flaky_model(**behavior: Any) -> ModelDefinition:
    return ModelDefinition(
        model_id="mock-flaky",
        provider=Provider.MOCK,
        provider_model="mock/flaky",
        capabilities=frozenset({Capability.CHAT}),
        context_window=8192,
        input_price_per_mtok=Decimal("0"),
        output_price_per_mtok=Decimal("0"),
        available=True,
        availability_reason=AvailabilityReason.ENABLED,
        priorities={Classification.SIMPLE: 1},
        allowed_policies=frozenset({"general"}),
        timeout_s=30.0,
        execution=ExecutionTarget(
            mock=MockBehavior(
                kind=behavior.pop("kind", MockBehaviorKind.TRANSIENT_THEN_SUCCESS), **behavior
            )
        ),
    )


async def test_transient_then_success_gives_two_attempts_on_the_same_model_and_request() -> None:
    executor = MockModelExecutor()
    model = flaky_model()
    request = ProviderRequest(messages=({"role": "user", "content": "hello"},))
    seen: list[tuple[str, int]] = []

    async def call(timeout_s: float) -> ExecutionResult:
        seen.append((model.model_id, id(request)))
        return await executor.execute(model, request, timeout_s)

    clock = FakeClock()
    outcome = await RetryPolicy(2, 0.5, clock).run(call, clock.now + 60, model.timeout_s)
    assert outcome.attempts == 2
    assert outcome.result is not None
    assert outcome.result.message.content == "hello"
    assert len(set(seen)) == 1  # the same model and the same ProviderRequest object every time


async def test_real_time_sanity_with_the_mock_executor() -> None:
    executor = MockModelExecutor()
    model = flaky_model(kind=MockBehaviorKind.ECHO, latency_ms=200)
    request = ProviderRequest(messages=({"role": "user", "content": "hello"},))
    clock = SystemClock()
    started = time.monotonic()
    deadline = clock.monotonic() + 0.3
    outcome = await RetryPolicy(2, 0.5, clock).run(
        lambda timeout_s: executor.execute(model, request, timeout_s), deadline, 0.05
    )
    assert outcome.status is ExecutionStatus.PROVIDER_TIMEOUT
    assert time.monotonic() <= started + 0.3 + 0.05
