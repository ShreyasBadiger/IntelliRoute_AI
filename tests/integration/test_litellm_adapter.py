"""The real LiteLLMExecutor, run offline through LiteLLM `mock_response=` (T048; R1, R13, R24)."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import litellm
import pytest

from intelliroute.domain.errors import MALFORMED_RESPONSE_ERROR_CLASS, ProviderError
from intelliroute.domain.models import ExecutionTarget, ModelDefinition
from intelliroute.domain.ports import ProviderRequest
from intelliroute.domain.types import (
    AvailabilityReason,
    BillingTier,
    Capability,
    Classification,
    Provider,
    ProviderErrorCategory,
)
from intelliroute.infrastructure.llm.litellm_executor import LiteLLMExecutor, harden_litellm

PROMPT_MARKER = "prompt-marker-7f3a"
USER_MARKER = "end-user-marker-91c2"
FAKE_KEY = "test-value-not-a-real-provider-key"

Spy = Callable[..., Awaitable[Any]]


def model(
    provider: Provider = Provider.OPENAI,
    provider_model: str = "openai/gpt-4o-mini",
    api_key_env: str | None = "OPENAI_API_KEY",
    api_base: str | None = None,
) -> ModelDefinition:
    return ModelDefinition(
        model_id=f"test-{provider.value}",
        provider=provider,
        provider_model=provider_model,
        capabilities=frozenset({Capability.CHAT}),
        context_window=8192,
        input_price_per_mtok=Decimal("0"),
        output_price_per_mtok=Decimal("0"),
        available=True,
        availability_reason=AvailabilityReason.ENABLED,
        priorities={Classification.SIMPLE: 1},
        allowed_policies=frozenset({"general"}),
        timeout_s=30.0,
        billing=BillingTier.FREE
        if provider in (Provider.GROQ, Provider.OPENROUTER)
        else BillingTier.PAID,
        execution=ExecutionTarget(api_key_env=api_key_env, api_base=api_base),
    )


def provider_request(**params: Any) -> ProviderRequest:
    return ProviderRequest(
        messages=({"role": "user", "content": f"Say hi {PROMPT_MARKER}"},),
        params={"mock_response": "Hi there", **params},
        user=USER_MARKER,
    )


class SpyCompletion:
    """Records the kwargs, then calls the real `litellm.acompletion` (offline: mock_response)."""

    def __init__(self, result: Any = None, error: BaseException | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.result = result
        self.error = error

    async def __call__(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        if self.result is not None:
            return self.result
        return await litellm.acompletion(**kwargs)


@pytest.fixture
def openai_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", FAKE_KEY)


async def test_request_mapping_and_response_normalization(openai_key: None) -> None:
    spy = SpyCompletion()
    result = await LiteLLMExecutor(completion=spy).execute(
        model(), provider_request(temperature=0.2, max_tokens=16), 7.5
    )

    (kwargs,) = spy.calls
    assert kwargs["model"] == "openai/gpt-4o-mini"
    assert kwargs["messages"] == [{"role": "user", "content": f"Say hi {PROMPT_MARKER}"}]
    assert kwargs["temperature"] == 0.2
    assert kwargs["max_tokens"] == 16
    assert kwargs["user"] == USER_MARKER
    assert kwargs["timeout"] == 7.5
    assert kwargs["num_retries"] == 0
    assert kwargs["max_retries"] == 0
    assert kwargs["api_key"] == FAKE_KEY
    assert kwargs["api_base"] is None

    assert result.message.role == "assistant"
    assert result.message.content == "Hi there"
    assert result.finish_reason == "stop"
    assert result.usage is not None
    assert result.usage.total_tokens == result.usage.prompt_tokens + result.usage.completion_tokens
    assert result.attempt_latency_ms >= 0
    assert result.provider_response_id


async def test_request_params_cannot_override_gateway_controlled_arguments(
    openai_key: None,
) -> None:
    spy = SpyCompletion()
    await LiteLLMExecutor(completion=spy).execute(
        model(), provider_request(num_retries=5, timeout=999, model="openai/other"), 3.0
    )
    (kwargs,) = spy.calls
    assert (kwargs["num_retries"], kwargs["max_retries"], kwargs["timeout"]) == (0, 0, 3.0)
    assert kwargs["model"] == "openai/gpt-4o-mini"


async def test_user_is_omitted_when_not_set(openai_key: None) -> None:
    spy = SpyCompletion()
    request = ProviderRequest(
        messages=({"role": "user", "content": "hi"},), params={"mock_response": "ok"}
    )
    await LiteLLMExecutor(completion=spy).execute(model(), request, 5)
    assert "user" not in spy.calls[0]


async def test_tool_calls_and_null_content_pass_through_unchanged(openai_key: None) -> None:
    tool_call = {
        "id": "call_1",
        "type": "function",
        "function": {"name": "get_weather", "arguments": '{"city": "Paris"}'},
    }
    response = litellm.ModelResponse(
        id="resp-1",
        choices=[
            litellm.Choices(
                finish_reason="tool_calls",
                message=litellm.Message(content=None, role="assistant", tool_calls=[tool_call]),
            )
        ],
    )
    result = await LiteLLMExecutor(completion=SpyCompletion(result=response)).execute(
        model(), provider_request(), 5
    )
    assert result.message.content is None
    assert result.finish_reason == "tool_calls"
    assert result.message.tool_calls is not None
    (call,) = result.message.tool_calls
    assert call["id"] == "call_1"
    assert call["type"] == "function"
    assert call["function"]["name"] == "get_weather"
    assert call["function"]["arguments"] == '{"city": "Paris"}'
    assert result.provider_response_id == "resp-1"


@pytest.mark.parametrize(
    ("provider", "provider_model", "env"),
    [
        (Provider.GROQ, "groq/llama-3.1-8b-instant", "GROQ_API_KEY"),
        (
            Provider.OPENROUTER,
            "openrouter/meta-llama/llama-3.3-70b-instruct:free",
            "OPENROUTER_API_KEY",
        ),
    ],
)
async def test_free_tier_providers_use_the_same_path(
    monkeypatch: pytest.MonkeyPatch, provider: Provider, provider_model: str, env: str
) -> None:
    monkeypatch.setenv(env, FAKE_KEY)
    spy = SpyCompletion()
    result = await LiteLLMExecutor(completion=spy).execute(
        model(provider, provider_model, env), provider_request(), 5
    )
    (kwargs,) = spy.calls
    assert kwargs["model"] == provider_model
    assert kwargs["api_key"] == FAKE_KEY
    assert kwargs["api_base"] is None
    assert (kwargs["num_retries"], kwargs["max_retries"]) == (0, 0)
    assert result.message.content == "Hi there"


async def test_vllm_uses_the_configured_api_base(monkeypatch: pytest.MonkeyPatch) -> None:
    spy = SpyCompletion()
    vllm = model(Provider.VLLM, "hosted_vllm/llama", None, "http://vllm.internal:8000/v1")
    await LiteLLMExecutor(completion=spy).execute(vllm, provider_request(), 5)
    assert spy.calls[0]["api_base"] == "http://vllm.internal:8000/v1"
    assert spy.calls[0]["api_key"] is None


async def test_api_key_is_read_at_call_time(monkeypatch: pytest.MonkeyPatch) -> None:
    executor = LiteLLMExecutor(completion=(spy := SpyCompletion()))
    monkeypatch.setenv("OPENAI_API_KEY", "first-value")
    await executor.execute(model(), provider_request(), 5)
    monkeypatch.setenv("OPENAI_API_KEY", "second-value")
    await executor.execute(model(), provider_request(), 5)
    assert [c["api_key"] for c in spy.calls] == ["first-value", "second-value"]


async def test_missing_credential_fails_without_calling_the_provider() -> None:
    spy = SpyCompletion()
    with pytest.raises(ProviderError) as info:
        await LiteLLMExecutor(completion=spy).execute(model(), provider_request(), 5)
    assert info.value.category is ProviderErrorCategory.PERMANENT
    assert "OPENAI_API_KEY" not in str(info.value)
    assert spy.calls == []


async def test_provider_exceptions_are_mapped(openai_key: None) -> None:
    import httpx

    rate_limited = litellm.RateLimitError(
        "slow down",
        "openai",
        "gpt-4o-mini",
        response=httpx.Response(
            429,
            headers={"Retry-After": "2"},
            request=httpx.Request("POST", "https://example.invalid"),
        ),
    )
    with pytest.raises(ProviderError) as info:
        await LiteLLMExecutor(completion=SpyCompletion(error=rate_limited)).execute(
            model(), provider_request(), 5
        )
    assert (info.value.category, info.value.status_code, info.value.retry_after_s) == (
        ProviderErrorCategory.TRANSIENT,
        429,
        2.0,
    )


async def test_litellm_mock_exception_is_mapped(openai_key: None) -> None:
    error = litellm.AuthenticationError("bad key", "openai", "gpt-4o-mini")
    with pytest.raises(ProviderError) as info:
        await LiteLLMExecutor(completion=SpyCompletion()).execute(
            model(), provider_request(mock_response=error), 5
        )
    assert info.value.category is ProviderErrorCategory.PERMANENT


@pytest.mark.parametrize(
    "malformed",
    [
        SimpleNamespace(id="x", choices=[], usage=None),
        SimpleNamespace(
            id="x", choices=[SimpleNamespace(message=None, finish_reason="stop")], usage=None
        ),
    ],
)
async def test_malformed_responses_are_permanent(openai_key: None, malformed: Any) -> None:
    with pytest.raises(ProviderError) as info:
        await LiteLLMExecutor(completion=SpyCompletion(result=malformed)).execute(
            model(), provider_request(), 5
        )
    assert info.value.category is ProviderErrorCategory.PERMANENT
    assert info.value.error_class == MALFORMED_RESPONSE_ERROR_CLASS


async def test_missing_usage_is_none(openai_key: None) -> None:
    response = SimpleNamespace(
        id="x",
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(role="assistant", content="ok", tool_calls=None),
                finish_reason="stop",
            )
        ],
        usage=None,
    )
    result = await LiteLLMExecutor(completion=SpyCompletion(result=response)).execute(
        model(), provider_request(), 5
    )
    assert result.usage is None
    assert result.message.content == "ok"


async def test_content_and_user_are_never_logged(
    openai_key: None, caplog: pytest.LogCaptureFixture
) -> None:
    harden_litellm()
    with caplog.at_level(logging.DEBUG):
        await LiteLLMExecutor(completion=SpyCompletion()).execute(model(), provider_request(), 5)
        with pytest.raises(ProviderError):
            await LiteLLMExecutor(
                completion=SpyCompletion(
                    error=litellm.BadRequestError(PROMPT_MARKER, "m", "openai")
                )
            ).execute(model(), provider_request(), 5)
    for record in caplog.records:
        text = record.getMessage()
        assert PROMPT_MARKER not in text
        assert USER_MARKER not in text
        assert FAKE_KEY not in text


def test_harden_litellm(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(litellm, "suppress_debug_info", False)
    monkeypatch.setattr(litellm, "success_callback", ["langfuse"])
    monkeypatch.setattr(litellm, "failure_callback", ["langfuse"])
    harden_litellm()
    assert litellm.suppress_debug_info is True
    assert litellm.success_callback == []
    assert litellm.failure_callback == []
    assert logging.getLogger("LiteLLM").level == logging.WARNING
