"""Deterministic token estimation (T030; spec FR-005.7, research R4)."""

from __future__ import annotations

import pytest

from intelliroute.domain.models import RoutingRules
from intelliroute.domain.routing_types import RoutingRequest
from intelliroute.domain.tokens import (
    HeuristicTokenEstimator,
    TokenEstimator,
    reserved_output_tokens,
    select_max_output_tokens,
)

RULES = RoutingRules(reasoning_keywords=("analyze",), extraction_keywords=("extract",))


def make_request(
    text_part_chars: tuple[int, ...] = (),
    message_count: int = 1,
    image_count: int = 0,
    max_output_tokens: int | None = None,
) -> RoutingRequest:
    return RoutingRequest(
        requested_model="auto",
        user_texts=(),
        text_part_chars=text_part_chars,
        message_count=message_count,
        turn_count=1,
        image_count=image_count,
        has_tools=False,
        structured_output_requested=False,
        max_output_tokens=max_output_tokens,
    )


@pytest.mark.parametrize(
    ("chars", "expected_text_tokens"),
    [(0, 0), (1, 1), (3, 1), (4, 1), (5, 2), (8, 2), (9, 3), (1200, 300), (1201, 301)],
)
def test_text_part_rounds_up_chars_divided_by_four(chars: int, expected_text_tokens: int) -> None:
    estimate = HeuristicTokenEstimator().estimate_input_tokens(make_request((chars,)))
    assert estimate == expected_text_tokens + 4


def test_ceiling_is_applied_per_text_part_not_to_the_total() -> None:
    # Two 5-character parts are 2 + 2 tokens; rounding the 10-character total would give 3.
    estimate = HeuristicTokenEstimator().estimate_input_tokens(make_request((5, 5)))
    assert estimate == 4 + 4


def test_each_message_adds_four_tokens_of_overhead() -> None:
    estimator = HeuristicTokenEstimator()
    assert estimator.estimate_input_tokens(make_request((), message_count=0)) == 0
    assert estimator.estimate_input_tokens(make_request((), message_count=1)) == 4
    assert estimator.estimate_input_tokens(make_request((), message_count=7)) == 28


def test_each_image_adds_85_tokens() -> None:
    estimator = HeuristicTokenEstimator()
    assert estimator.estimate_input_tokens(make_request((), image_count=1)) == 4 + 85
    assert estimator.estimate_input_tokens(make_request((), image_count=3)) == 4 + 255


def test_all_components_are_summed() -> None:
    request = make_request((40, 2, 400), message_count=3, image_count=2)
    assert HeuristicTokenEstimator().estimate_input_tokens(request) == (10 + 1 + 100) + 12 + 170


def test_estimation_is_deterministic() -> None:
    request = make_request((17, 33, 1), message_count=2, image_count=1)
    results = {HeuristicTokenEstimator().estimate_input_tokens(request) for _ in range(50)}
    assert results == {5 + 9 + 1 + 8 + 85}


def test_heuristic_estimator_satisfies_the_protocol() -> None:
    estimator: TokenEstimator = HeuristicTokenEstimator()
    assert estimator.estimate_input_tokens(make_request((4,))) == 5


def test_max_completion_tokens_takes_precedence_over_max_tokens() -> None:
    assert select_max_output_tokens(max_completion_tokens=200, max_tokens=500) == 200
    assert select_max_output_tokens(max_completion_tokens=None, max_tokens=500) == 500
    assert select_max_output_tokens(max_completion_tokens=None, max_tokens=None) is None


def test_reserved_output_uses_request_value_when_present() -> None:
    assert reserved_output_tokens(make_request(max_output_tokens=256), RULES) == 256


def test_reserved_output_falls_back_to_configured_default() -> None:
    assert reserved_output_tokens(make_request(), RULES) == 1024
    custom = RoutingRules(
        reasoning_keywords=(), extraction_keywords=(), default_output_reserve_tokens=77
    )
    assert reserved_output_tokens(make_request(), custom) == 77


def test_full_precedence_chain_from_request_fields() -> None:
    def reserve(max_completion_tokens: int | None, max_tokens: int | None) -> int:
        chosen = select_max_output_tokens(max_completion_tokens, max_tokens)
        return reserved_output_tokens(make_request(max_output_tokens=chosen), RULES)

    assert reserve(10, 20) == 10
    assert reserve(None, 20) == 20
    assert reserve(None, None) == 1024


def test_negative_text_part_chars_are_rejected() -> None:
    with pytest.raises(ValueError, match="text_part_chars"):
        make_request((3, -1))


def test_all_text_chars_is_the_sum_of_parts() -> None:
    assert make_request((3, 4, 5)).all_text_chars == 12
