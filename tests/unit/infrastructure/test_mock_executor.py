"""MockModelExecutor and CompositeExecutor (T046, T052; spec FR-006.2, research R11)."""

from __future__ import annotations

import asyncio
import gc
import time
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

import pytest

from intelliroute.domain.errors import MALFORMED_RESPONSE_ERROR_CLASS, ProviderError
from intelliroute.domain.models import ExecutionTarget, MockBehavior, ModelDefinition
from intelliroute.domain.ports import ProviderRequest
from intelliroute.domain.routing_types import ExecutionResult, RoutingRequest
from intelliroute.domain.tokens import HeuristicTokenEstimator, count_message_parts
from intelliroute.domain.types import (
    AvailabilityReason,
    Capability,
    Classification,
    MockBehaviorKind,
    Provider,
    ProviderErrorCategory,
)
from intelliroute.infrastructure.llm.composite_executor import CompositeExecutor
from intelliroute.infrastructure.llm.mock_executor import MockModelExecutor

Kind = MockBehaviorKind
IMAGE = {"type": "image_url", "image_url": {"url": "https://example.invalid/a.png"}}


def mock_model(kind: MockBehaviorKind | None = Kind.ECHO, **behavior: Any) -> ModelDefinition:
    return ModelDefinition(
        model_id="mock-test",
        provider=Provider.MOCK,
        provider_model="mock/test",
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
            mock=None if kind is None else MockBehavior(kind=kind, **behavior)
        ),
    )


def request(*messages: Mapping[str, Any]) -> ProviderRequest:
    return ProviderRequest(messages=messages or ({"role": "user", "content": "hello"},))


def estimator_tokens(provider_request: ProviderRequest) -> int:
    parts = count_message_parts(provider_request.messages)
    routing = RoutingRequest(
        requested_model="auto",
        user_texts=parts.user_texts,
        text_part_chars=parts.text_part_chars,
        message_count=parts.message_count,
        turn_count=parts.turn_count,
        image_count=parts.image_count,
        has_tools=False,
        structured_output_requested=False,
        max_output_tokens=None,
    )
    return HeuristicTokenEstimator().estimate_input_tokens(routing)


async def run(
    model: ModelDefinition, provider_request: ProviderRequest | None = None, timeout_s: float = 5
) -> ExecutionResult:
    return await MockModelExecutor().execute(model, provider_request or request(), timeout_s)


async def failure(model: ModelDefinition, timeout_s: float = 5) -> ProviderError:
    with pytest.raises(ProviderError) as info:
        await run(model, timeout_s=timeout_s)
    return info.value


# --- success content and deterministic usage (analysis finding M1) -----------------------------


async def test_echo_returns_the_last_user_message_with_exact_usage() -> None:
    result = await run(mock_model())
    assert result.message.role == "assistant"
    assert result.message.content == "hello"
    assert result.finish_reason == "stop"
    assert result.usage is not None
    assert (result.usage.prompt_tokens, result.usage.completion_tokens) == (6, 2)
    assert result.usage.total_tokens == 8


async def test_echo_joins_the_last_user_messages_text_parts_in_order() -> None:
    provider_request = request(
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "ok"},
        {
            "role": "user",
            "content": [{"type": "text", "text": "a"}, IMAGE, {"type": "text", "text": "bc"}],
        },
    )
    result = await run(mock_model(), provider_request)
    assert result.message.content == "a\nbc"
    assert result.usage is not None
    assert result.usage.prompt_tokens == estimator_tokens(provider_request) == 107
    assert result.usage.completion_tokens == 1


@pytest.mark.parametrize(
    "messages",
    [
        ({"role": "system", "content": "no user here"},),
        ({"role": "user", "content": "earlier"}, {"role": "user", "content": [IMAGE]}),
    ],
)
async def test_echo_without_user_text_is_empty(messages: tuple[Mapping[str, Any], ...]) -> None:
    result = await run(mock_model(), request(*messages))
    assert result.message.content == ""
    assert result.usage is not None
    assert result.usage.completion_tokens == 0


async def test_missing_mock_block_defaults_to_echo() -> None:
    assert (await run(mock_model(None))).message.content == "hello"


async def test_fixed_returns_configured_content() -> None:
    result = await run(mock_model(Kind.FIXED, fixed_content="This is fixed."))
    assert result.message.content == "This is fixed."
    assert result.usage is not None
    assert result.usage.completion_tokens == 4
    assert result.usage.total_tokens == 6 + 4


async def test_fixed_without_content_is_empty() -> None:
    assert (await run(mock_model(Kind.FIXED))).message.content == ""


async def test_no_usage_returns_echo_content_without_usage() -> None:
    result = await run(mock_model(Kind.NO_USAGE))
    assert result.message.content == "hello"
    assert result.usage is None


# --- failures ------------------------------------------------------------------------------------


async def test_timeout_raises_transient_timeout_after_the_attempt_timeout() -> None:
    started = time.monotonic()
    error = await failure(mock_model(Kind.TIMEOUT), timeout_s=0.05)
    assert error.category is ProviderErrorCategory.TRANSIENT_TIMEOUT
    assert 0.04 <= time.monotonic() - started < 1


async def test_connection_error_is_transient() -> None:
    error = await failure(mock_model(Kind.CONNECTION_ERROR))
    assert error.category is ProviderErrorCategory.TRANSIENT
    assert error.status_code is None
    assert "Connection" in error.error_class


async def test_transient_always_fails_retryably() -> None:
    model = mock_model(Kind.TRANSIENT)
    executor = MockModelExecutor()
    provider_request = request()
    for _ in range(3):
        with pytest.raises(ProviderError) as info:
            await executor.execute(model, provider_request, 5)
        assert info.value.category is ProviderErrorCategory.TRANSIENT
        assert info.value.retryable


async def test_rate_limited_carries_429_and_retry_after() -> None:
    error = await failure(mock_model(Kind.RATE_LIMITED, retry_after_s=1.5))
    assert error.category is ProviderErrorCategory.TRANSIENT
    assert error.status_code == 429
    assert error.retry_after_s == 1.5


async def test_error_is_permanent() -> None:
    error = await failure(mock_model(Kind.ERROR))
    assert error.category is ProviderErrorCategory.PERMANENT
    assert not error.retryable


async def test_malformed_is_permanent_and_marked_malformed() -> None:
    error = await failure(mock_model(Kind.MALFORMED))
    assert error.category is ProviderErrorCategory.PERMANENT
    assert error.error_class == MALFORMED_RESPONSE_ERROR_CLASS


# --- latency -------------------------------------------------------------------------------------


async def test_latency_simulates_a_slow_response() -> None:
    started = time.monotonic()
    result = await run(mock_model(latency_ms=60))
    assert time.monotonic() - started >= 0.05
    assert result.attempt_latency_ms >= 50


async def test_latency_longer_than_the_timeout_times_out() -> None:
    started = time.monotonic()
    error = await failure(mock_model(latency_ms=500), timeout_s=0.05)
    assert error.category is ProviderErrorCategory.TRANSIENT_TIMEOUT
    assert time.monotonic() - started < 0.4


# --- transient_then_success (research R11; analysis finding M2) ----------------------------------

FLAKY = mock_model(Kind.TRANSIENT_THEN_SUCCESS)


async def attempt(executor: MockModelExecutor, provider_request: ProviderRequest) -> str:
    try:
        result = await executor.execute(FLAKY, provider_request, 5)
    except ProviderError as error:
        assert error.category is ProviderErrorCategory.TRANSIENT
        return "failed"
    assert result.message.content == "hello"
    return "succeeded"


async def test_first_attempt_fails_and_the_retry_of_the_same_request_succeeds() -> None:
    executor = MockModelExecutor()
    provider_request = request()
    assert await attempt(executor, provider_request) == "failed"
    assert await attempt(executor, provider_request) == "succeeded"


async def test_identical_requests_have_independent_state() -> None:
    executor = MockModelExecutor()
    first, twin = request(), request()
    assert first == twin  # equal values, different objects
    assert await attempt(executor, first) == "failed"
    assert await attempt(executor, twin) == "failed"
    assert await attempt(executor, first) == "succeeded"
    assert await attempt(executor, twin) == "succeeded"


async def test_concurrent_requests_do_not_interfere() -> None:
    executor = MockModelExecutor()
    requests = [request() for _ in range(5)]
    first = await asyncio.gather(*(attempt(executor, r) for r in requests))
    second = await asyncio.gather(*(attempt(executor, r) for r in requests))
    assert first == ["failed"] * 5
    assert second == ["succeeded"] * 5


async def test_reuse_after_success_starts_a_new_lifecycle() -> None:
    executor = MockModelExecutor()
    provider_request = request()
    outcomes = [await attempt(executor, provider_request) for _ in range(4)]
    assert outcomes == ["failed", "succeeded", "failed", "succeeded"]
    assert executor.tracked_requests == 0


async def test_state_is_released_when_the_request_object_is_dropped() -> None:
    executor = MockModelExecutor()
    provider_request: ProviderRequest | None = request()
    assert provider_request is not None
    assert await attempt(executor, provider_request) == "failed"  # a terminal failure
    assert executor.tracked_requests == 1
    provider_request = None
    gc.collect()
    assert executor.tracked_requests == 0


# --- CompositeExecutor dispatch (T052; spec NFR-014) ---------------------------------------------


class RecordingExecutor:
    def __init__(self, name: str) -> None:
        self.name = name
        self.calls: list[str] = []

    async def execute(
        self, model: ModelDefinition, provider_request: ProviderRequest, timeout_s: float
    ) -> ExecutionResult:
        self.calls.append(model.model_id)
        raise ProviderError(ProviderErrorCategory.PERMANENT, self.name)


def model_for(provider: Provider) -> ModelDefinition:
    prefix = {Provider.VLLM: "hosted_vllm"}.get(provider, provider.value)
    return ModelDefinition(
        model_id=f"m-{provider.value}",
        provider=provider,
        provider_model=f"{prefix}/some-model",
        capabilities=frozenset({Capability.CHAT}),
        context_window=8192,
        input_price_per_mtok=Decimal("0"),
        output_price_per_mtok=Decimal("0"),
        available=True,
        availability_reason=AvailabilityReason.ENABLED,
        priorities={Classification.SIMPLE: 1},
        allowed_policies=frozenset({"general"}),
        timeout_s=30.0,
    )


@pytest.mark.parametrize("provider", list(Provider))
async def test_composite_dispatches_by_provider(provider: Provider) -> None:
    mock, litellm = RecordingExecutor("mock"), RecordingExecutor("litellm")
    composite = CompositeExecutor(mock=mock, litellm=litellm)
    with pytest.raises(ProviderError) as info:
        await composite.execute(model_for(provider), request(), 5)
    expected = "mock" if provider is Provider.MOCK else "litellm"
    assert info.value.error_class == expected
    assert (mock.calls, litellm.calls) == (
        ([f"m-{provider.value}"], []) if expected == "mock" else ([], [f"m-{provider.value}"])
    )


def test_every_non_mock_provider_is_covered() -> None:
    # A new Provider value must be dispatched to LiteLLM, never silently to the mock executor.
    assert {p for p in Provider if p is not Provider.MOCK} >= {Provider.GROQ, Provider.OPENROUTER}
