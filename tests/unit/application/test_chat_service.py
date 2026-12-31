"""ChatCompletionService (T061; data-model §2.13 ChatOutcome/ChatFailed, finding M2)."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from intelliroute.application.chat_service import ChatCompletionService
from intelliroute.application.outcomes import ChatFailed, ChatOutcome
from intelliroute.application.retry import ExecutionOutcome, RetryPolicy
from intelliroute.domain.errors import (
    ModelNotFoundError,
    NoAuthorizedModelsError,
    NoAvailableModelsError,
    NoEligibleModelError,
    ProviderError,
    UnsupportedCapabilityError,
)
from intelliroute.domain.models import ModelDefinition, RoutingRules
from intelliroute.domain.ports import ProviderRequest
from intelliroute.domain.registry import ModelRegistry
from intelliroute.domain.router import RoutingEngine
from intelliroute.domain.routing_types import ExecutionResult, RoutingRequest
from intelliroute.domain.types import ExclusionReason, ExecutionStatus, ProviderExecutionStatus
from intelliroute.infrastructure.llm.mock_executor import MockModelExecutor
from tests.support.routing import client, load_test_config, make_request

USER_MARKER = "privacy-marker-123"


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


class RecordingExecutor:
    def __init__(self) -> None:
        self.inner = MockModelExecutor()
        self.calls: list[tuple[str, ProviderRequest]] = []

    async def execute(
        self, model: ModelDefinition, request: ProviderRequest, timeout_s: float
    ) -> ExecutionResult:
        self.calls.append((model.model_id, request))
        return await self.inner.execute(model, request, timeout_s)


class RecordingRetry(RetryPolicy):
    def __init__(self) -> None:
        super().__init__(2, 0.0, FakeClock())
        self.runs: list[tuple[float, float]] = []

    async def run(
        self,
        call: Callable[[float], Awaitable[ExecutionResult]],
        deadline: float,
        attempt_timeout_s: float,
    ) -> ExecutionOutcome:
        self.runs.append((deadline, attempt_timeout_s))
        return await super().run(call, deadline, attempt_timeout_s)


def provider_request() -> ProviderRequest:
    return ProviderRequest(messages=({"role": "user", "content": "hello"},), user=USER_MARKER)


def build(
    registry: ModelRegistry | None = None,
) -> tuple[ChatCompletionService, RecordingExecutor, RecordingRetry, RoutingRules]:
    loaded, rules = load_test_config()
    executor, retry = RecordingExecutor(), RecordingRetry()
    service = ChatCompletionService(RoutingEngine(registry or loaded), rules, executor, retry)
    return service, executor, retry, rules


async def complete(
    service: ChatCompletionService, request: RoutingRequest, *policies: str
) -> ChatOutcome:
    return await service.complete(
        request, provider_request(), client(*policies), "req_TEST", 1000.0
    )


async def test_success_returns_result_record_and_selected_model(
    caplog: pytest.LogCaptureFixture,
) -> None:
    service, executor, retry, _ = build()
    with caplog.at_level(logging.DEBUG):
        outcome = await complete(service, make_request(), "general")
    assert outcome.selected.model_id == "mock-general"
    assert outcome.result.message.content == "hello"
    record = outcome.record
    assert record.status is ExecutionStatus.SUCCESS
    assert record.request_id == "req_TEST"
    assert record.client_id == "client-test"
    assert record.selected_model == "mock-general"
    assert record.attempts == 1
    assert record.provider_execution_status is ProviderExecutionStatus.SUCCEEDED
    assert record.usage is not None
    assert record.estimated_cost_usd == "0.000000"
    assert retry.runs == [(1000.0, outcome.selected.timeout_s)]
    assert not any("routing_decision" in r.getMessage() for r in caplog.records)
    # user reaches the provider, never the record
    ((_, sent),) = executor.calls
    assert sent.user == USER_MARKER
    assert USER_MARKER not in repr(record.to_log_dict()) + repr(record.to_client_metadata(1.0))


async def test_retries_reuse_the_same_provider_request_object() -> None:
    service, executor, _, _ = build()
    outcome = await complete(service, make_request(model="mock-flaky"), "general")
    assert outcome.record.attempts == 2
    assert len(executor.calls) == 2
    assert executor.calls[0][1] is executor.calls[1][1]


ROUTING_FAILURES: list[
    tuple[str, RoutingRequest, tuple[str, ...], type[Exception], ExecutionStatus]
] = [
    (
        "unknown model",
        make_request(model="no-such-model"),
        ("general",),
        ModelNotFoundError,
        ExecutionStatus.MODEL_NOT_FOUND,
    ),
    (
        "restricted model",
        make_request(model="mock-alpha"),
        ("general",),
        ModelNotFoundError,
        ExecutionStatus.MODEL_NOT_FOUND,
    ),
    (
        "no authorized model",
        make_request(),
        ("unassigned",),
        NoAuthorizedModelsError,
        ExecutionStatus.NO_ELIGIBLE_MODEL,
    ),
    (
        "unsupported capability",
        make_request(tools=True),
        ("text-only",),
        UnsupportedCapabilityError,
        ExecutionStatus.UNSUPPORTED_CAPABILITY,
    ),
    (
        "no eligible model",
        make_request(model="mock-disabled"),
        ("general",),
        NoEligibleModelError,
        ExecutionStatus.NO_ELIGIBLE_MODEL,
    ),
]


@pytest.mark.parametrize(
    ("label", "request_", "policies", "cause", "status"),
    ROUTING_FAILURES,
    ids=[f[0] for f in ROUTING_FAILURES],
)
async def test_routing_failures_raise_chat_failed_with_a_record(
    label: str,
    request_: RoutingRequest,
    policies: tuple[str, ...],
    cause: type[Exception],
    status: ExecutionStatus,
) -> None:
    service, executor, _, _ = build()
    with pytest.raises(ChatFailed) as info:
        await complete(service, request_, *policies)
    failed = info.value
    assert failed.status is status
    assert isinstance(failed.cause, cause)
    assert failed.record.status is status
    assert failed.record.attempts == 0
    assert failed.record.provider_execution_status is ProviderExecutionStatus.NOT_EXECUTED
    assert failed.record.classification is not None  # known even though routing failed
    assert failed.record.routing_reason
    assert executor.calls == []


async def test_no_available_models() -> None:
    service, _, _, _ = build(ModelRegistry([], policies={"general"}))
    with pytest.raises(ChatFailed) as info:
        await complete(service, make_request(), "general")
    assert info.value.status is ExecutionStatus.NO_AVAILABLE_MODELS
    assert isinstance(info.value.cause, NoAvailableModelsError)


async def test_no_eligible_model_records_the_excluded_counts() -> None:
    service, _, _, _ = build()
    with pytest.raises(ChatFailed) as info:
        await complete(service, make_request(model="mock-disabled"), "general")
    assert info.value.record.excluded_counts == {ExclusionReason.UNAVAILABLE: 1}


@pytest.mark.parametrize(
    ("model", "status", "execution_status", "attempts"),
    [
        ("mock-timeout", ExecutionStatus.PROVIDER_TIMEOUT, ProviderExecutionStatus.TIMEOUT, 3),
        ("mock-error", ExecutionStatus.PROVIDER_ERROR, ProviderExecutionStatus.PERMANENT_ERROR, 1),
        (
            "mock-unstable",
            ExecutionStatus.PROVIDER_ERROR,
            ProviderExecutionStatus.TRANSIENT_ERROR,
            3,
        ),
        (
            "mock-malformed",
            ExecutionStatus.PROVIDER_ERROR,
            ProviderExecutionStatus.MALFORMED_RESPONSE,
            1,
        ),
    ],
)
async def test_provider_failures_raise_chat_failed_with_the_execution_record(
    model: str, status: ExecutionStatus, execution_status: ProviderExecutionStatus, attempts: int
) -> None:
    service, executor, _, _ = build()
    with pytest.raises(ChatFailed) as info:
        await complete(service, make_request(model=model), "general")
    failed = info.value
    assert failed.status is status
    assert isinstance(failed.cause, ProviderError)
    assert failed.record.selected_model == model
    assert failed.record.attempts == attempts == len(executor.calls)
    assert failed.record.provider_execution_status is execution_status
    assert failed.record.usage is None
    assert failed.record.estimated_cost_usd is None


async def test_unexpected_exceptions_are_not_wrapped() -> None:
    service, _, _, rules = build()

    class Broken:
        async def execute(self, *args: Any) -> ExecutionResult:
            raise RuntimeError("boom")

    broken = ChatCompletionService(
        service.engine, rules, Broken(), RetryPolicy(0, 0.0, FakeClock())
    )
    with pytest.raises(RuntimeError):
        await complete(broken, make_request(), "general")
