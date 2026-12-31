"""Request middleware behavior (T026; research R20, R21; spec FR-001.8, FR-007.5)."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx
import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from intelliroute.api.middleware import (
    STATE_CLIENT,
    STATE_REQUESTED_MODEL,
    STATE_ROUTING_RECORD,
    RequestContextMiddleware,
    new_request_id,
)
from intelliroute.domain.models import ClientContext
from intelliroute.infrastructure.logging import (
    JsonFormatter,
    RequestContextFilter,
    client_id_var,
    request_id_var,
)

REQUEST_ID = re.compile(r"^req_[0-9A-HJKMNP-TV-Z]{26}$")
LIMIT = 100


class FakeClock:
    def __init__(self) -> None:
        self.now = 10.0

    def monotonic(self) -> float:
        self.now += 0.005
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


class FakeRecord:
    def __init__(self) -> None:
        self.latencies: list[float] = []

    def finalize(self, latency_ms: float) -> dict[str, Any]:
        self.latencies.append(latency_ms)
        return {"status": "success", "latency_ms": latency_ms, "client_id": "client-a"}


async def echo(request: Request) -> Response:
    body = await request.body()
    return JSONResponse({"size": len(body), "request_id": request_id_var.get()})


async def with_record(request: Request) -> Response:
    record = FakeRecord()
    request.state.routing_record = record
    request.app.state.last_record = record
    return JSONResponse({"ok": True})


async def fails(request: Request) -> Response:
    return JSONResponse({"error": "nope"}, status_code=401)


def make_client() -> tuple[Starlette, httpx.AsyncClient]:
    app = Starlette(
        routes=[
            Route("/echo", echo, methods=["POST"]),
            Route("/record", with_record),
            Route("/fails", fails),
        ]
    )
    app.add_middleware(RequestContextMiddleware, max_request_bytes=LIMIT, clock=FakeClock())
    transport = httpx.ASGITransport(app=app)
    return app, httpx.AsyncClient(transport=transport, base_url="http://testserver")


def events(caplog: pytest.LogCaptureFixture, name: str) -> list[dict[str, Any]]:
    formatter = JsonFormatter()
    parsed = [json.loads(formatter.format(r)) for r in caplog.records]
    return [e for e in parsed if e["event"] == name]


def test_request_ids_are_unique_and_well_formed() -> None:
    ids = {new_request_id() for _ in range(500)}
    assert len(ids) == 500
    assert all(REQUEST_ID.match(i) for i in ids)


async def test_request_id_header_is_set_on_success_and_error_responses() -> None:
    _, client = make_client()
    async with client:
        ok = await client.post("/echo", content=b"hi")
        err = await client.get("/fails")
    for response in (ok, err):
        assert REQUEST_ID.match(response.headers["x-intelliroute-request-id"])
    assert ok.json()["request_id"] == ok.headers["x-intelliroute-request-id"]
    assert err.status_code == 401


async def test_body_within_limit_passes_through() -> None:
    _, client = make_client()
    async with client:
        response = await client.post("/echo", content=b"x" * LIMIT)
    assert response.status_code == 200
    assert response.json()["size"] == LIMIT


async def test_declared_length_over_limit_is_rejected_with_413(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    _, client = make_client()
    async with client:
        response = await client.post("/echo", content=b"x" * (LIMIT + 1))
    assert response.status_code == 413
    body = response.json()["error"]
    assert body["code"] == "payload_too_large"
    assert body["type"] == "invalid_request_error"
    assert body["param"] is None
    assert body["request_id"] == response.headers["x-intelliroute-request-id"]
    rejected = events(caplog, "request_rejected")
    assert len(rejected) == 1
    assert rejected[0]["declared_length"] == LIMIT + 1
    assert "client_id" not in rejected[0]
    assert events(caplog, "routing_decision") == []


async def test_streamed_body_over_limit_is_rejected_without_buffering_more() -> None:
    chunks_sent = 0

    async def chunks() -> Any:
        nonlocal chunks_sent
        for _ in range(10):
            chunks_sent += 1
            yield b"y" * 40

    _, client = make_client()
    async with client:
        response = await client.post("/echo", content=chunks())
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "payload_too_large"


async def test_record_is_finalized_once_and_one_routing_decision_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    caplog.handler.addFilter(RequestContextFilter())
    app, client = make_client()
    async with client:
        response = await client.get("/record")
    assert response.status_code == 200
    record: FakeRecord = app.state.last_record
    assert len(record.latencies) == 1
    assert record.latencies[0] > 0
    decisions = events(caplog, "routing_decision")
    assert len(decisions) == 1
    assert decisions[0]["latency_ms"] == record.latencies[0]
    assert decisions[0]["request_id"] == response.headers["x-intelliroute-request-id"]


async def test_requests_without_a_record_log_no_routing_decision(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    _, client = make_client()
    async with client:
        await client.get("/fails")
    assert events(caplog, "routing_decision") == []


def test_state_key_matches_request_state_attribute() -> None:
    assert STATE_ROUTING_RECORD == "routing_record"


# --- unexpected exceptions (T063; research R20; Phase 6 readiness finding H1) ---------------------

SECRET = "exception-message-marker-31f9"


async def boom_unauthenticated(request: Request) -> Response:
    raise RuntimeError(SECRET)


async def boom_authenticated(request: Request) -> Response:
    request.state.client = ClientContext(client_id="client-a", policies=frozenset({"general"}))
    request.state.requested_model = "auto"
    request.state.routing_record = FakeRecord()  # replaced by the middleware's minimal record
    raise ValueError(SECRET)


def make_failing_client() -> tuple[Starlette, httpx.AsyncClient]:
    app = Starlette(
        routes=[
            Route("/boom", boom_unauthenticated),
            Route("/boom-auth", boom_authenticated),
            Route("/echo", echo, methods=["POST"]),
        ]
    )
    app.add_middleware(RequestContextMiddleware, max_request_bytes=LIMIT, clock=FakeClock())
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return app, httpx.AsyncClient(transport=transport, base_url="http://testserver")


def all_text(caplog: pytest.LogCaptureFixture, *responses: httpx.Response) -> list[str]:
    formatter = JsonFormatter()
    return [formatter.format(r) for r in caplog.records] + [r.text for r in responses]


async def test_unexpected_error_before_authentication_gives_a_sanitized_500_without_record(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    _, client = make_failing_client()
    async with client:
        response = await client.get("/boom")
    assert response.status_code == 500
    error = response.json()["error"]
    assert (error["code"], error["type"], error["param"]) == (
        "internal_error",
        "internal_error",
        None,
    )
    assert error["request_id"] == response.headers["x-intelliroute-request-id"]
    failed = events(caplog, "request_failed")
    assert len(failed) == 1
    assert failed[0]["error_class"] == "RuntimeError"
    assert failed[0]["response_started"] is False
    assert events(caplog, "routing_decision") == []
    assert not any(SECRET in text for text in all_text(caplog, response))
    assert not any("Traceback" in text for text in all_text(caplog, response))


async def test_unexpected_error_after_authentication_emits_one_internal_error_record(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    _, client = make_failing_client()
    async with client:
        response = await client.get("/boom-auth")
    assert response.status_code == 500
    assert REQUEST_ID.match(response.headers["x-intelliroute-request-id"])
    decisions = events(caplog, "routing_decision")
    assert len(decisions) == 1
    record = decisions[0]
    assert record["status"] == "internal_error"
    assert record["client_id"] == "client-a"
    assert record["requested_model"] == "auto"
    assert record["provider_execution_status"] == "not_executed"
    assert record["latency_ms"] > 0
    assert not any(SECRET in text for text in all_text(caplog, response))


async def test_unexpected_error_after_the_response_started_sends_nothing_more(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Driven over raw ASGI: an in-process HTTP client can't represent a response that a real
    # server would abort, and the contract is exactly which messages were sent.
    caplog.set_level(logging.INFO)
    record = FakeRecord()

    async def boom_after_start(scope: Any, receive: Any, send: Any) -> None:
        scope["state"]["routing_record"] = record
        await send({"type": "http.response.start", "status": 200, "headers": []})
        raise KeyError(SECRET)

    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    middleware = RequestContextMiddleware(
        boom_after_start, max_request_bytes=LIMIT, clock=FakeClock()
    )
    await middleware({"type": "http", "method": "GET", "path": "/", "headers": []}, receive, send)

    assert [m["type"] for m in sent] == ["http.response.start"]  # no second start, no body
    assert sent[0]["status"] == 200
    assert len(record.latencies) == 1
    assert len(events(caplog, "routing_decision")) == 1
    failed = events(caplog, "request_failed")
    assert len(failed) == 1
    assert failed[0]["error_class"] == "KeyError"
    assert failed[0]["response_started"] is True
    assert not any(SECRET in text for text in all_text(caplog))


async def test_body_limit_still_produces_413_not_500(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)

    async def chunks() -> Any:
        for _ in range(10):
            yield b"z" * 40

    _, client = make_failing_client()
    async with client:
        response = await client.post("/echo", content=chunks())
    assert response.status_code == 413
    assert events(caplog, "request_failed") == []


def test_state_keys_used_by_the_api_layer() -> None:
    assert (STATE_CLIENT, STATE_REQUESTED_MODEL) == ("client", "requested_model")


# --- body limit after authentication (T088; research R21; Phase 7 readiness finding C1) -----------

BODY_MARKER = b"z"


async def echo_authenticated(request: Request) -> Response:
    request.state.client = ClientContext(client_id="client-a", policies=frozenset({"general"}))
    client_id_var.set("client-a")
    body = await request.body()
    return JSONResponse({"size": len(body)})


def make_auth_client() -> httpx.AsyncClient:
    app = Starlette(
        routes=[
            Route("/echo", echo, methods=["POST"]),
            Route("/echo-auth", echo_authenticated, methods=["POST"]),
        ]
    )
    app.add_middleware(RequestContextMiddleware, max_request_bytes=LIMIT, clock=FakeClock())
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def oversized_chunks() -> Any:
    for _ in range(10):
        yield BODY_MARKER * 40


async def test_streamed_413_after_authentication_emits_one_minimal_record(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    caplog.handler.addFilter(RequestContextFilter())
    async with make_auth_client() as client:
        response = await client.post("/echo-auth", content=oversized_chunks())
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "payload_too_large"
    (record,) = events(caplog, "routing_decision")
    assert record["status"] == "invalid_request"
    assert record["client_id"] == "client-a"
    assert record["requested_model"] == ""
    assert record["attempts"] == 0
    assert record["provider_execution_status"] == "not_executed"
    assert record["request_id"] == response.headers["x-intelliroute-request-id"]
    (rejected,) = events(caplog, "request_rejected")
    assert rejected["client_id"] == "client-a"
    assert "z" * 40 not in json.dumps(rejected)


async def test_streamed_413_before_authentication_emits_no_record(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    caplog.handler.addFilter(RequestContextFilter())
    async with make_auth_client() as client:
        response = await client.post("/echo", content=oversized_chunks())
    assert response.status_code == 413
    assert events(caplog, "routing_decision") == []
    (rejected,) = events(caplog, "request_rejected")
    assert rejected.get("client_id") is None
