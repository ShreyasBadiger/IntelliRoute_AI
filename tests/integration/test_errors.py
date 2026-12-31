"""Every FR-009.2 failure through HTTP (T062; US5, spec FR-001.8, FR-001.9, FR-009, SC-007)."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from tests.conftest import AppFactory, LogCapture
from tests.support.assertions import assert_no_sensitive_output
from tests.support.gateway import CHAT, auth, chat, http_client, spy_executor

PROMPT_MARKER = "prompt-marker-errors-77aa"
USER_MARKER = "privacy-marker-123"
FAST = {"retry_backoff_base_s": 0.01}


async def post(
    app: FastAPI, body: dict[str, Any] | bytes, client: str = "client-general", **headers: str
) -> httpx.Response:
    async with http_client(app) as http:
        if isinstance(body, bytes):
            return await http.post(
                CHAT,
                content=body,
                headers={"Content-Type": "application/json", **auth(client), **headers},
            )
        return await http.post(CHAT, json=body, headers={**auth(client), **headers})


def error(response: httpx.Response, status: int, code: str) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body = response.json()["error"]
    assert body["code"] == code
    assert body["request_id"] == response.headers["x-intelliroute-request-id"]
    assert set(body) == {"message", "type", "code", "param", "request_id"}
    for marker in (PROMPT_MARKER, USER_MARKER):
        assert marker not in response.text
    return dict(body)


def private_chat(model: str = "auto", **extra: Any) -> dict[str, Any]:
    return chat(f"hello {PROMPT_MARKER}", model=model, user=USER_MARKER, **extra)


# --- step 0 and routing failures ------------------------------------------------------------------


async def test_empty_registry_is_503_no_available_models(app_factory: AppFactory) -> None:
    app = await app_factory(models="models.empty.yaml")
    body = error(await post(app, private_chat()), 503, "no_available_models")
    assert body["type"] == "no_available_models"


async def test_all_unavailable_registry_is_503_no_available_models(
    app_factory: AppFactory, tmp_path: Any
) -> None:
    # The only model needs OPENAI_API_KEY, which tests never set: optional, so unavailable.
    models = tmp_path / "models.yaml"
    models.write_text(
        "version: 1\n"
        "policies: [general, internal-only, sensitive-data, text-only, unassigned, free-dev]\n"
        "models:\n"
        "  - id: only-openai\n    provider: openai\n    provider_model: openai/gpt-x\n"
        "    capabilities: [chat]\n    context_window: 8192\n"
        "    pricing: { input_per_mtok: '1', output_per_mtok: '1' }\n"
        "    priorities: { simple: 1 }\n    allowed_policies: [general]\n"
        "    api_key_env: OPENAI_API_KEY\n",
        encoding="utf-8",
    )
    app = await app_factory(models=models)
    error(await post(app, private_chat()), 503, "no_available_models")


async def test_unknown_and_restricted_models_get_identical_404s(app_factory: AppFactory) -> None:
    app = await app_factory()
    unknown = error(await post(app, private_chat(model="mock-secret-x")), 404, "model_not_found")
    restricted = error(await post(app, private_chat(model="mock-alpha")), 404, "model_not_found")
    for body in (unknown, restricted):
        body.pop("request_id")
    assert unknown["message"].replace("mock-secret-x", "<id>") == restricted["message"].replace(
        "mock-alpha", "<id>"
    )
    assert {k: v for k, v in unknown.items() if k != "message"} == {
        k: v for k, v in restricted.items() if k != "message"
    }
    assert unknown["param"] == "model"


async def test_capability_only_on_a_restricted_model_is_422_without_naming_it(
    app_factory: AppFactory,
) -> None:
    app = await app_factory()
    # text-only can reach only mock-text (no tool_calling); tool-capable models are restricted.
    tools = [{"type": "function", "function": {"name": "f"}}]
    body = error(
        await post(app, private_chat(tools=tools), client="client-text-only"),
        422,
        "unsupported_capability",
    )
    assert body["message"] == "No authorized model supports required capabilities: tool_calling"
    for restricted in ("mock-alpha", "mock-beta", "mock-general"):
        assert restricted not in body["message"]


async def test_authorized_capable_but_unavailable_is_503_no_eligible_model(
    app_factory: AppFactory,
) -> None:
    app = await app_factory()
    body = error(await post(app, private_chat(model="mock-disabled")), 503, "no_eligible_model")
    assert body["message"] == "No eligible model: unavailable=1"


async def test_context_window_exceeded_everywhere_is_503(app_factory: AppFactory) -> None:
    app = await app_factory()
    body = error(await post(app, private_chat(max_tokens=10_000_000)), 503, "no_eligible_model")
    assert "context_window_exceeded" in body["message"]


async def test_client_with_no_authorized_models(app_factory: AppFactory) -> None:
    app = await app_factory()
    spy = spy_executor(app)
    auto = error(
        await post(app, private_chat(), client="client-unassigned"), 403, "no_eligible_model"
    )
    assert "mock" not in auto["message"]
    explicit = error(
        await post(app, private_chat(model="mock-general"), client="client-unassigned"),
        404,
        "model_not_found",
    )
    unknown = error(
        await post(app, private_chat(model="mock-nowhere"), client="client-unassigned"),
        404,
        "model_not_found",
    )
    explicit.pop("request_id")
    unknown.pop("request_id")
    explicit["message"] = explicit["message"].replace("mock-general", "<id>")
    unknown["message"] = unknown["message"].replace("mock-nowhere", "<id>")
    assert explicit == unknown
    assert spy.calls == []


# --- provider failures and retries ----------------------------------------------------------------


async def test_timeout_is_504_after_all_attempts(
    app_factory: AppFactory, log_capture: LogCapture
) -> None:
    app = await app_factory(**FAST)
    error(await post(app, private_chat(model="mock-timeout")), 504, "provider_timeout")
    (record,) = log_capture.find("routing_decision")
    assert record["attempts"] == 3


@pytest.mark.parametrize("model", ["mock-unstable", "mock-unreachable"])
async def test_retryable_failures_end_in_502_after_retries(
    app_factory: AppFactory, log_capture: LogCapture, model: str
) -> None:
    app = await app_factory(**FAST)
    error(await post(app, private_chat(model=model)), 502, "provider_error")
    assert log_capture.find("routing_decision")[0]["attempts"] == 3


async def test_retry_after_beyond_the_deadline_is_502_with_one_attempt(
    app_factory: AppFactory, log_capture: LogCapture
) -> None:
    app = await app_factory(total_deadline_s=0.5)
    error(await post(app, private_chat(model="mock-ratelimited")), 502, "provider_error")
    assert log_capture.find("routing_decision")[0]["attempts"] == 1


async def test_slow_model_with_short_timeout_is_504(app_factory: AppFactory) -> None:
    app = await app_factory(**FAST)
    error(await post(app, private_chat(model="mock-slow")), 504, "provider_timeout")


async def test_flaky_model_succeeds_on_the_second_attempt(app_factory: AppFactory) -> None:
    app = await app_factory(**FAST)
    response = await post(app, private_chat(model="mock-flaky"))
    assert response.status_code == 200
    assert response.json()["intelliroute"]["attempts"] == 2


async def test_permanent_error_is_502_without_retry(
    app_factory: AppFactory, log_capture: LogCapture
) -> None:
    app = await app_factory()
    error(await post(app, private_chat(model="mock-error")), 502, "provider_error")
    assert log_capture.find("routing_decision")[0]["attempts"] == 1


async def test_malformed_and_no_usage(app_factory: AppFactory) -> None:
    app = await app_factory()
    error(await post(app, private_chat(model="mock-malformed")), 502, "provider_error")
    response = await post(app, private_chat(model="mock-nousage"))
    assert response.status_code == 200
    assert response.json()["usage"] is None


# --- invalid requests -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("payload", "param"),
    [
        (private_chat(stream=True), "stream"),
        (private_chat(n=2), "n"),
        ({"model": "auto", "messages": []}, "messages"),
        (
            {"model": "auto", "messages": [{"role": "wizard", "content": PROMPT_MARKER}]},
            "messages.0.role",
        ),
        ({"model": "auto", "messages": [{"role": "user", "content": "   "}]}, "messages"),
        ({"model": "auto", "messages": [{"role": "user", "content": "hi"}], "user": 12345}, "user"),
    ],
    ids=["stream", "n", "empty-messages", "invalid-role", "blank-user-text", "non-string-user"],
)
async def test_invalid_requests_are_400_with_param(
    app_factory: AppFactory, payload: dict[str, Any], param: str
) -> None:
    app = await app_factory()
    body = error(await post(app, payload), 400, "invalid_request")
    assert body["type"] == "invalid_request_error"
    assert body["param"] == param
    assert "12345" not in body["message"]


async def test_malformed_json_is_400_with_null_param(app_factory: AppFactory) -> None:
    app = await app_factory()
    body = error(
        await post(app, f'{{"model": "auto", "messages": "{PROMPT_MARKER}'.encode()),
        400,
        "invalid_request",
    )
    assert body["param"] is None


async def test_fastapi_parameter_validation_is_400_not_422(app_factory: AppFactory) -> None:
    app = await app_factory()

    async def probe(limit: int) -> dict[str, int]:
        return {"limit": limit}

    app.add_api_route("/test-only/probe", probe)
    async with http_client(app) as http:
        response = await http.get("/test-only/probe", params={"limit": PROMPT_MARKER})
    assert error(response, 400, "invalid_request")["param"] == "limit"


# --- request limits (FR-001.8) --------------------------------------------------------------------


async def test_oversized_body_is_413_for_declared_and_streamed_bodies(
    app_factory: AppFactory, log_capture: LogCapture
) -> None:
    app = await app_factory()
    big = (
        b'{"model": "auto", "messages": [{"role": "user", "content": "' + b"x" * 1_100_000 + b'"}]}'
    )

    async def stream() -> Any:
        for start in range(0, len(big), 65536):
            yield big[start : start + 65536]

    async with http_client(app) as http:
        declared = await http.post(
            CHAT,
            content=big,
            headers={"Content-Type": "application/json", **auth("client-general")},
        )
        streamed = await http.post(
            CHAT,
            content=stream(),
            headers={"Content-Type": "application/json", **auth("client-general")},
        )
    for response in (declared, streamed):
        error(response, 413, "payload_too_large")
    declared_rejection, streamed_rejection = log_capture.find("request_rejected")
    assert declared_rejection.get("client_id") is None  # rejected before authentication
    assert streamed_rejection["client_id"] == "client-general"  # counted after authentication
    # T088 (finding C1): only the authenticated, streamed request gets a record.
    (record,) = log_capture.find("routing_decision")
    assert record["request_id"] == streamed.headers["x-intelliroute-request-id"]
    assert record["status"] == "invalid_request"
    assert record["client_id"] == "client-general"
    assert record["requested_model"] == ""
    assert record["attempts"] == 0
    assert record["provider_execution_status"] == "not_executed"
    assert_no_sensitive_output(log_capture.lines, ["x" * 1000])


async def test_too_many_messages_is_400(app_factory: AppFactory) -> None:
    app = await app_factory()
    payload = {"model": "auto", "messages": [{"role": "user", "content": "x"}] * 257}
    assert error(await post(app, payload), 400, "invalid_request")["param"] == "messages"


IMAGE_MESSAGE = {
    "role": "user",
    "content": [
        {"type": "text", "text": "what is this?"},
        {"type": "image_url", "image_url": {"url": "https://example.invalid/a.png"}},
    ],
}


async def test_image_with_default_limit_is_400_pointing_at_the_part(
    app_factory: AppFactory,
) -> None:
    app = await app_factory()
    body = error(
        await post(app, {"model": "auto", "messages": [IMAGE_MESSAGE]}), 400, "invalid_request"
    )
    assert body["param"] == "messages.0.content.1"


async def test_image_with_raised_limit_routes_to_a_vision_model(app_factory: AppFactory) -> None:
    app = await app_factory(max_images=1)
    response = await post(app, {"model": "auto", "messages": [IMAGE_MESSAGE]})
    assert response.status_code == 200
    assert "vision" in response.json()["intelliroute"]["required_capabilities"]
    assert response.json()["model"] == "mock-general"


# --- unexpected errors (H1) ----------------------------------------------------------------------


async def test_unexpected_exception_after_authentication_is_a_sanitized_500(
    app_factory: AppFactory, log_capture: LogCapture
) -> None:
    app = await app_factory()

    class Broken:
        async def complete(self, *args: Any) -> Any:
            raise RuntimeError(f"internal detail {PROMPT_MARKER}")

    app.state.service = Broken()
    response = await post(app, private_chat())
    body = error(response, 500, "internal_error")
    assert "Traceback" not in response.text
    assert body["type"] == "internal_error"
    (record,) = log_capture.find("routing_decision")
    assert record["status"] == "internal_error"
    assert record["client_id"] == "client-general"
    assert record["requested_model"] == "auto"
    (failed,) = log_capture.find("request_failed")
    assert failed["error_class"] == "RuntimeError"
    assert failed["client_id"] == "client-general"  # M3: fails if require_client is sync def
    assert_no_sensitive_output(log_capture.lines, [PROMPT_MARKER, USER_MARKER])


async def test_unexpected_exception_before_authentication_has_no_record(
    app_factory: AppFactory, log_capture: LogCapture
) -> None:
    app = await app_factory()

    class BrokenStore:
        def authenticate(self, raw_key: str) -> Any:
            raise RuntimeError("key store failure")

    app.state.key_store = BrokenStore()
    error(await post(app, private_chat()), 500, "internal_error")
    assert log_capture.find("routing_decision") == []
    (failed,) = log_capture.find("request_failed")
    assert failed.get("client_id") is None


async def test_no_body_ever_echoes_prompt_or_user_markers(
    app_factory: AppFactory, log_capture: LogCapture
) -> None:
    app = await app_factory(**FAST)
    responses = [
        await post(app, private_chat(model=model))
        for model in ("mock-error", "mock-alpha", "mock-disabled", "mock-malformed")
    ]
    assert all(r.status_code >= 400 for r in responses)
    assert_no_sensitive_output(
        [r.text for r in responses] + [str(dict(r.headers)) for r in responses] + log_capture.lines,
        [PROMPT_MARKER, USER_MARKER],
    )


# --- framework 404/405 and docs switch (T090) -----------------------------------------------------


async def test_unknown_path_is_normalized_404_without_echoing_path(
    app_factory: AppFactory, log_capture: LogCapture
) -> None:
    app = await app_factory()
    async with http_client(app) as http:
        response = await http.get("/v1/nope")
    body = error(response, 404, "invalid_request")
    assert body["param"] is None
    assert "nope" not in body["message"]
    assert log_capture.find("routing_decision") == []


async def test_wrong_method_is_normalized_405_keeping_allow_header(
    app_factory: AppFactory, log_capture: LogCapture
) -> None:
    app = await app_factory()
    async with http_client(app) as http:
        response = await http.get(CHAT, headers=auth("client-general"))
    body = error(response, 405, "invalid_request")
    assert body["param"] is None
    assert "POST" in response.headers.get("allow", "")
    assert log_capture.find("routing_decision") == []


async def test_docs_endpoints_enabled_by_default_and_disabled_by_setting(
    app_factory: AppFactory, log_capture: LogCapture
) -> None:
    default_app = await app_factory()
    async with http_client(default_app) as http:
        assert (await http.get("/docs")).status_code == 200
        assert (await http.get("/openapi.json")).status_code == 200

    disabled_app = await app_factory(docs_enabled=False)
    async with http_client(disabled_app) as http:
        docs = await http.get("/docs")
        openapi = await http.get("/openapi.json")
    for response in (docs, openapi):
        body = error(response, 404, "invalid_request")
        assert body["param"] is None
    assert log_capture.find("routing_decision") == []
