"""RoutingEngine end to end in the domain (T040; US3 scenarios 6–12, SC-003, research R8)."""

from __future__ import annotations

from pathlib import Path

import pytest

from intelliroute.domain.errors import (
    ModelNotFoundError,
    NoEligibleModelError,
    RoutingError,
    UnsupportedCapabilityError,
)
from intelliroute.domain.models import RoutingRules
from intelliroute.domain.registry import ModelRegistry
from intelliroute.domain.router import RoutingEngine
from intelliroute.domain.routing_types import RoutingDecision, RoutingRequest
from intelliroute.domain.types import BillingTier, DecidingFactor, ExclusionReason
from tests.support.eval_dataset import load_dataset, routing_request
from tests.support.routing import (
    client,
    load_test_config,
    make_request,
    write_reversed_models_file,
)

REPETITIONS = 1000


@pytest.fixture(scope="module")
def config() -> tuple[ModelRegistry, RoutingRules]:
    return load_test_config()


def route(
    config: tuple[ModelRegistry, RoutingRules], request: RoutingRequest, *policies: str
) -> RoutingDecision:
    registry, rules = config
    return RoutingEngine(registry).route(request, client(*policies), rules)


# --- US3 scenarios 6–12 --------------------------------------------------------------------------


def test_scenario6_highest_priority_wins(config: tuple[ModelRegistry, RoutingRules]) -> None:
    decision = route(config, make_request(), "general")
    assert decision.selected.model_id == "mock-general"
    assert decision.deciding_factor is DecidingFactor.PRIORITY


def test_scenario6_cost_tiebreak(config: tuple[ModelRegistry, RoutingRules]) -> None:
    decision = route(config, make_request(), "internal-only")
    assert decision.selected.model_id == "mock-beta"
    assert decision.deciding_factor is DecidingFactor.COST_TIEBREAK


def test_scenario6_identifier_tiebreak(config: tuple[ModelRegistry, RoutingRules]) -> None:
    decision = route(config, make_request(turns=3), "internal-only")
    assert decision.classification.classification.value == "moderate"
    assert decision.selected.model_id == "mock-beta"  # beta and gamma tie on priority and cost
    assert decision.deciding_factor is DecidingFactor.IDENTIFIER_TIEBREAK


def test_scenario8_unavailable_models_are_never_selected(
    config: tuple[ModelRegistry, RoutingRules],
) -> None:
    # mock-disabled (999) and test-openai-small (950) outrank mock-general but are unavailable.
    decision = route(config, make_request(), "general")
    assert decision.selected.model_id == "mock-general"
    assert decision.excluded_counts[ExclusionReason.UNAVAILABLE] == 2


def test_scenario9_restricted_models_are_never_selected_named_or_counted(
    config: tuple[ModelRegistry, RoutingRules],
) -> None:
    registry, _ = config
    decision = route(config, make_request(), "text-only")
    assert decision.selected.model_id == "mock-text"
    assert decision.considered_count == 1
    assert decision.deciding_factor is DecidingFactor.SINGLE_CANDIDATE
    assert decision.policy_restricted_count == len(registry.models) - 1
    assert str(decision.policy_restricted_count) not in decision.reason
    for model in registry.models:
        if model.model_id != "mock-text":
            assert model.model_id not in decision.reason
    assert "policy_restricted" not in decision.reason
    assert ExclusionReason.POLICY_RESTRICTED not in decision.excluded_counts


def test_scenario10_context_window_exclusion(config: tuple[ModelRegistry, RoutingRules]) -> None:
    # 18 input tokens + 4090 reserved > mock-gamma's 4096-token window.
    decision = route(config, make_request(turns=3, max_output_tokens=4090), "internal-only")
    assert decision.selected.model_id == "mock-beta"
    assert decision.deciding_factor is DecidingFactor.COST_TIEBREAK
    assert decision.excluded_counts == {
        ExclusionReason.NOT_CONFIGURED_FOR_CLASSIFICATION: 1,
        ExclusionReason.CONTEXT_WINDOW_EXCEEDED: 1,
    }


def test_scenario11_reason_matches_the_data_model_example(
    config: tuple[ModelRegistry, RoutingRules],
) -> None:
    decision = route(config, make_request(), "general")
    assert decision.reason == (
        "Classified as simple (default); required capabilities: chat. 14 authorized candidate(s)"
        " considered; excluded: unavailable=2, not_configured_for_classification=1. Selected"
        " mock-general by priority (priority 100, est. cost $0.000000)."
    )


def test_scenario12_models_without_a_priority_are_excluded(
    config: tuple[ModelRegistry, RoutingRules],
) -> None:
    decision = route(config, make_request(), "internal-only")
    assert decision.excluded_counts == {ExclusionReason.NOT_CONFIGURED_FOR_CLASSIFICATION: 2}
    excluded = {
        c.model_id
        for c in decision.candidates
        if c.exclusion is ExclusionReason.NOT_CONFIGURED_FOR_CLASSIFICATION
    }
    assert excluded == {"mock-gamma", "mock-reasoner"}


def test_auto_decision_fields(config: tuple[ModelRegistry, RoutingRules]) -> None:
    registry, _ = config
    decision = route(config, make_request(), "internal-only")
    assert decision.mode == "auto"
    assert [c.model_id for c in decision.candidates] == [m.model_id for m in registry.models]
    assert decision.considered_count == 4
    assert decision.policy_restricted_count == len(registry.models) - 4
    assert str(decision.policy_restricted_count) not in decision.reason


def test_free_only_policy_never_falls_back_to_paid_models(
    config: tuple[ModelRegistry, RoutingRules],
) -> None:
    decision = route(config, make_request(), "free-dev")
    assert decision.selected.model_id == "mock-free"
    assert decision.selected.billing is BillingTier.FREE
    # No free-dev model offers advanced_reasoning; paid models that do are never considered.
    with pytest.raises(UnsupportedCapabilityError):
        route(config, make_request(text="analyze this"), "free-dev")


# --- explicit requests (research R8) -------------------------------------------------------------


def test_explicit_request_matches_the_data_model_example(
    config: tuple[ModelRegistry, RoutingRules],
) -> None:
    # 152 characters -> 38 tokens, plus 4 for the message: 42 estimated input tokens.
    decision = route(
        config, make_request(model="mock-alpha", text="a " * 76, tools=True), "internal-only"
    )
    assert decision.mode == "explicit"
    assert decision.selected.model_id == "mock-alpha"
    assert decision.deciding_factor is DecidingFactor.EXPLICIT_REQUEST
    assert decision.considered_count == 1
    assert decision.policy_restricted_count == 0
    assert [c.model_id for c in decision.candidates] == ["mock-alpha"]
    assert decision.excluded_counts == {}
    assert decision.reason == (
        "Classified as moderate (tools); required capabilities: chat, tool_calling. 1 authorized"
        " candidate(s) considered; excluded: none. Selected mock-alpha by explicit_request"
        " (priority n/a, est. cost $0.002090)."
    )


def test_explicit_request_skips_the_classification_priority(
    config: tuple[ModelRegistry, RoutingRules],
) -> None:
    decision = route(config, make_request(model="mock-reasoner"), "general")  # no simple priority
    assert decision.selected.model_id == "mock-reasoner"
    assert "priority n/a" in decision.reason


def test_explicit_restricted_model_is_not_found(
    config: tuple[ModelRegistry, RoutingRules],
) -> None:
    with pytest.raises(ModelNotFoundError):
        route(config, make_request(model="mock-alpha"), "general")


def test_explicit_unavailable_model_is_never_substituted(
    config: tuple[ModelRegistry, RoutingRules],
) -> None:
    with pytest.raises(NoEligibleModelError) as error:
        route(config, make_request(model="mock-disabled"), "general")
    assert error.value.excluded_counts == {ExclusionReason.UNAVAILABLE: 1}


# --- SC-003: determinism over the evaluation dataset ---------------------------------------------


def outcome(engine: RoutingEngine, request: RoutingRequest, rules: RoutingRules) -> tuple[str, str]:
    try:
        decision = engine.route(request, client("general"), rules)
    except RoutingError as error:
        return type(error).__name__, str(error)
    return decision.selected.model_id, decision.reason


def test_sc003_routing_is_deterministic_over_the_evaluation_dataset(
    config: tuple[ModelRegistry, RoutingRules], tmp_path: Path
) -> None:
    registry, rules = config
    reversed_registry, _ = load_test_config(write_reversed_models_file(tmp_path / "models.yaml"))
    engine = RoutingEngine(registry)
    reversed_engine = RoutingEngine(reversed_registry)
    _, entries = load_dataset()
    assert len(entries) == 80

    for entry in entries:
        request = routing_request(entry)
        expected = outcome(engine, request, rules)
        for _ in range(REPETITIONS - 1):
            assert outcome(engine, request, rules) == expected, entry.id
        assert outcome(reversed_engine, request, rules) == expected, entry.id
