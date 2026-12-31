"""RoutingRecord (T060; data-model §2.11, spec FR-007, NFR-014 check 1, finding M1)."""

from __future__ import annotations

import dataclasses
import json
from decimal import Decimal

import pytest

from intelliroute.application.records import RoutingRecord, usage_cost
from intelliroute.application.retry import ExecutionOutcome
from intelliroute.domain.router import RoutingEngine
from intelliroute.domain.routing_types import TokenUsage
from intelliroute.domain.types import (
    BillingTier,
    ExecutionStatus,
    Provider,
    ProviderExecutionStatus,
)
from tests.support.assertions import assert_no_sensitive_output
from tests.support.routing import client, load_test_config, make_model, make_request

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


def decided_record() -> RoutingRecord:
    registry, rules = load_test_config()
    decision = RoutingEngine(registry).route(make_request(), client("general"), rules)
    record = RoutingRecord(
        request_id="req_TEST", client_id="client-general", status=ExecutionStatus.SUCCESS
    )
    record.requested_model = "auto"
    record.apply_decision(decision)
    record.apply_execution(
        ExecutionOutcome(
            result=None,
            error=None,
            attempts=2,
            provider_execution_status=ProviderExecutionStatus.SUCCEEDED,
            provider_status_code=None,
            provider_phase_ms=40.0,
        )
    )
    record.usage = TokenUsage(prompt_tokens=6, completion_tokens=2, total_tokens=8)
    record.estimated_cost_usd = "0.000000"
    return record


def test_minimal_record_has_only_the_always_present_fields() -> None:
    record = RoutingRecord.minimal("req_A", "client-x", ExecutionStatus.INVALID_REQUEST)
    log = record.to_log_dict()
    assert set(log) == ALWAYS
    assert log["requested_model"] == ""
    assert log["attempts"] == 0
    assert log["provider_execution_status"] == "not_executed"
    assert log["status"] == "invalid_request"


def test_decided_record_has_every_field() -> None:
    log = decided_record().to_log_dict()
    assert set(log) == ALWAYS | {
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
    }
    assert log["selected_model"] == "mock-general"
    assert log["provider"] == "mock"
    assert log["classification"] == "simple"
    assert log["matched_rules"] == ["default"]
    assert log["required_capabilities"] == ["chat"]
    assert log["excluded_counts"] == {"unavailable": 2, "not_configured_for_classification": 1}
    assert log["usage"] == {"prompt_tokens": 6, "completion_tokens": 2, "total_tokens": 8}
    assert log["attempts"] == 2
    assert log["provider_latency_ms"] == 40.0


# --- usage-based cost (finding M1) ----------------------------------------------------------------


def test_cost_uses_prices_per_million_tokens_with_six_decimals() -> None:
    model = make_model("paid", input_price="3.00", output_price="15.00")
    model = dataclasses.replace(
        model, provider=Provider.OPENAI, provider_model="openai/x", billing=BillingTier.PAID
    )
    usage = TokenUsage(prompt_tokens=1000, completion_tokens=500, total_tokens=1500)
    assert usage_cost(model, usage) == "0.010500"


def test_cost_rounds_half_even_to_six_decimals() -> None:
    model = dataclasses.replace(
        make_model("paid", input_price="0.0125", output_price="0"),
        provider=Provider.OPENAI,
        provider_model="openai/x",
        billing=BillingTier.PAID,
    )
    # 1 × 0.0125 / 1,000,000 = 0.0000000125 → 0.000000
    assert usage_cost(model, TokenUsage(1, 0, 1)) == "0.000000"
    big = dataclasses.replace(model, input_price_per_mtok=Decimal("1.5"))
    assert usage_cost(big, TokenUsage(1, 0, 1)) == "0.000002"  # 0.0000015 rounds to even


def test_free_models_cost_nothing_even_with_synthetic_mock_prices() -> None:
    # Mock models are always billing: free and may carry synthetic prices for ranking tests.
    mock = dataclasses.replace(
        make_model("mock-alpha", input_price="1.00", output_price="2.00"), billing=BillingTier.FREE
    )
    assert usage_cost(mock, TokenUsage(1000, 1000, 2000)) == "0.000000"


def test_no_usage_means_no_cost() -> None:
    assert usage_cost(make_model("m"), None) is None


# --- finalize, projections, headers ---------------------------------------------------------------


def test_finalize_sets_latency_and_overhead() -> None:
    record = decided_record()
    log = record.finalize(100.0)
    assert record.latency_ms == 100.0
    assert record.overhead_ms == pytest.approx(60.0)
    assert log["latency_ms"] == 100.0
    assert log["overhead_ms"] == pytest.approx(60.0)


def test_client_metadata_is_the_routing_metadata_projection() -> None:
    record = decided_record()
    metadata = record.to_client_metadata(12.5)
    assert set(metadata) == {
        "request_id",
        "selected_model",
        "provider",
        "classification",
        "required_capabilities",
        "deciding_factor",
        "routing_reason",
        "attempts",
        "latency_ms",
        "provider_latency_ms",
        "estimated_cost_usd",
    }
    assert metadata["latency_ms"] == 12.5
    for operator_only in (
        "policy_restricted_count",
        "matched_rules",
        "excluded_counts",
        "client_id",
    ):
        assert operator_only not in metadata


def test_headers_leave_out_unknown_values() -> None:
    assert decided_record().headers() == {
        "X-IntelliRoute-Model": "mock-general",
        "X-IntelliRoute-Provider": "mock",
        "X-IntelliRoute-Classification": "simple",
    }
    assert RoutingRecord.minimal("req_A", "c", ExecutionStatus.INVALID_REQUEST).headers() == {}


def test_record_never_holds_a_user_value() -> None:
    names = {f.name for f in dataclasses.fields(RoutingRecord)}
    assert "user" not in names
    record = decided_record()
    assert_no_sensitive_output(
        [
            json.dumps(record.to_log_dict()),
            json.dumps(record.to_client_metadata(1.0)),
            str(record.headers()),
        ],
        ["privacy-marker-123"],
    )


def test_log_dict_round_trips_through_json() -> None:
    log = decided_record().finalize(55.5)
    assert json.loads(json.dumps(log)) == log
