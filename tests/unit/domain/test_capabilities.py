"""Required-capability resolution (T032; spec FR-005.1, research R6)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from intelliroute.domain.capabilities import resolve_required_capabilities
from intelliroute.domain.models import RoutingRules
from intelliroute.domain.routing_types import RoutingRequest
from intelliroute.domain.types import Capability, Classification

RULES = RoutingRules(reasoning_keywords=("analyze",), extraction_keywords=("extract",))

CHAT = Capability.CHAT


def make_request(*, tools: bool = False, images: int = 0) -> RoutingRequest:
    return RoutingRequest(
        requested_model="auto",
        user_texts=("hi",),
        text_part_chars=(2,),
        message_count=1,
        turn_count=1,
        image_count=images,
        has_tools=tools,
        structured_output_requested=False,
        max_output_tokens=None,
    )


@pytest.mark.parametrize(
    ("classification", "expected"),
    [
        (Classification.SIMPLE, {CHAT}),
        (Classification.MODERATE, {CHAT}),
        (Classification.STRUCTURED_EXTRACTION, {CHAT, Capability.STRUCTURED_OUTPUT}),
        (Classification.COMPLEX_REASONING, {CHAT, Capability.ADVANCED_REASONING}),
    ],
)
def test_default_classification_mapping(
    classification: Classification, expected: set[Capability]
) -> None:
    assert resolve_required_capabilities(classification, make_request(), 10, RULES) == expected


def test_chat_is_always_required_even_with_an_empty_mapping() -> None:
    rules = replace(RULES, classification_capabilities={})
    for classification in Classification:
        result = resolve_required_capabilities(classification, make_request(), 10, rules)
        assert result == {CHAT}


def test_classification_mapping_comes_from_routing_rules() -> None:
    rules = replace(
        RULES,
        classification_capabilities={
            Classification.MODERATE: frozenset({Capability.LONG_CONTEXT, Capability.VISION}),
            Classification.COMPLEX_REASONING: frozenset(),
        },
    )
    moderate = resolve_required_capabilities(Classification.MODERATE, make_request(), 10, rules)
    assert moderate == {CHAT, Capability.LONG_CONTEXT, Capability.VISION}
    complex_ = resolve_required_capabilities(
        Classification.COMPLEX_REASONING, make_request(), 10, rules
    )
    assert complex_ == {CHAT}


def test_tools_require_tool_calling() -> None:
    result = resolve_required_capabilities(
        Classification.MODERATE, make_request(tools=True), 10, RULES
    )
    assert result == {CHAT, Capability.TOOL_CALLING}


def test_images_require_vision() -> None:
    result = resolve_required_capabilities(
        Classification.MODERATE, make_request(images=2), 10, RULES
    )
    assert result == {CHAT, Capability.VISION}


@pytest.mark.parametrize(
    ("tokens", "needs_long_context"), [(31999, False), (32000, True), (32001, True)]
)
def test_long_context_threshold(tokens: int, needs_long_context: bool) -> None:
    result = resolve_required_capabilities(Classification.SIMPLE, make_request(), tokens, RULES)
    assert (Capability.LONG_CONTEXT in result) is needs_long_context


def test_long_context_threshold_comes_from_routing_rules() -> None:
    rules = replace(RULES, long_context_min_tokens=5000)
    result = resolve_required_capabilities(Classification.SIMPLE, make_request(), 5000, rules)
    assert Capability.LONG_CONTEXT in result


def test_combinations_are_unioned() -> None:
    result = resolve_required_capabilities(
        Classification.STRUCTURED_EXTRACTION, make_request(tools=True, images=1), 40000, RULES
    )
    assert result == {
        CHAT,
        Capability.STRUCTURED_OUTPUT,
        Capability.TOOL_CALLING,
        Capability.VISION,
        Capability.LONG_CONTEXT,
    }


def test_result_is_a_frozenset() -> None:
    result = resolve_required_capabilities(Classification.SIMPLE, make_request(), 10, RULES)
    assert isinstance(result, frozenset)
