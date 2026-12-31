"""Chat completions end to end (T065; US1 1–4, quickstart S3–S7, US3 over HTTP, FR-008)."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI

from intelliroute.domain.models import ModelDefinition
from intelliroute.domain.ports import ProviderRequest
from intelliroute.domain.routing_types import AssistantMessage, ExecutionResult, TokenUsage
from tests.conftest import AppFactory
from tests.support.gateway import CHAT, auth, chat, http_client, spy_executor


@pytest.fixture
async def app(app_factory: AppFactory) -> FastAPI:
    return await app_factory()


async def post(app: FastAPI, body: dict[str, Any], client: str = "client-general") -> Any:
    async with http_client(app) as http:
        return await http.post(CHAT, json=body, headers=auth(client))


async def test_us1_auto_routing_returns_an_openai_compatible_completion(app: FastAPI) -> None:
    response = await post(app, chat("Capital of France?"))
    assert response.status_code == 200
    body = response.json()
    assert body["object"] == "chat.completion"
    assert isinstance(body["created"], int)
    assert body["model"] == "mock-general"
    (choice,) = body["choices"]
    assert choice["index"] == 0
    assert choice["message"] == {"role": "assistant", "content": "Capital of France?"}
    assert choice["finish_reason"] == "stop"
    # US1 scenario 3: usage reported by the provider
    assert body["usage"] == {"prompt_tokens": 9, "completion_tokens": 5, "total_tokens": 14}


async def test_us1_routing_metadata_in_body_and_headers(app: FastAPI) -> None:
    response = await post(app, chat())
    meta = response.json()["intelliroute"]
    request_id = response.headers["x-intelliroute-request-id"]
    assert meta["request_id"] == request_id
    assert meta["selected_model"] == "mock-general"
    assert meta["provider"] == "mock"
    assert meta["classification"] == "simple"
    assert meta["deciding_factor"] == "priority"
    assert meta["routing_reason"].startswith("Classified as simple (default)")
    assert meta["attempts"] == 1
    assert meta["estimated_cost_usd"] == "0.000000"
    assert meta["latency_ms"] >= meta["provider_latency_ms"] >= 0
    assert response.headers["x-intelliroute-model"] == "mock-general"
    assert response.headers["x-intelliroute-provider"] == "mock"
    assert response.headers["x-intelliroute-classification"] == "simple"


async def test_response_id_falls_back_to_the_request_id(app: FastAPI) -> None:
    response = await post(app, chat())
    request_id = response.headers["x-intelliroute-request-id"]
    assert response.json()["id"] == "chatcmpl-" + request_id[4:]


async def test_us1_explicit_model(app: FastAPI) -> None:
    response = await post(app, chat(model="mock-fixed"))
    body = response.json()
    assert response.status_code == 200
    assert body["model"] == "mock-fixed"
    assert body["choices"][0]["message"]["content"] == "This is a fixed mock response."
    assert body["intelliroute"]["deciding_factor"] == "explicit_request"
    assert "explicit_request" in body["intelliroute"]["routing_reason"]


async def test_s4_structured_extraction(app: FastAPI) -> None:
    body = (
        await post(app, chat("List three capitals.", response_format={"type": "json_object"}))
    ).json()
    assert body["intelliroute"]["classification"] == "structured_extraction"
    assert "structured_output" in body["intelliroute"]["required_capabilities"]


async def test_s5_complex_reasoning(app: FastAPI) -> None:
    body = (await post(app, chat("Analyze step by step the trade-offs of caching."))).json()
    assert body["intelliroute"]["classification"] == "complex_reasoning"
    assert body["model"] == "mock-reasoner"
    assert "advanced_reasoning" in body["intelliroute"]["required_capabilities"]


async def test_s6_determinism_over_20_calls(app: FastAPI) -> None:
    seen = set()
    for _ in range(20):
        meta = (await post(app, chat())).json()["intelliroute"]
        seen.add((meta["selected_model"], meta["routing_reason"]))
    assert len(seen) == 1


async def test_us3_tie_breaks_are_visible_over_http(app: FastAPI) -> None:
    body = (await post(app, chat("hello"), client="client-internal")).json()
    assert body["model"] == "mock-beta"
    assert body["intelliroute"]["deciding_factor"] == "cost_tiebreak"


async def test_tool_definitions_route_to_tool_calling_models_and_tool_calls_pass_through(
    app: FastAPI,
) -> None:
    tool_call = {
        "id": "call_9",
        "type": "function",
        "function": {"name": "get_weather", "arguments": '{"city":"Paris"}'},
    }
    spy = spy_executor(app)

    async def tool_calling(
        model: ModelDefinition, request: ProviderRequest, timeout_s: float
    ) -> ExecutionResult:
        spy.calls.append((model, request))
        return ExecutionResult(
            message=AssistantMessage(content=None, tool_calls=(tool_call,)),
            finish_reason="tool_calls",
            usage=TokenUsage(10, 5, 15),
            attempt_latency_ms=1.0,
        )

    app.state.executor.execute = tool_calling
    tools = [
        {"type": "function", "function": {"name": "get_weather", "parameters": {"type": "object"}}}
    ]
    body = (
        await post(app, chat("Weather in Paris?", tools=tools), client="client-internal")
    ).json()
    assert "tool_calling" in body["intelliroute"]["required_capabilities"]
    ((model, request),) = spy.calls
    assert "tool_calling" in {c.value for c in model.capabilities}
    assert request.params["tools"] == tools
    message = body["choices"][0]["message"]
    assert message == {"role": "assistant", "content": None, "tool_calls": [tool_call]}
    assert body["choices"][0]["finish_reason"] == "tool_calls"


async def test_images_route_only_to_vision_models(app_factory: AppFactory) -> None:
    app = await app_factory(max_images=1)
    image = {"type": "image_url", "image_url": {"url": "https://example.invalid/cat.png"}}
    payload = {
        "model": "auto",
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "What is this?"}, image]}
        ],
    }
    spy = spy_executor(app)
    body = (await post(app, payload)).json()
    assert "vision" in body["intelliroute"]["required_capabilities"]
    ((model, request),) = spy.calls
    assert "vision" in {c.value for c in model.capabilities}
    assert request.messages[0]["content"][1] == image


async def test_unknown_fields_are_ignored_and_not_forwarded(app: FastAPI) -> None:
    spy = spy_executor(app)
    response = await post(
        app, chat(temperature=0.2, logprobs=True, intelliroute={"spoof": "x"}, foo="bar")
    )
    assert response.status_code == 200
    ((_, request),) = spy.calls
    assert request.params == {"temperature": 0.2}
    assert response.json()["intelliroute"]["request_id"].startswith("req_")
