"""Deterministic routing reason (T039; spec FR-005.5, data-model §2.8)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from intelliroute.domain.explanation import build_reason
from intelliroute.domain.routing_types import CandidateEvaluation, ClassificationResult
from intelliroute.domain.types import Capability, Classification, DecidingFactor, ExclusionReason

EXAMPLE_AUTO = (
    "Classified as simple (default); required capabilities: chat. 14 authorized candidate(s)"
    " considered; excluded: unavailable=2, not_configured_for_classification=1. Selected"
    " mock-general by priority (priority 100, est. cost $0.000000)."
)
EXAMPLE_EXPLICIT = (
    "Classified as moderate (tools); required capabilities: chat, tool_calling. 1 authorized"
    " candidate(s) considered; excluded: none. Selected mock-alpha by explicit_request"
    " (priority n/a, est. cost $0.002090)."
)


def selected(model_id: str, priority: int | None, cost: str) -> CandidateEvaluation:
    return CandidateEvaluation(
        model_id=model_id,
        eligible=True,
        exclusion=None,
        priority=priority,
        estimated_cost_usd=Decimal(cost),
    )


def classified(c: Classification, *rules: str, tokens: int = 10) -> ClassificationResult:
    return ClassificationResult(
        classification=c, matched_rules=rules, estimated_input_tokens=tokens
    )


def test_data_model_automatic_example() -> None:
    reason = build_reason(
        classified(Classification.SIMPLE, "default", tokens=6),
        frozenset({Capability.CHAT}),
        considered_count=14,
        excluded_counts={
            ExclusionReason.NOT_CONFIGURED_FOR_CLASSIFICATION: 1,
            ExclusionReason.UNAVAILABLE: 2,
        },
        selected=selected("mock-general", 100, "0"),
        deciding_factor=DecidingFactor.PRIORITY,
    )
    assert reason == EXAMPLE_AUTO


def test_data_model_explicit_example_shows_priority_na() -> None:
    reason = build_reason(
        classified(Classification.MODERATE, "tools", tokens=42),
        frozenset({Capability.TOOL_CALLING, Capability.CHAT}),
        considered_count=1,
        excluded_counts={},
        selected=selected("mock-alpha", 500, "0.002090"),
        deciding_factor=DecidingFactor.EXPLICIT_REQUEST,
    )
    assert reason == EXAMPLE_EXPLICIT


def test_rules_keep_classifier_order_and_capabilities_are_sorted() -> None:
    reason = build_reason(
        classified(
            Classification.STRUCTURED_EXTRACTION,
            "response_format",
            "keyword:extract",
            "keyword:analyze",
            "tools",
        ),
        frozenset(
            {
                Capability.VISION,
                Capability.TOOL_CALLING,
                Capability.CHAT,
                Capability.STRUCTURED_OUTPUT,
            }
        ),
        considered_count=3,
        excluded_counts={ExclusionReason.MISSING_CAPABILITY: 2},
        selected=selected("x-model", 600, "0.5"),
        deciding_factor=DecidingFactor.SINGLE_CANDIDATE,
    )
    assert reason == (
        "Classified as structured_extraction (response_format, keyword:extract, keyword:analyze,"
        " tools); required capabilities: chat, structured_output, tool_calling, vision. 3"
        " authorized candidate(s) considered; excluded: missing_capability=2. Selected x-model by"
        " single_candidate (priority 600, est. cost $0.500000)."
    )


def test_exclusions_follow_enum_order_omit_zero_and_policy_restricted() -> None:
    reason = build_reason(
        classified(Classification.SIMPLE, "default"),
        frozenset({Capability.CHAT}),
        considered_count=9,
        excluded_counts={
            ExclusionReason.CONTEXT_WINDOW_EXCEEDED: 3,
            ExclusionReason.POLICY_RESTRICTED: 7,
            ExclusionReason.UNAVAILABLE: 0,
            ExclusionReason.MISSING_CAPABILITY: 1,
            ExclusionReason.NOT_CONFIGURED_FOR_CLASSIFICATION: 2,
        },
        selected=selected("m", 1, "0"),
        deciding_factor=DecidingFactor.IDENTIFIER_TIEBREAK,
    )
    assert (
        "excluded: missing_capability=1, not_configured_for_classification=2,"
        " context_window_exceeded=3." in reason
    )
    assert "policy_restricted" not in reason
    assert "unavailable" not in reason
    assert "=7" not in reason


def test_no_exclusions_reads_none() -> None:
    reason = build_reason(
        classified(Classification.SIMPLE, "default"),
        frozenset({Capability.CHAT}),
        considered_count=1,
        excluded_counts={ExclusionReason.POLICY_RESTRICTED: 4},
        selected=selected("m", 1, "0"),
        deciding_factor=DecidingFactor.SINGLE_CANDIDATE,
    )
    assert "1 authorized candidate(s) considered; excluded: none." in reason


@pytest.mark.parametrize(
    ("cost", "shown"),
    [
        ("0", "$0.000000"),
        ("0.00209", "$0.002090"),
        ("0.0000125", "$0.000012"),  # ROUND_HALF_EVEN
        ("0.0000135", "$0.000014"),
        ("0.01836", "$0.018360"),
        ("12.3456789", "$12.345679"),
    ],
)
def test_cost_is_shown_to_exactly_six_decimals(cost: str, shown: str) -> None:
    reason = build_reason(
        classified(Classification.SIMPLE, "default"),
        frozenset({Capability.CHAT}),
        considered_count=1,
        excluded_counts={},
        selected=selected("m", 1, cost),
        deciding_factor=DecidingFactor.SINGLE_CANDIDATE,
    )
    assert reason.endswith(f"(priority 1, est. cost {shown}).")


def test_identical_inputs_give_identical_strings() -> None:
    def make() -> str:
        return build_reason(
            classified(Classification.MODERATE, "turns>=3", "tools"),
            frozenset({Capability.TOOL_CALLING, Capability.CHAT}),
            considered_count=4,
            excluded_counts={ExclusionReason.UNAVAILABLE: 1, ExclusionReason.MISSING_CAPABILITY: 2},
            selected=selected("m", 50, "0.001"),
            deciding_factor=DecidingFactor.COST_TIEBREAK,
        )

    assert len({make() for _ in range(100)}) == 1
