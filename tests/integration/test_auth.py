"""API key authentication end to end (T055; US2 scenarios 1–6, spec FR-002, research R21)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from intelliroute.api.schemas.chat import ChatCompletionRequest
from tests.conftest import TEST_API_KEYS, AppFactory, LogCapture
from tests.support.assertions import assert_no_sensitive_output, key_markers
from tests.support.gateway import spy_executor

VALID = TEST_API_KEYS["client-general"]
PROMPT_MARKER = "auth-prompt-marker-5b1e"
BODY = {"model": "auto", "messages": [{"role": "user", "content": f"hello {PROMPT_MARKER}"}]}
UNKNOWN_KEY = "irtest_unknown_000000000000000000000000"


@pytest.fixture
async def app(app_factory: AppFactory) -> FastAPI:
    return await app_factory()


@pytest.fixture
async def http(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


def auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def body_without_request_id(response: httpx.Response) -> dict[str, Any]:
    error = dict(response.json()["error"])
    assert error.pop("request_id").startswith("req_")
    return error


@pytest.mark.parametrize(
    "headers",
    [
        {},
        auth(UNKNOWN_KEY),
        auth(TEST_API_KEYS["client-disabled"]),
        auth("too-short-key"),
    ],
    ids=["missing", "unknown", "disabled", "too-short"],
)
async def test_rejected_keys_get_identical_401_bodies(
    http: httpx.AsyncClient, app: FastAPI, headers: dict[str, str]
) -> None:
    spy = spy_executor(app)
    response = await http.post("/v1/chat/completions", json=BODY, headers=headers)
    assert response.status_code == 401
    assert body_without_request_id(response) == {
        "message": "Invalid or missing API key",
        "type": "authentication_error",
        "code": "invalid_api_key",
        "param": None,
    }
    assert response.headers["x-intelliroute-request-id"].startswith("req_")
    assert spy.calls == []


async def test_valid_key_is_authenticated(http: httpx.AsyncClient) -> None:
    response = await http.post("/v1/chat/completions", json=BODY, headers=auth(VALID))
    assert response.status_code == 200


@pytest.mark.parametrize("scheme", ["bearer", "BEARER", "BeArEr"])
async def test_bearer_scheme_is_case_insensitive(http: httpx.AsyncClient, scheme: str) -> None:
    response = await http.post(
        "/v1/chat/completions", json=BODY, headers={"Authorization": f"{scheme} {VALID}"}
    )
    assert response.status_code == 200


@pytest.mark.parametrize(
    "value",
    [
        f"Basic {VALID}",
        "Bearer",
        "Bearer ",
        f"Bearer  {VALID}",
        f"Bearer {VALID} extra",
        f"Bearer\t{VALID}",
        VALID,
    ],
    ids=["basic", "no-key", "empty-key", "two-spaces", "whitespace-in-key", "tab", "no-scheme"],
)
async def test_malformed_authorization_headers_get_401(http: httpx.AsyncClient, value: str) -> None:
    response = await http.post("/v1/chat/completions", json=BODY, headers={"Authorization": value})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_api_key"


# --- authentication before JSON parsing (research R21) -------------------------------------------


@pytest.fixture
def parse_spy(monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    calls: list[bytes] = []
    original = ChatCompletionRequest.model_validate_json

    def spy(data: Any, *args: Any, **kwargs: Any) -> ChatCompletionRequest:
        calls.append(data)
        return original(data, *args, **kwargs)

    monkeypatch.setattr(ChatCompletionRequest, "model_validate_json", spy)
    return calls


@pytest.mark.parametrize("headers", [{}, auth(UNKNOWN_KEY)], ids=["missing", "invalid"])
async def test_bad_key_with_malformed_json_is_401_and_body_is_never_parsed(
    http: httpx.AsyncClient, parse_spy: list[bytes], headers: dict[str, str]
) -> None:
    response = await http.post(
        "/v1/chat/completions",
        content=b'{"model": "auto",',
        headers={"Content-Type": "application/json", **headers},
    )
    assert response.status_code == 401
    assert parse_spy == []


async def test_valid_key_with_malformed_json_is_400(
    http: httpx.AsyncClient, parse_spy: list[bytes]
) -> None:
    response = await http.post(
        "/v1/chat/completions",
        content=b'{"model": "auto",',
        headers={"Content-Type": "application/json", **auth(VALID)},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"
    assert len(parse_spy) == 1


@pytest.mark.parametrize("headers", [{}, auth(VALID)], ids=["no-key", "valid-key"])
async def test_oversized_body_is_413_whatever_the_key(
    app_factory: AppFactory, headers: dict[str, str]
) -> None:
    app = await app_factory(max_request_bytes=1000)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
        response = await http.post(
            "/v1/chat/completions",
            content=b"x" * 2000,
            headers={"Content-Type": "application/json", **headers},
        )
    assert response.status_code == 413


async def test_endpoints_requiring_authentication(http: httpx.AsyncClient) -> None:
    assert (await http.get("/v1/models")).status_code == 401
    assert (await http.post("/v1/chat/completions", json=BODY)).status_code == 401
    assert (await http.get("/health")).status_code == 200
    assert (await http.get("/v1/models", headers=auth(VALID))).status_code == 200


async def test_rejections_log_auth_rejected_without_secrets_or_records(
    http: httpx.AsyncClient, log_capture: LogCapture
) -> None:
    for headers in ({}, auth(UNKNOWN_KEY), auth(TEST_API_KEYS["client-disabled"])):
        await http.post("/v1/chat/completions", json=BODY, headers=headers)
    rejected = log_capture.find("auth_rejected")
    assert len(rejected) == 3
    assert log_capture.find("routing_decision") == []
    assert all("client_id" not in event for event in rejected)
    assert_no_sensitive_output(
        log_capture.lines,
        [*key_markers(UNKNOWN_KEY, TEST_API_KEYS["client-disabled"], VALID), PROMPT_MARKER],
    )
