"""Routing metadata and records (T071; US6, spec FR-007, NFR-011, research R20, R21)."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.conftest import AppFactory, LogCapture
from tests.support.assertions import assert_no_sensitive_output, key_markers
from tests.support.gateway import CHAT, auth, chat, http_client

PROMPT_MARKER = "prompt-marker-metadata-41cd"
USER_MARKER = "privacy-marker-123"
ALWAYS = {
    "request_id",
    "client_id",
    "requested_model",
    "attempts",
    "provider_execution_status",
    "latency_ms",
    "provider_latency_ms",
    "overhead_ms",
    "status",
}


async def send(
    app: Any, body: dict[str, Any] | bytes, client: str | None = "client-general"
) -> httpx.Response:
    headers = auth(client) if client else {}
    async with http_client(app) as http:
        if isinstance(body, bytes):
            return await http.post(
                CHAT, content=body, headers={"Content-Type": "application/json", **headers}
            )
        return await http.post(CHAT, json=body, headers=headers)


def private(model: str = "auto", **extra: Any) -> dict[str, Any]:
    return chat(f"hello {PROMPT_MARKER}", model=model, user=USER_MARKER, **extra)


CASES: list[tuple[str, Any, str]] = [
    ("success", private(), "success"),
    ("invalid request", private(stream=True), "invalid_request"),
    ("malformed json", b'{"model": "auto",', "invalid_request"),
    (
        "too many messages",
        {"model": "auto", "messages": [{"role": "user", "content": "x"}] * 257},
        "invalid_request",
    ),
    ("model not found", private(model="nope"), "model_not_found"),
    (
        "unsupported",
        private(model="mock-fixed", tools=[{"type": "function", "function": {"name": "f"}}]),
        "unsupported_capability",
    ),
    ("no eligible", private(model="mock-disabled"), "no_eligible_model"),
    ("provider error", private(model="mock-error"), "provider_error"),
    ("provider timeout", private(model="mock-timeout"), "provider_timeout"),
]


@pytest.mark.parametrize(("label", "body", "status"), CASES, ids=[c[0] for c in CASES])
async def test_exactly_one_record_per_authenticated_request(
    app_factory: AppFactory, log_capture: LogCapture, label: str, body: Any, status: str
) -> None:
    app = await app_factory(retry_backoff_base_s=0.01)
    response = await send(app, body)
    (record,) = log_capture.find("routing_decision")
    assert record["status"] == status, label
    assert record["request_id"] == response.headers["x-intelliroute-request-id"]
    assert record["client_id"] == "client-general"
    assert set(record) >= ALWAYS
    assert record["latency_ms"] >= record["provider_latency_ms"]
    assert record["overhead_ms"] == pytest.approx(
        record["latency_ms"] - record["provider_latency_ms"]
    )
    if status in (
        "invalid_request",
        "model_not_found",
        "no_eligible_model",
        "unsupported_capability",
    ):
        assert record["provider_execution_status"] == "not_executed"
        assert record["attempts"] == 0


async def test_malformed_json_record(app_factory: AppFactory, log_capture: LogCapture) -> None:
    app = await app_factory()
    await send(app, b'{"model": "auto",')
    (record,) = log_capture.find("routing_decision")
    assert record["status"] == "invalid_request"
    assert record["requested_model"] == ""
    assert record["provider_execution_status"] == "not_executed"


async def test_rejected_requests_produce_no_record(
    app_factory: AppFactory, log_capture: LogCapture
) -> None:
    app = await app_factory(max_request_bytes=500)
    await send(app, b'{"model": "auto",', client=None)
    await send(app, b'{"model": "auto",', client="irtest_unknown_000000000000000000000000")
    await send(app, b"x" * 1000)
    assert log_capture.find("routing_decision") == []
    assert len(log_capture.find("auth_rejected")) == 2
    assert len(log_capture.find("request_rejected")) == 1


async def test_success_record_has_every_field_and_body_latency_is_provisional(
    app_factory: AppFactory, log_capture: LogCapture
) -> None:
    app = await app_factory()
    response = await send(app, private())
    (record,) = log_capture.find("routing_decision")
    for name in (
        "classification",
        "matched_rules",
        "required_capabilities",
        "selected_model",
        "provider",
        "deciding_factor",
        "routing_reason",
        "excluded_counts",
        "policy_restricted_count",
        "usage",
        "estimated_cost_usd",
    ):
        assert name in record, name
    assert record["estimated_cost_usd"] == "0.000000"
    meta = response.json()["intelliroute"]
    assert record["latency_ms"] >= meta["latency_ms"]
    assert "policy_restricted_count" not in meta
    assert "policy_restricted_count" not in response.text


async def test_mock_cost_is_zero_even_with_synthetic_prices(
    app_factory: AppFactory, log_capture: LogCapture
) -> None:
    app = await app_factory()
    response = await send(app, private(model="mock-alpha"), client="client-internal")
    meta = response.json()["intelliroute"]
    assert meta["estimated_cost_usd"] == "0.000000"
    assert "est. cost $0.00" in meta["routing_reason"]  # the pre-routing estimate is non-zero
    assert "est. cost $0.000000" not in meta["routing_reason"]


async def test_request_scoped_logs_carry_request_and_client_ids(
    app_factory: AppFactory, log_capture: LogCapture
) -> None:
    app = await app_factory(retry_backoff_base_s=0.01)
    await send(app, private(model="mock-error"))
    await send(app, private())
    events = [e for e in log_capture.events if e.get("event") in ("routing_decision",)]
    assert len(events) == 2
    assert all(e.get("request_id") and e.get("client_id") == "client-general" for e in events)


async def test_headers_on_failures_where_values_are_known(app_factory: AppFactory) -> None:
    app = await app_factory()
    not_found = await send(app, private(model="nope"))
    assert "x-intelliroute-model" not in not_found.headers
    assert not_found.headers["x-intelliroute-classification"] == "simple"
    provider_error = await send(app, private(model="mock-error"))
    assert provider_error.headers["x-intelliroute-model"] == "mock-error"
    assert provider_error.headers["x-intelliroute-provider"] == "mock"


async def test_nothing_sensitive_in_records_headers_bodies_or_logs(
    app_factory: AppFactory, log_capture: LogCapture
) -> None:
    app = await app_factory(retry_backoff_base_s=0.01)
    success = await send(app, private())
    failures = [await send(app, private(model=m)) for m in ("mock-error", "nope", "mock-disabled")]
    # A successful mock reply echoes the prompt by design, so only its headers are checked.
    texts = [r.text for r in failures] + [str(dict(r.headers)) for r in [success, *failures]]
    assert_no_sensitive_output(texts + log_capture.lines, [PROMPT_MARKER, USER_MARKER])
    assert_no_sensitive_output(
        [success.text, *texts, *log_capture.lines],
        ["api_key_env", "OPENAI_API_KEY", *key_markers(*_keys())],
    )
    assert USER_MARKER not in success.text


def _keys() -> list[str]:
    from tests.conftest import TEST_API_KEYS

    return list(TEST_API_KEYS.values())
