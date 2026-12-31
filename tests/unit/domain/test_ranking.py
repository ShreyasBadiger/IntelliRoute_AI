"""Ranking, tie-breaks, and cost units (T038; spec FR-005.3, FR-005.7, research R7)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from intelliroute.domain.ranking import estimate_cost, rank
from intelliroute.domain.router import RoutingEngine
from intelliroute.domain.routing_types import CandidateEvaluation
from intelliroute.domain.types import DecidingFactor, ExclusionReason
from tests.support.routing import client, load_test_config, make_model, make_request


def candidate(model_id: str, priority: int, cost: str) -> CandidateEvaluation:
    return CandidateEvaluation(
        model_id=model_id,
        eligible=True,
        exclusion=None,
        priority=priority,
        estimated_cost_usd=Decimal(cost),
    )


def excluded(model_id: str) -> CandidateEvaluation:
    return CandidateEvaluation(
        model_id=model_id,
        eligible=False,
        exclusion=ExclusionReason.UNAVAILABLE,
        priority=1000,
        estimated_cost_usd=None,
    )


# --- cost units ----------------------------------------------------------------------------------


def test_cost_is_usd_with_prices_per_million_tokens() -> None:
    model = make_model("m", input_price="3.00", output_price="15.00")
    cost = estimate_cost(model, input_tokens=1000, reserved_output=1024)
    assert isinstance(cost, Decimal)
    assert cost == Decimal("0.01836")


def test_cost_is_exact_without_float_rounding() -> None:
    model = make_model("m", input_price="0.15", output_price="0.60")
    assert estimate_cost(model, 7, 3) == Decimal("0.00000285")
    assert estimate_cost(make_model("free"), 10_000, 4096) == 0


def test_cost_matches_the_data_model_example() -> None:
    model = make_model("mock-alpha", input_price="1.00", output_price="2.00")
    assert estimate_cost(model, 42, 1024) == Decimal("0.002090")


# --- ranking -------------------------------------------------------------------------------------


def test_highest_priority_wins() -> None:
    selected, factor = rank([candidate("a", 100, "0.01"), candidate("b", 900, "9.99")])
    assert (selected.model_id, factor) == ("b", DecidingFactor.PRIORITY)


def test_equal_priority_lower_cost_wins() -> None:
    selected, factor = rank([candidate("a", 500, "0.002"), candidate("b", 500, "0.001")])
    assert (selected.model_id, factor) == ("b", DecidingFactor.COST_TIEBREAK)


def test_costs_differing_beyond_six_decimals_rank_by_exact_value() -> None:
    selected, factor = rank([candidate("a", 500, "0.0000011"), candidate("b", 500, "0.0000014")])
    assert (selected.model_id, factor) == ("a", DecidingFactor.COST_TIEBREAK)


def test_equal_cost_lowest_model_id_wins() -> None:
    selected, factor = rank(
        [
            candidate("gamma", 500, "0.001"),
            candidate("beta", 500, "0.001"),
            candidate("alpha", 500, "0.002"),
        ]
    )
    assert (selected.model_id, factor) == ("beta", DecidingFactor.IDENTIFIER_TIEBREAK)


def test_single_candidate() -> None:
    selected, factor = rank([candidate("only", 1, "0"), excluded("other")])
    assert (selected.model_id, factor) == ("only", DecidingFactor.SINGLE_CANDIDATE)


def test_excluded_candidates_never_win() -> None:
    selected, factor = rank([excluded("a-top"), candidate("b", 1, "0"), candidate("c", 2, "0")])
    assert (selected.model_id, factor) == ("c", DecidingFactor.PRIORITY)


def test_ranking_is_independent_of_input_order() -> None:
    items = [candidate("c", 5, "0.1"), candidate("a", 5, "0.1"), candidate("b", 5, "0.05")]
    assert rank(items) == rank(list(reversed(items)))


def test_rank_requires_an_eligible_candidate() -> None:
    with pytest.raises(ValueError):
        rank([excluded("a")])


def test_explicit_requests_bypass_ranking() -> None:
    # explicit_request is decided by the router, never by rank(); see also test_router.py.
    registry, rules = load_test_config()
    decision = RoutingEngine(registry).route(
        make_request(model="mock-fixed"), client("general"), rules
    )
    assert decision.selected.model_id == "mock-fixed"
    assert decision.deciding_factor is DecidingFactor.EXPLICIT_REQUEST
